"""`study-arca` pre-commit hook 的 Python 侧实现（M2-B）。

git 用 sh 执行 `<project>/.arca/hooks/pre-commit`；该脚本只负责定位解释器，然后把
控制权交给 `python -m study_arca.hooks.pre_commit`。本模块检查 **staged** 内容：

1. `files/objects/` 下任何 staged 条目 → 拒绝（对象区永不进 git）；
2. 已知 blob 扩展名 → 拒绝（附件走 Page objects）；
3. 内容嗅探（NUL / 非法 UTF-8）→ 拒绝；
4. 超阈值文本未注册 → 拒绝（列出 path/size + 两条出路）。

分类/注册逻辑**不复制**：直接调用 `blob_policy.classify` 与 `large_text`。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Iterable

from .. import blob_policy, large_text

SKIP_ENV = "SA_SKIP_HOOKS"
SKIP_LOG_REL = ".arca/tmp/hook-skips.log"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=False,
    )


def repo_root(start: Path | None = None) -> Path:
    result = _git(Path(start or Path.cwd()), "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        raise RuntimeError(
            (result.stderr or b"").decode("utf-8", "replace").strip()
            or "无法定位 git 仓库根"
        )
    return Path(os.fsdecode(result.stdout).strip()).resolve()


def _index_entries(root: Path) -> dict[str, tuple[str, str]]:
    """path → (mode, blob_sha)，只取 stage=0。"""

    raw = _git(root, "ls-files", "--stage", "-z").stdout
    entries: dict[str, tuple[str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        fields = meta.split(b" ")
        if len(fields) != 3:
            continue
        mode, sha, stage = fields
        if stage != b"0":
            continue
        entries[os.fsdecode(path)] = (mode.decode("ascii", "replace"), sha.decode("ascii"))
    return entries


def _staged_paths(root: Path) -> list[str]:
    raw = _git(
        root,
        "diff",
        "--cached",
        "--name-only",
        "--diff-filter=ACMR",
        "-z",
    ).stdout
    return [os.fsdecode(item) for item in raw.split(b"\0") if item]


def _blob_bytes(root: Path, sha: str) -> bytes | None:
    result = _git(root, "cat-file", "blob", sha)
    if result.returncode != 0:
        return None
    return result.stdout


def _is_objects_path(path: str) -> bool:
    parts = PurePosixPath(path.replace("\\", "/")).parts
    return any(
        parts[index] == "files" and parts[index + 1] == "objects"
        for index in range(len(parts) - 1)
    )


def _append_skip_log(root: Path, *, reason: str) -> str:
    path = root / SKIP_LOG_REL
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            from datetime import datetime, timezone

            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            handle.write(f"{stamp}\t{reason}\n")
    except OSError:
        return ""
    return str(path)


def check_staged(root: Path) -> list[dict]:
    """返回拒绝项（空 = 通过）。每项含 `path`/`reason`/`detail`。"""

    entries = _index_entries(root)
    threshold = blob_policy.large_text_threshold(root)
    try:
        registry = {entry.path: entry.sha256 for entry in large_text.read_registry(root)}
    except large_text.LargeTextError as exc:
        return [
            {
                "path": large_text.REGISTRY_REL,
                "reason": "registry_unreadable",
                "detail": f"large-text 注册表不可读，无法判定：{exc}",
            }
        ]

    errors: list[dict] = []
    for path in _staged_paths(root):
        mode_sha = entries.get(path)
        if mode_sha is None:
            continue
        mode, sha = mode_sha
        if mode == "160000":  # 子模块 gitlink，不是 blob
            continue
        if _is_objects_path(path):
            errors.append(
                {
                    "path": path,
                    "reason": "objects_tracked",
                    "detail": (
                        "Page 对象区（files/objects/）永不进 git；"
                        "请从暂存区移除（git reset -- <path>）"
                    ),
                }
            )
            continue
        data = _blob_bytes(root, sha)
        if data is None:
            errors.append(
                {
                    "path": path,
                    "reason": "staged_blob_unreadable",
                    "detail": "无法从 git 索引读取暂存内容（fail-closed）",
                }
            )
            continue
        classification = blob_policy.classify(path, data, threshold_bytes=threshold)
        if classification.kind == blob_policy.KIND_BLOB:
            errors.append(
                {
                    "path": path,
                    "reason": classification.reason,
                    "detail": (
                        f"二进制/blob 不允许进 git（{classification.reason}，"
                        f"{classification.size} bytes）。附件走 Page 自持 objects"
                        "（`sa session attach ...`），不要直接 git add"
                    ),
                }
            )
        elif classification.kind == blob_policy.KIND_LARGE_TEXT:
            digest = hashlib.sha256(data).hexdigest()
            if registry.get(path) != digest:
                errors.append(
                    {
                        "path": path,
                        "reason": "large_text_unregistered",
                        "detail": (
                            f"超阈值文本未注册（large-text）：{path}（{classification.size} bytes "
                            f"> 阈值 {threshold}）。两条出路：① 若其实是附件，按 blob 走 objects；"
                            f"② 显式登记：sa project large-text {path} --reason \"<为什么允许>\" "
                            f"--sha256 {digest} --size {classification.size}"
                        ),
                    }
                )
    return errors


def main(argv: Iterable[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    try:
        root = repo_root(Path(args[0]) if args else None)
    except Exception as exc:  # noqa: BLE001 - hook 自身定位失败也必须 fail-closed
        print(f"[study-arca] pre-commit: 无法定位仓库根：{exc}", file=sys.stderr)
        print("[study-arca] 修复：在项目根执行  sa verify --install-hooks .", file=sys.stderr)
        return 1

    if (os.environ.get(SKIP_ENV) or "").strip() == "1":
        log = _append_skip_log(root, reason="SA_SKIP_HOOKS=1")
        print(
            "[study-arca] pre-commit 已按 SA_SKIP_HOOKS=1 显式跳过"
            + (f"（日志 {log}）" if log else "（日志写入失败）"),
            file=sys.stderr,
        )
        return 0

    try:
        errors = check_staged(root)
    except Exception as exc:  # noqa: BLE001 - 任何内部错误都 fail-closed
        print(f"[study-arca] pre-commit: 检查异常（fail-closed）：{exc}", file=sys.stderr)
        return 1

    if not errors:
        return 0
    print(
        f"[study-arca] pre-commit 拒绝提交：{len(errors)} 个 staged 条目违反文本/blob 分离",
        file=sys.stderr,
    )
    for item in errors:
        print(f"  ✗ {item['path']}\n    {item['detail']}", file=sys.stderr)
    print(
        "[study-arca] 修复后重新提交；确需跳过请显式 SA_SKIP_HOOKS=1（会写日志），"
        "或用 git commit --no-verify（由 `sa verify` 兜底检查）。",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
