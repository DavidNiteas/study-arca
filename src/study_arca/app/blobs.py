"""app 读取：本地对象字节与「被引用的外部 blob（ref）」。

读取范围（用户裁定 6.1）：

- 本 session + 项目内文本 + 被引用的外部 blob（ref）；
- ref 对象**可能缺失**，app 必须按「引用不可用」容忍——所以本模块对缺失**不抛**，
  而是返回 `(None, <reason>)`；
- **不跨 session 遍历**：:func:`local_object_bytes` 只在本 session 页集内找。

ref 坐标 = manifest v2 条目的 `ref`：`{project, page, sha256, commit}`（见
`arca_wiki` 的 `MANIFEST_REF_KEYS` 与 `network fork` 的落盘）。`page` 是相对源项目根的
页面路径（根页为空串）。`commit` 是来源坐标的溯源凭证；对象字节不在 git 里（对象区
gitignored），所以实际读取取本地工作树的对象区，`commit` 不参与字节定位。

reason 码（稳定字符串，成功为空串）：

- `ref_incomplete`：ref 缺键 / 类型不对 / 摘要形态非法 / 页面路径逃逸；
- `project_not_found`：源项目在当前 Space 内解析不到；
- `object_missing`：对象字节不在位（折叠 / 未分发 / 缺文件）；
- `sha_mismatch`：读到的字节摘要与声明不符。
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Iterator, Mapping

import arca_wiki.adapters.filesystem.layout as wiki_layout

from .. import refs

CACHE_DIR = "__cache__"
SRC_DIR = "__src__"

REASON_REF_INCOMPLETE = "ref_incomplete"
REASON_PROJECT_NOT_FOUND = "project_not_found"
REASON_OBJECT_MISSING = "object_missing"
REASON_SHA_MISMATCH = "sha_mismatch"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _session_root(session: Any) -> Path:
    if refs.is_entity_ref(session):
        return Path(session.root)
    return Path(session)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.match(value))


def _iter_manifests(root: Path) -> Iterator[tuple[Path, tuple]]:
    """遍历本 session 页集里的每个 `__files__/manifest.json`。"""

    for dirpath, dirnames, filenames in os.walk(root):
        page_dir = Path(dirpath)
        manifest = page_dir / wiki_layout.FILES_DIR / wiki_layout.FILES_MANIFEST_NAME
        if manifest.is_file():
            try:
                page_rel = page_dir.relative_to(root).as_posix()
            except ValueError:
                page_rel = ""
            try:
                entries, _notices = wiki_layout.read_manifest(str(root), page_rel)
            except Exception:  # noqa: BLE001 - 单个页 manifest 坏掉不应拖垮整体读取
                entries = ()
            yield page_dir, entries
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".")
            and not (
                name.startswith(wiki_layout.NON_PAGE_DIR_PREFIX)
                and name.endswith(wiki_layout.NON_PAGE_DIR_SUFFIX)
            )
        )


def _read_entry_bytes(page_dir: Path, entry: Any) -> bytes | None:
    sha256 = entry.sha256
    if entry.storage == wiki_layout.STORAGE_OBJECTS:
        target = (
            page_dir
            / wiki_layout.FILES_DIR
            / wiki_layout.OBJECTS_DIR_NAME
            / sha256[:2]
            / sha256[2:4]
            / sha256
        )
    else:
        target = page_dir / wiki_layout.FILES_DIR / entry.path
    try:
        return target.read_bytes()
    except OSError:
        return None


def local_object_bytes(session: Any, sha256: str) -> tuple[bytes | None, str]:
    """在本 session 页集内按 sha256 找一份本地字节。

    `objects` 条目读对象区并校验摘要；`text` 条目读 `__files__/<path>`。找不到 /
    字节不符都返回 `(None, reason)`，不抛。
    """

    root = _session_root(session)
    missing = False
    mismatch = False
    for page_dir, entries in _iter_manifests(root):
        for entry in entries:
            if entry.sha256 != sha256:
                continue
            payload = _read_entry_bytes(page_dir, entry)
            if payload is None:
                missing = True
                continue
            if _sha256(payload) != sha256:
                mismatch = True
                continue
            return payload, ""
    if mismatch:
        return None, REASON_SHA_MISMATCH
    return None, REASON_OBJECT_MISSING


def _resolve_source_project(session: Any, project_id: Any) -> Any:
    if not isinstance(project_id, str) or not project_id:
        return None
    space = None
    if refs.is_entity_ref(session) and getattr(session, "project_ref", None) is not None:
        space = session.project_ref.space_ref
    root = _session_root(session)
    if space is None:
        try:
            space = refs.find_ancestor_space(root)
        except Exception:  # noqa: BLE001 - 无 Space 上下文时按解析失败处理
            space = None
    try:
        space_arg = space.root if isinstance(space, refs.SpaceRef) else space
        return refs.resolve_project(project_id, space=space_arg, start=root)
    except Exception:  # noqa: BLE001 - RefError / 项目不存在统一归为 project_not_found
        return None


def _normalize_page(relative: Any) -> str | None:
    if not isinstance(relative, str):
        return None
    raw = relative.replace("\\", "/")
    if raw.startswith("/") or _DRIVE_RE.match(raw):
        return None
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def read_ref_bytes(session: Any, ref: Mapping[str, Any]) -> tuple[bytes | None, str]:
    """读一条 ref 指向的外部 blob；缺失不抛，返回 `(None, reason)`。

    `ref = {project, page, sha256, commit}`。优先按源页 manifest 判定 `objects` / `text`
    并读对应字节；manifest 没登记时回退到对象区的确定性落点。
    """

    if not isinstance(ref, Mapping):
        return None, REASON_REF_INCOMPLETE
    project_id = ref.get("project")
    page_field = ref.get("page")
    sha256 = ref.get("sha256")
    commit = ref.get("commit")

    if not isinstance(project_id, str) or not project_id:
        return None, REASON_REF_INCOMPLETE
    if not isinstance(page_field, str):
        return None, REASON_REF_INCOMPLETE
    if not _is_sha256(sha256):
        return None, REASON_REF_INCOMPLETE
    if not isinstance(commit, str) or not commit:
        return None, REASON_REF_INCOMPLETE

    page_rel = _normalize_page(page_field)
    if page_rel is None:
        return None, REASON_REF_INCOMPLETE

    project = _resolve_source_project(session, project_id)
    if project is None:
        return None, REASON_PROJECT_NOT_FOUND

    project_root = Path(project.root)
    page_dir = project_root / page_rel if page_rel else project_root

    manifest = page_dir / wiki_layout.FILES_DIR / wiki_layout.FILES_MANIFEST_NAME
    if manifest.is_file():
        try:
            entries, _notices = wiki_layout.read_manifest(str(project_root), page_rel)
        except Exception:  # noqa: BLE001 - 坏 manifest 退化为对象区直读
            entries = ()
        else:
            for entry in entries:
                if entry.sha256 != sha256:
                    continue
                payload = _read_entry_bytes(page_dir, entry)
                if payload is None:
                    return None, REASON_OBJECT_MISSING
                if _sha256(payload) != sha256:
                    return None, REASON_SHA_MISMATCH
                return payload, ""

    direct = (
        page_dir
        / wiki_layout.FILES_DIR
        / wiki_layout.OBJECTS_DIR_NAME
        / sha256[:2]
        / sha256[2:4]
        / sha256
    )
    try:
        payload = direct.read_bytes()
    except OSError:
        return None, REASON_OBJECT_MISSING
    if _sha256(payload) != sha256:
        return None, REASON_SHA_MISMATCH
    return payload, ""


__all__ = [
    "CACHE_DIR",
    "REASON_OBJECT_MISSING",
    "REASON_PROJECT_NOT_FOUND",
    "REASON_REF_INCOMPLETE",
    "REASON_SHA_MISMATCH",
    "SRC_DIR",
    "local_object_bytes",
    "read_ref_bytes",
]
