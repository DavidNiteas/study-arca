"""`__src__` 工作树摘要与 trust 记录（`sa.app-trust/1`）。

信任门（用户裁定 6.1 / 蓝图 R1）：`--allow-exec` 首次运行记录 `__src__` 代码摘要；
摘要不变则不再确认，改动代码需重新确认。摘要取**工作树**而非 commit，覆盖已跟踪文件
与未跟踪但未被忽略的文件：

    git -C <project> ls-files -z -c -o --exclude-standard -- <session>/__src__

`-c`（已跟踪）+ `-o`（未跟踪）+ `--exclude-standard`（应用自己的 `.gitignore` 生效）
合起来就是「git 可见文件」。每个文件按 git blob 身份算摘要：
`sha1(b"blob <len>\\0" + data)`；汇总与 `text_tree_hash` 同法：
`sha256("\\n".join(f"{path}\\0{blob_sha}" 排序))`，路径为 POSIX 且带 `__src__/` 前缀。

非 git 仓库退化为目录遍历 + 固定忽略集（`__pycache__/`、`*.pyc`、`node_modules/`、
`.venv/`、`dist/`、`target/`、`build/`）。符号链接 / 重解析点一律跳过（不跟出去，
避免摘要随链接目标漂移或逃出 `__src__`）。

trust 记录落 `__cache__/<app_id>/trust.json`（派生文件，可重建）：

```json
{"schema": "sa.app-trust/1", "digest": "<64 hex>", "confirmed_at": "<UTC ISO8601>"}
```

子进程（`git ls-files`）统一走 :func:`study_arca.app.runner.capture`：本包不直接
import `subprocess`（架构约束：app 包只有 `runner.py` 可启动进程）。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

from . import runner as _runner

TRUST_SCHEMA = "sa.app-trust/1"
TRUST_NAME = "trust.json"

SRC_DIR = "__src__"
CACHE_DIR = "__cache__"

#: 非 git 回退时按名字跳过的目录（任意深度）
FALLBACK_IGNORED_DIRS = frozenset(
    {"__pycache__", "node_modules", ".venv", "dist", "target", "build", ".git", ".hg", ".svn"}
)
#: 非 git 回退时跳过的文件后缀
FALLBACK_IGNORED_SUFFIXES: tuple[str, ...] = (".pyc",)

_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _session_root(session: Any) -> Path:
    from ..refs import is_entity_ref

    if is_entity_ref(session):
        return Path(session.root)
    return Path(session)


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _is_link_like(path: Path) -> bool:
    """符号链接或 Windows 重解析点（junction 等）：摘要一律跳过。"""

    try:
        info = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & _REPARSE_ATTR)


def blob_sha(data: bytes) -> str:
    """git blob 身份：`sha1(b"blob <len>\\0" + data)`。"""

    header = b"blob " + str(len(data)).encode("ascii") + b"\0"
    return hashlib.sha1(header + data).hexdigest()


def _relative_posix(root: Path, project: Path) -> str | None:
    try:
        return root.resolve().relative_to(project.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _git_visible_files(project: Path, session_rel: str) -> list[str] | None:
    """`git ls-files -c -o --exclude-standard` 的可见文件；非 git / 失败返回 `None`。"""

    pathspec = f"{session_rel}/{SRC_DIR}" if session_rel else SRC_DIR
    try:
        completed = _runner.capture(
            [
                "git",
                "-C",
                str(project),
                "ls-files",
                "-z",
                "-c",
                "-o",
                "--exclude-standard",
                "--",
                pathspec,
            ]
        )
    except (OSError, FileNotFoundError):
        return None
    if completed.returncode != 0:
        return None
    return [
        item.decode("utf-8", "surrogateescape").replace("\\", "/")
        for item in completed.stdout.split(b"\0")
        if item
    ]


def _walk_fallback(root: Path, src: Path) -> list[tuple[str, str]]:
    """目录遍历 + 固定忽略集（非 git 仓库的退化路径）。"""

    collected: list[tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in FALLBACK_IGNORED_DIRS
            and not _is_link_like(Path(dirpath) / name)
        )
        for name in sorted(filenames):
            if name.endswith(FALLBACK_IGNORED_SUFFIXES):
                continue
            target = Path(dirpath) / name
            if _is_link_like(target):
                continue
            try:
                payload = target.read_bytes()
            except OSError:
                continue
            collected.append((target.relative_to(root).as_posix(), blob_sha(payload)))
    return collected


def _finalize(pairs: list[tuple[str, str]]) -> tuple[str, list[tuple[str, str]]]:
    pairs = sorted(pairs, key=lambda item: item[0])
    payload = "\n".join(f"{path}\0{sha}" for path, sha in pairs).encode("utf-8")
    return hashlib.sha256(payload).hexdigest(), pairs


def src_digest(session: Any, project_root: Any) -> tuple[str, list[tuple[str, str]]]:
    """`__src__` 工作树摘要 + 参与摘要的文件清单。

    返回 `(digest, files)`，`files` 是 `[(posix_path, blob_sha), ...]` 按路径排序，
    `posix_path` 带 `__src__/` 前缀。`__src__` 不存在时返回空摘要（`sha256("")`）。
    """

    root = _session_root(session)
    project = Path(project_root)
    src = root / SRC_DIR
    if not src.is_dir():
        return _finalize([])

    session_rel = _relative_posix(root, project)
    if session_rel is not None:
        git_files = _git_visible_files(project, session_rel)
        if git_files is not None:
            prefix = f"{session_rel}/{SRC_DIR}/" if session_rel else f"{SRC_DIR}/"
            strip = len(prefix) - len(f"{SRC_DIR}/")
            pairs: list[tuple[str, str]] = []
            for relative in git_files:
                if not relative.startswith(prefix):
                    continue
                source_path = relative[strip:]
                target = project / relative
                if _is_link_like(target):
                    continue
                try:
                    payload = target.read_bytes()
                except OSError:
                    continue
                pairs.append((source_path, blob_sha(payload)))
            return _finalize(pairs)

    return _finalize(_walk_fallback(root, src))


# ---------------------------------------------------------------------------
# trust.json
# ---------------------------------------------------------------------------


def trust_path(session: Any, app_id: str) -> Path:
    return _session_root(session) / CACHE_DIR / app_id / TRUST_NAME


def read_trust(session: Any, app_id: str) -> dict[str, Any] | None:
    """读 trust 记录；缺失 / 损坏 / schema 不符都返回 `None`（派生文件可重建）。"""

    path = trust_path(session, app_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema") != TRUST_SCHEMA:
        return None
    return data


def write_trust(
    session: Any, app_id: str, digest: str, confirmed_at: str | None = None
) -> Path:
    """整文件写 trust 记录（`__cache__` 内，派生；UTF-8 + LF）。"""

    record = {
        "schema": TRUST_SCHEMA,
        "digest": digest,
        "confirmed_at": confirmed_at or _now(),
    }
    path = trust_path(session, app_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(body)
    return path


def confirm(
    session: Any, app_id: str, digest: str, *, confirmed_at: str | None = None
) -> dict[str, Any]:
    """确认一份摘要：写 `{digest, confirmed_at}` 并返回该记录。"""

    record = {
        "schema": TRUST_SCHEMA,
        "digest": digest,
        "confirmed_at": confirmed_at or _now(),
    }
    path = trust_path(session, app_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(body)
    return record


def is_trusted(session: Any, app_id: str, digest: str) -> bool:
    """当前记录的摘要是否等于 `digest`（摘要不变即已确认过）。"""

    record = read_trust(session, app_id)
    return bool(record) and record.get("digest") == digest


__all__ = [
    "CACHE_DIR",
    "FALLBACK_IGNORED_DIRS",
    "FALLBACK_IGNORED_SUFFIXES",
    "SRC_DIR",
    "TRUST_NAME",
    "TRUST_SCHEMA",
    "blob_sha",
    "confirm",
    "is_trusted",
    "read_trust",
    "src_digest",
    "trust_path",
    "write_trust",
]
