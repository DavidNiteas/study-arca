"""原字节子树原语：把一棵只读目录树打成受管 zip File。

+ 任务书裁定 4「语义重构非结构迁移」——原字节树**打包 preserved**，
不做逐文件结构迁移。

语义
----

- ``preserve_tree(project_ref, source_dir_rel, *, label)`` 把 ``source_dir_rel``
  下的文件按**相对路径**打成一个 zip，写进项目根页的 ``__files__/preserved-<label>.zip``
  （受管 File，sha256 寻址；``preserved-bytes`` 语义：只读、不解释）；
- 同目录写一份 ``preserved-<label>.manifest.json``（``sa.preserved-tree/1``），
  记录源路径、``include`` 过滤维度（``null`` = 全树）、逐文件 sha256/字节数、
  zip 自身的 sha256/file_id——L3 字节层对账用；
- zip **确定性**：条目按路径排序、固定 zip 时间戳（1980-01-01），同一输入两次
  打包 sha256 相同（可入账、可对账）；
- ``include`` 可选 glob（相对 source 根）：用于只打包 ``outputs/*.record.json``
  一类「双历史」子集。

为什么写项目根页而不是各 session
--------------------------------

把整棵树挂到某个人为 session 上会伪造归属。项目根页是它们唯一诚实的落点。
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .. import refs
from ..entity import _substrate
from arca_wiki.adapters.filesystem import objects as wiki_objects
from arca_wiki.adapters.filesystem.layout import FILES_DIR, PROJECT_RECORD_NAME

SCHEMA = "sa.preserved-tree/1"
ZIP_MEDIA_TYPE = "application/zip"
MANIFEST_MEDIA_TYPE = "application/json"
_FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class PreserveError(ValueError):
    """preserve_tree 的输入/落点错误。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_label(label: str) -> str:
    raw = re.sub(r"[^a-z0-9-]+", "-", str(label).strip().lower()).strip("-")
    if raw:
        return raw[:48]
    return "tree-" + hashlib.sha256(str(label).encode("utf-8")).hexdigest()[:12]


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _iter_files(source: Path, include: Sequence[str] | None) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for current, dirnames, filenames in __import__("os").walk(source):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for name in filenames:
            path = Path(current) / name
            rel = path.relative_to(source).as_posix()
            if include and not any(fnmatch.fnmatch(rel, pattern) for pattern in include):
                continue
            found.append((rel, path))
    found.sort(key=lambda item: item[0])
    return found


