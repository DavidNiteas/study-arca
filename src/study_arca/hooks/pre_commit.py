"""`study-arca` pre-commit hook 的 Python 侧实现（M2-B）。

git 用 sh 执行 `<project>/.arca/hooks/pre-commit`；该脚本只负责定位解释器，然后把
控制权交给 `python -m study_arca.hooks.pre_commit`。本模块检查 **staged** 内容：

1. `__files__/objects/` 下 staged 条目：**`lfs-swap`/`lfs-dedup` 模式下 LFS 指针允许**
   （计入回执），**真实字节与 `local` 模式下的指针一律拒**（`objects_tracked`——
   local 没有 LFS 可拉，指针提交后对象永久缺失）；
2. 已知 blob 扩展名 → 拒绝（附件走 Page objects）；
3. 内容嗅探（NUL / 非法 UTF-8）→ 拒绝；
4. 超阈值文本未注册 → 拒绝（列出 path/size + 两条出路）；
5. git-lfs 自动安装的转发 hook（`LFS_HOOK_EXCLUDES`）→ 一律拒绝（机器产物，不入库）。

分类/注册逻辑**不复制**：直接调用 `blob_policy.classify` 与 `large_text`。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable

from arca_wiki.adapters.filesystem.objects import is_lfs_pointer

from .. import blob_policy, blob_transport, large_text
from ..version_control import (
    GITATTRIBUTES_LFS_RULE,
    GITATTRIBUTES_NAME,
    LFS_HOOK_EXCLUDES,
    is_objects_path,
)

SKIP_ENV = "SA_SKIP_HOOKS"
SKIP_LOG_REL = ".arca/logs/hook-skips.log"

#: git-lfs 自动安装的转发 hook（机器产物，任何模式下都不许进 git）
_LFS_HOOK_PATHS = frozenset(
    path.replace("\\", "/").casefold() for path in LFS_HOOK_EXCLUDES
)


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


def _blob_transport_mode(root: Path) -> str:
    """hook 里的模式判定：记录缺失/不可读/非法一律按 `local`（fail-closed）。"""

    try:
        return blob_transport.read_mode(root)
    except Exception:  # noqa: BLE001 - 读不到记录时不能放行指针
        return blob_transport.TRANSPORT_LOCAL


def _index_has_lfs_attributes(root: Path, entries: dict[str, tuple[str, str]]) -> bool:
    """**索引里**的 `.gitattributes` 是否含对象区 LFS 规则（半套提交防护，P3-3）。

    只看索引（`git commit -- <path>` 的临时索引同样生效），不看工作树——工作树有规则
    但没随本次提交带上时，新 clone 里 `git lfs pull` 会静默无效。
    """

    mode_sha = entries.get(GITATTRIBUTES_NAME)
    if mode_sha is None:
        return False
    data = _blob_bytes(root, mode_sha[1])
    if data is None:
        return False
    text = data.decode("utf-8", errors="surrogateescape")
    return any(
        line.strip() == GITATTRIBUTES_LFS_RULE
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )


def check_staged(root: Path, *, allowed: list[str] | None = None) -> list[dict]:
    """返回拒绝项（空 = 通过）。每项含 `path`/`reason`/`detail`。

    `allowed` 传入列表时，把「受跟踪且**当前模式允许**的 LFS 指针对象路径」追加进去
    （回执用，不算拒绝）。指针只在 `lfs-swap` / `lfs-dedup` 模式下放行；`local`（含
    记录不可读）一律按真实对象拒绝——local 没有 LFS 可拉，提交后对象永久缺失。
    """

    entries = _index_entries(root)
    threshold = blob_policy.large_text_threshold(root)
    transport = _blob_transport_mode(root)
    pointers_allowed = transport in blob_transport.LFS_MODES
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
        if path.replace("\\", "/").casefold() in _LFS_HOOK_PATHS:
            # 机器产物：git-lfs 自己会重新生成，进仓后强推/换机器会互相覆盖
            errors.append(
                {
                    "path": path,
                    "reason": "lfs_hook_tracked",
                    "detail": (
                        "这是 git-lfs 自动安装的转发 hook（机器产物），不入库；"
                        "请用 `sa blob switch` 或重新 `sa verify --install-hooks` "
                        "让其回到本机忽略（`.git/info/exclude`）"
                    ),
                }
            )
            continue
        if is_objects_path(path):
            data = _blob_bytes(root, sha)
            if data is not None and is_lfs_pointer(data):
                if pointers_allowed:
                    # blob-transport：lfs-swap/lfs-dedup 的对象指针是正常形态
                    if allowed is not None:
                        allowed.append(path)
                    continue
                errors.append(
                    {
                        "path": path,
                        "reason": "objects_tracked",
                        "detail": (
                            "对象区在 blob_transport=local 下不得进 git：这是 LFS 指针文本，"
                            "但 local 模式没有 LFS 可拉，提交后对象会永久缺失。"
                            "如确需 LFS：先 `sa blob switch <project> lfs-swap` 再提交"
                        ),
                    }
                )
                continue
            errors.append(
                {
                    "path": path,
                    "reason": "objects_tracked",
                    "detail": (
                        "Page 对象区（__files__/objects/）永不进 git；"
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
    if allowed and not _index_has_lfs_attributes(root, entries):
        errors.append(
            {
                "path": GITATTRIBUTES_NAME,
                "reason": "missing_lfs_attributes",
                "detail": (
                    f"对象以 LFS 指针提交，但本次索引里的 {GITATTRIBUTES_NAME} 缺 "
                    f"`{GITATTRIBUTES_LFS_RULE}`：新 clone 里 `git lfs pull` 会静默无效"
                    "（对象仍是指针）。先 `sa blob switch <project> lfs-swap` 并确保 "
                    f"{GITATTRIBUTES_NAME} 一并提交"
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
        allowed: list[str] = []
        errors = check_staged(root, allowed=allowed)
    except Exception as exc:  # noqa: BLE001 - 任何内部错误都 fail-closed
        print(f"[study-arca] pre-commit: 检查异常（fail-closed）：{exc}", file=sys.stderr)
        return 1

    if allowed:
        print(
            f"[study-arca] pre-commit：{len(allowed)} 个 LFS 指针对象（lfs-swap/dedup，允许提交）",
            file=sys.stderr,
        )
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