def _zip_bytes(entries: Iterable[tuple[str, Path]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for rel, path in entries:
            info = zipfile.ZipInfo(rel, date_time=_FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    return buffer.getvalue()


def _authoritative_archive_path(project_ref: refs.ProjectRef, sha256: str) -> Path:
    return (
        project_ref.root
        / FILES_DIR
        / "objects"
        / sha256[:2]
        / sha256[2:4]
        / sha256
    )


def _managed_bytes(project_ref: refs.ProjectRef, filename: str, physical: Path) -> bytes | None:
    """受管文件字节：优先物化视图，否则按 manifest 从对象区取（M2 blob→objects）。"""

    if physical.is_file():
        return physical.read_bytes()
    page_manifest = project_ref.root / FILES_DIR / "manifest.json"
    try:
        index = json.loads(page_manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    for entry in index.get("files") or []:
        if not isinstance(entry, dict):
            continue
        if Path(str(entry.get("path") or "")).name != filename:
            continue
        if entry.get("storage") == "objects":
            space_root = project_ref.space_ref.root
            page_rel = project_ref.root.relative_to(space_root).as_posix()
            try:
                return wiki_objects.get(
                    str(space_root),
                    page_rel,
                    str(entry.get("sha256") or ""),
                    allow_hardlinks=_substrate.page_allows_hardlinks(
                        project_ref.space_ref, page_rel
                    ),
                )
            except Exception:  # noqa: BLE001
                return None
        break
    return None


def _reuse_existing(
    project_ref: refs.ProjectRef,
    *,
    slug: str,
    rel: str,
    label: str,
    records: list[dict[str, Any]],
    include: Sequence[str] | None = None,
) -> dict[str, Any] | None:
    """ C（W14 sha 短路）：源树逐文件 sha 与既有 manifest 一致 → 复用既有 zip。

        v1 的 preserved zip 是**确定性打包**（路径排序 + 固定时间戳），因此
        「逐文件 path/sha256/bytes 全等」⇒ zip 字节全等。命中即跳过重压缩与
        `put_file` 的全空间物化；只读 manifest + 校验既有 zip 的 sha。
    """

    page_files = project_ref.root / FILES_DIR
    manifest_path = page_files / f"preserved-{slug}.manifest.json"
    zip_path = page_files / f"preserved-{slug}.zip"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        return None
    if manifest.get("label") != label or str(manifest.get("source_dir") or "").strip("/") != rel:
        return None
    if (manifest.get("include") or None) != (list(include) if include else None):


        return None
    if manifest.get("entries") != records:
        return None
    zip_bytes = _managed_bytes(project_ref, zip_path.name, zip_path)
    if zip_bytes is None:
        return None
    digest = _sha256_bytes(zip_bytes)
    if digest != manifest.get("sha256"):
        return None
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = _sha256_bytes(manifest_bytes)
    manifest_file_id = None
    page_manifest = page_files / "manifest.json"
    if page_manifest.is_file():
        try:
            index = json.loads(page_manifest.read_text(encoding="utf-8"))
            for entry in index.get("files") or []:
                if (
                    isinstance(entry, dict)
                    and entry.get("sha256") == manifest_sha256
                    and str(entry.get("path") or "").endswith(manifest_path.name)
                ):
                    manifest_file_id = entry.get("file_id")
                    break
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    return {
        "label": label,
        "source_dir": rel,
        "include": list(include) if include else None,
        "file_id": manifest.get("file_id"),
        "sha256": manifest.get("sha256"),
        "file_count": manifest.get("file_count", len(records)),
        "total_bytes": manifest.get("total_bytes", sum(item["bytes"] for item in records)),
        "archive": manifest.get("archive") or zip_path.name,
        "archive_path": str(
            zip_path
            if zip_path.is_file()
            else _authoritative_archive_path(project_ref, str(manifest.get("sha256") or ""))
        ),
        "manifest_file_id": manifest_file_id,
        "manifest_sha256": manifest_sha256,
        "manifest": manifest_path.name,
        "manifest_path": str(manifest_path),
        "updated": False,
        "reused": True,
        "entries": records,
    }


def preserve_tree(
    project_ref: refs.ProjectRef,
    source_dir_rel: str,
    *,
    label: str,
    include: Sequence[str] | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    """把 ``source_dir_rel`` 目录树打包成项目根页下的受管 zip File。

    参数
    ----
    project_ref:
        目标项目（受管文件落在它的根页 ``__files__/``）。
    source_dir_rel:
        源目录相对路径。默认相对 ``project_ref.root``；迁移时传 ``source_root``
        指到 fixture 项目根，读 v0 原字节、写 v1 项目。
    label:
        人类可读标签（也决定文件名 slug，如 ``v0-report``）。
    include:
        可选 glob 列表（相对源目录）；``None`` = 全树。
    source_root:
        源根（默认 ``project_ref.root``）；仅读取，不写。
    """

    if not isinstance(project_ref, refs.ProjectRef):
        raise PreserveError(f"project_ref 必须是 ProjectRef：{project_ref!r}")
    rel = str(source_dir_rel).replace("\\", "/").strip("/")
    if not rel:
        raise PreserveError("source_dir_rel 不能为空（要打包整项目请显式给 '.'）")
    root = Path(source_root) if source_root is not None else project_ref.root
    source = (root / rel).resolve()
    try:
        source.relative_to(root.resolve())
    except ValueError as exc:
        raise PreserveError(f"源目录逃出源根：{source}（根 {root}）") from exc
    if rel == ".":
        source = root.resolve()
    if not source.is_dir():
        raise PreserveError(f"源目录不存在或不是目录：{source}")

    entries = _iter_files(source, include)
    slug = _safe_label(label)
    zip_name = f"preserved-{slug}.zip"
    manifest_name = f"preserved-{slug}.manifest.json"
    records: list[dict[str, Any]] = []
    total_bytes = 0
    for entry_rel, path in entries:
        payload = path.read_bytes()
        total_bytes += len(payload)
        records.append(
            {"path": entry_rel, "sha256": _sha256_bytes(payload), "bytes": len(payload)}
        )


    reused = _reuse_existing(
        project_ref, slug=slug, rel=rel, label=label, records=records, include=include
    )
    if reused is not None:
        return reused

    zip_payload = _zip_bytes(entries)

    record = refs.read_project_record(project_ref.root)
    page_id = record.get("root_page_id")
    if not isinstance(page_id, str) or not page_id:
        raise PreserveError(f"项目记录缺少 root_page_id：{project_ref.root / PROJECT_RECORD_NAME}")

    zip_result = _substrate.put_file(
        project_ref.space_ref,
        page_id=page_id,
        filename=zip_name,
        payload=zip_payload,
        media_type=ZIP_MEDIA_TYPE,
    )

    manifest = {
        "schema": SCHEMA,
        "label": label,
        "source_dir": rel,
        "include": list(include) if include else None,
        "source_root": str(root),
        "generated_at": _now(),
        "file_count": len(entries),
        "total_bytes": total_bytes,
        "sha256": zip_result["sha256"],
        "file_id": zip_result["file_id"],
        "archive": zip_name,
        "entries": records,
    }
    manifest_payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    manifest_result = _substrate.put_file(
        project_ref.space_ref,
        page_id=page_id,
        filename=manifest_name,
        payload=manifest_payload,
        media_type=MANIFEST_MEDIA_TYPE,
    )

    return {
        "label": label,
        "source_dir": rel,
        "include": list(include) if include else None,
        "file_id": zip_result["file_id"],
        "sha256": zip_result["sha256"],
        "file_count": len(entries),
        "total_bytes": total_bytes,
        "archive": zip_name,
        "archive_path": str(
            _authoritative_archive_path(project_ref, str(zip_result["sha256"]))
            if zip_result.get("storage") == "objects"
            else project_ref.root / FILES_DIR / zip_name
        ),
        "manifest_file_id": manifest_result["file_id"],
        "manifest_sha256": manifest_result["sha256"],
        "manifest": manifest_name,
        "manifest_path": str(project_ref.root / FILES_DIR / manifest_name),
        "updated": zip_result["updated"],
        "reused": False,
        "entries": records,
    }


__all__ = ["MANIFEST_MEDIA_TYPE", "PreserveError", "SCHEMA", "preserve_tree"]
