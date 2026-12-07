"""layout-v2 薄转换器：旧页面布局 → `__xxx__` 零特例布局。

工单：`_dev/layout-v2`（1.4.0）。L1/L2 之后代码只认新布局，旧布局项目在迁移前不可读。
本模块给它们一条明确的迁移通道——**一张映射表 + 逐页改名 + 内嵌路径替换 + 校验**，
不做复杂机制，也不做双布局兼容。

命名表（01 §3）
---------------

===========================  ===========================
旧名                          新名
===========================  ===========================
``page.json``                 ``__page__.json``
``index.md``                  ``__index__.md``
``content.json``              ``__content__.json``
``index.manual.md``           ``__index__.manual.md``
``record.json``（项目根）      ``__record__.json``
``files/``                    ``__files__/``
===========================  ===========================

命令契约（01 §6.1）
--------------------

``sa migrate layout-v2 <project> [--dry-run] [--json] [--strict]``

1. **识别**：目标子树里只有新布局记号 → ``already``（幂等 no-op）；只有旧布局记号 →
   生成计划；同一位置新旧两名并存（真冲突）→ ``conflict``，不进入改名。
   跨页面「部分已迁、部分未迁」**不算冲突**——那是中断续跑（§6.1.5），计划按剩余工作生成。
2. **dry-run**：输出 ``sa.layout-migration-plan/1``：
   ``renames[]`` / ``edits[]`` / ``unknown[]`` / ``conflicts[]`` + 忠实统计，零写入。
3. **apply 顺序（不可颠倒）**：逐页改名 → 逐页 ``files/``→``__files__/``（对象 sha 校验）
   → 项目根 ``record.json`` → 内嵌路径替换 → ``.gitignore`` 增量 → 单次 commit。
4. **失败粒度**：单页失败只反向搬回该页；已完成的页保留；报告 ``breakpoint`` 并停止。
   编辑阶段失败则**整项目回滚**（页面 + record + 已写文件字节），不留「半新半旧且无 commit」。
   迁移前工作树不干净 → ``conflict/worktree_dirty``，拒绝把无关改动裹进迁移提交。
5. **不变量**：对象字节不经 git；``__cache__``/``__temp__`` 只跳过、不删；未知引用不猜。

内嵌路径识别（edits vs unknown）
---------------------------------

只扫 **JSON 文件**（不碰 Markdown/散文）。一个字符串值要成为 ``edits[]``，必须整串是
**真实存在的旧路径形状**：以 ``files/`` 段结尾于某个现存页面目录，且末段像文件名（带扩展名）。
散文（含空白/CJK 句子）与未解析路径（URL、前缀不存在）都不会被改写；疑似路径但无法确认的
进入 ``unknown[]``（默认只打印，``--strict`` 才阻断）。

``edits[].file`` 记录的是**迁移前**的项目相对路径；apply 会先完成 ``files/`` 改名，再把
该文件按同一映射换到 ``__files__/`` 下改写——报告里的字段路径因此对 dry-run 用户最直观。
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

from arca_wiki.adapters.filesystem.errors import StructureError
from arca_wiki.adapters.filesystem.layout import (
    FILES_DIR,
    FILES_MANIFEST_NAME,
    FILES_SCHEMAS,
    MANUAL_ARCHIVE_NAME,
    OBJECTS_DIR_NAME,
    PAGE_META_NAME,
    PAGE_SCHEMA,
    PLAIN_BODY_NAME,
    PROJECT_RECORD_NAME,
    RICH_BODY_NAME,
    STORAGE_OBJECTS,
    ensure_space_gitignore,
    read_manifest,
    read_page_meta,
    scan_page_dirs,
)

SCHEMA = "sa.layout-migration-plan/1"
COMMAND = "migrate layout-v2"
COMMIT_MESSAGE = "migrate: layout v2"
STATUS_ALREADY = "already"
STATUS_PLANNED = "planned"
STATUS_MIGRATED = "migrated"
STATUS_CONFLICT = "conflict"
STATUS_FAILED = "failed"

OLD_FILES_DIR = "files"
OLD_RECORD_NAME = "record.json"
OLD_PAGE_META = "page.json"
OLD_PLAIN_BODY = "index.md"
OLD_RICH_BODY = "content.json"
OLD_MANUAL = "index.manual.md"

#: 页面内四件套的改名表（顺序即 apply 顺序）
PAGE_FILE_MAP: tuple[tuple[str, str], ...] = (
    (OLD_PAGE_META, PAGE_META_NAME),
    (OLD_PLAIN_BODY, PLAIN_BODY_NAME),
    (OLD_RICH_BODY, RICH_BODY_NAME),
    (OLD_MANUAL, MANUAL_ARCHIVE_NAME),
)

#: 扫描页面时永不进入的结构目录（按「页面根下 __*__ 一律固有结构」的同一规则）
_DOT_PREFIX = "."


class LayoutMigrationError(ValueError):
    """转换器输入/目标不可迁移（与「迁移发现冲突」区分：那是报告项，不是异常）。"""


@dataclass
class PagePlan:
    rel: str
    path: Path
    file_renames: list[tuple[str, str]] = field(default_factory=list)
    files_move: bool = False
    files_merge: bool = False


@dataclass
class Scan:
    root: Path
    pages: list[PagePlan] = field(default_factory=list)
    record_rename: bool = False
    renames: list[dict[str, str]] = field(default_factory=list)
    edits: list[dict[str, str]] = field(default_factory=list)
    unknown: list[dict[str, str]] = field(default_factory=list)
    conflicts: list[dict[str, str]] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    is_project: bool = False


# ---------------------------------------------------------------------------
# 目标解析与遍历
# ---------------------------------------------------------------------------


def _resolve_target(raw: str | Path) -> Path:
    """把 ``<project>`` 解析成目录：显式目录/项目 id；也接受 Space 目录（只迁根页）。

    Space 目录作为目标时**不进入项目目录**（项目是独立迁移单元、各有自己的 git），
    这样 L4 可以先迁 Space 根页，再逐项目迁移。
    """

    candidate = Path(raw)
    if candidate.is_dir():
        return candidate.resolve()

    # 项目 id / 短名：在当前目录向上找 Space
    from .. import refs

    start = Path.cwd()
    space = refs.find_ancestor_space(start)
    if space is not None:
        target = space.root / str(raw)
        if target.is_dir():
            return target.resolve()
    raise LayoutMigrationError(f"目标目录不存在，且无法按项目 id 解析：{raw}")


def _is_structural_dir(name: str) -> bool:
    if name.startswith(_DOT_PREFIX):
        return True
    if name.startswith("__") and name.endswith("__"):
        return True
    return name == OLD_FILES_DIR


def _is_project_root(directory: Path) -> bool:
    return (directory / OLD_RECORD_NAME).is_file() or (directory / PROJECT_RECORD_NAME).is_file()


def _iter_page_dirs(root: Path) -> Iterator[Path]:
    """自顶向下收集页面目录；不进入 ``files/``/``__xxx__``/点目录，也不穿过项目边界。

    目标自身即使是项目根也照常收集（它是本次迁移单元）；其下的**其它**项目根不展开。
    """

    def walk(current: Path) -> Iterator[Path]:
        has_page = (current / OLD_PAGE_META).is_file() or (current / PAGE_META_NAME).is_file()
        if has_page:
            yield current
        try:
            children = sorted(current.iterdir(), key=lambda item: item.name)
        except OSError:
            return
        for child in children:
            if not child.is_dir():
                continue
            if _is_structural_dir(child.name):
                continue
            if _is_project_root(child):
                continue
            yield from walk(child)

    yield from walk(root)


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix() if path != root else ""


def _join(rel: str, name: str) -> str:
    return f"{rel}/{name}" if rel else name


# ---------------------------------------------------------------------------
# 扫描 / 计划
# ---------------------------------------------------------------------------


def scan_layout(target: str | Path, *, strict: bool = False) -> Scan:
    """只读扫描：生成改名/内嵌路径/未知/冲突清单与统计。"""

    root = _resolve_target(target)
    if not root.is_dir():
        raise LayoutMigrationError(f"不是目录：{root}")
    if not (
        (root / OLD_PAGE_META).is_file()
        or (root / PAGE_META_NAME).is_file()
        or (root / OLD_RECORD_NAME).is_file()
        or (root / PROJECT_RECORD_NAME).is_file()
    ):
        raise LayoutMigrationError(
            f"目标既不是页面也不是项目根（缺 page.json/__page__.json/record.json）：{root}"
        )

    scan = Scan(root=root)
    scan.is_project = _is_project_root(root)
    manifest_entries = 0
    object_count = 0
    object_bytes = 0

    for page_dir in _iter_page_dirs(root):
        rel = _rel(root, page_dir)
        plan = PagePlan(rel=rel, path=page_dir)

        # ---- 同一位置新旧并存 = 真冲突 ------------------------------------
        for old_name, new_name in PAGE_FILE_MAP:
            old_path = page_dir / old_name
            new_path = page_dir / new_name
            if old_path.is_file() and new_path.is_file():
                scan.conflicts.append(
                    _conflict("target_exists", _join(rel, old_name), f"{old_name} 与 {new_name} 同时存在")
                )

        # ---- 页面可读性 ----------------------------------------------------
        if (page_dir / OLD_PAGE_META).is_file() or (page_dir / PAGE_META_NAME).is_file():
            _check_page_meta(scan, page_dir, rel)
        _check_page_body(scan, page_dir, rel)

        # ---- 四件套改名 ----------------------------------------------------
        for old_name, new_name in PAGE_FILE_MAP:
            old_path = page_dir / old_name
            new_path = page_dir / new_name
            if old_path.is_file() and not new_path.exists():
                plan.file_renames.append((old_name, new_name))
                scan.renames.append(
                    {"from": _join(rel, old_name), "to": _join(rel, new_name), "kind": "page_file"}
                )

        # ---- files/ 目录 ---------------------------------------------------
        old_files = page_dir / OLD_FILES_DIR
        new_files = page_dir / FILES_DIR
        if old_files.is_dir() and new_files.is_dir():
            if _files_dirs_mergeable(old_files, new_files):
                plan.files_move = True
                plan.files_merge = True
                scan.renames.append(
                    {
                        "from": _join(rel, OLD_FILES_DIR),
                        "to": _join(rel, FILES_DIR),
                        "kind": "files_dir_resume",
                    }
                )
            else:
                scan.conflicts.append(
                    _conflict(
                        "target_exists",
                        _join(rel, OLD_FILES_DIR),
                        f"{OLD_FILES_DIR}/ 与 {FILES_DIR}/ 同时存在且内容不一致（无法判定合并方向）",
                    )
                )
        elif old_files.is_dir():
            plan.files_move = True
            scan.renames.append(
                {"from": _join(rel, OLD_FILES_DIR), "to": _join(rel, FILES_DIR), "kind": "files_dir"}
            )

        # ---- manifest / 对象校验 ------------------------------------------
        files_dir = new_files if new_files.is_dir() else old_files
        alt_dir = old_files if files_dir == new_files else new_files
        if files_dir.is_dir():
            entries, count, size, conflicts = _scan_files_dir(
                root, rel, files_dir, alt_dir if alt_dir.is_dir() else None
            )
            manifest_entries += entries
            object_count += count
            object_bytes += size
            scan.conflicts.extend(conflicts)

        scan.pages.append(plan)

    # ---- 项目根 record ----------------------------------------------------
    old_record = root / OLD_RECORD_NAME
    new_record = root / PROJECT_RECORD_NAME
    if old_record.is_file() and new_record.is_file():
        scan.conflicts.append(
            _conflict("target_exists", OLD_RECORD_NAME, "record.json 与 __record__.json 同时存在")
        )
    elif old_record.is_file():
        if not _valid_json_object(old_record):
            scan.conflicts.append(
                _conflict("page_unreadable", OLD_RECORD_NAME, "record.json 不是合法 JSON 对象")
            )
        else:
            scan.record_rename = True
            scan.renames.append(
                {"from": OLD_RECORD_NAME, "to": PROJECT_RECORD_NAME, "kind": "project_record"}
            )

    # ---- 内嵌旧路径（只读扫 JSON） ---------------------------------------
    edits, unknown = _scan_embedded_paths(root)
    scan.edits = edits
    scan.unknown = unknown

    scan.stats = {
        "pages": len(scan.pages),
        "files": manifest_entries,
        "objects": object_count,
        "object_bytes": object_bytes,
        "renames": len(scan.renames),
        "edits": len(scan.edits),
        "unknown": len(scan.unknown),
        "conflicts": len(scan.conflicts),
    }
    if strict and scan.unknown and not scan.conflicts:
        scan.conflicts.append(
            _conflict(
                "unknown_reference",
                scan.unknown[0].get("file", ""),
                f"--strict：存在 {len(scan.unknown)} 条无法判定的疑似路径",
            )
        )
        scan.stats["conflicts"] = len(scan.conflicts)
    return scan


def _conflict(kind: str, path: str, detail: str) -> dict[str, str]:
    return {"kind": kind, "path": path, "detail": detail}


def _valid_json_object(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict)


def _check_page_meta(scan: Scan, page_dir: Path, rel: str) -> None:
    meta = page_dir / PAGE_META_NAME if (page_dir / PAGE_META_NAME).is_file() else page_dir / OLD_PAGE_META
    try:
        data = json.loads(meta.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        scan.conflicts.append(
            _conflict("page_unreadable", _join(rel, meta.name), f"元信息不是合法 JSON：{exc}")
        )
        return
    if not isinstance(data, dict) or data.get("schema") != PAGE_SCHEMA or not isinstance(
        data.get("page_id"), str
    ):
        scan.conflicts.append(
            _conflict(
                "page_unreadable",
                _join(rel, meta.name),
                f"页面元信息必须是 {PAGE_SCHEMA} 且含 page_id",
            )
        )


def _check_page_body(scan: Scan, page_dir: Path, rel: str) -> None:
    """正文权威必须存在且（Rich 时）可解析；缺正文/坏 JSON 都是「页面不可读」。"""

    plain = page_dir / PLAIN_BODY_NAME
    if not plain.is_file():
        plain = page_dir / OLD_PLAIN_BODY
    rich = page_dir / RICH_BODY_NAME
    if not rich.is_file():
        rich = page_dir / OLD_RICH_BODY
    if not plain.is_file() and not rich.is_file():
        scan.conflicts.append(
            _conflict(
                "page_unreadable",
                rel or "<root>",
                f"缺正文权威（{PLAIN_BODY_NAME}/{RICH_BODY_NAME}）",
            )
        )
        return
    if rich.is_file():
        try:
            data = json.loads(rich.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            scan.conflicts.append(
                _conflict("page_unreadable", _join(rel, rich.name), f"Rich 正文不是合法 JSON：{exc}")
            )
            return
        if not isinstance(data, dict) or data.get("schema") != "wiki-content/v1":
            scan.conflicts.append(
                _conflict("page_unreadable", _join(rel, rich.name), "Rich 正文 schema 不是 wiki-content/v1")
            )


def _scan_files_dir(
    root: Path,
    rel: str,
    files_dir: Path,
    fallback_dir: Path | None = None,
) -> tuple[int, int, int, list[dict[str, str]]]:
    """统计 manifest 条目/对象/字节，并校验对象字节 sha（apply 前就拒绝篡改）。"""

    conflicts: list[dict[str, str]] = []
    manifest_path = files_dir / FILES_MANIFEST_NAME
    if not manifest_path.is_file() and fallback_dir is not None:
        fallback_manifest = fallback_dir / FILES_MANIFEST_NAME
        if fallback_manifest.is_file():
            manifest_path = fallback_manifest
    if not manifest_path.is_file():
        return 0, 0, 0, conflicts

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        conflicts.append(
            _conflict("page_unreadable", _join(rel, f"{files_dir.name}/{FILES_MANIFEST_NAME}"), f"manifest 不是合法 JSON：{exc}")
        )
        return 0, 0, 0, conflicts
    if not isinstance(data, dict) or data.get("schema") not in FILES_SCHEMAS:
        conflicts.append(
            _conflict(
                "page_unreadable",
                _join(rel, f"{files_dir.name}/{FILES_MANIFEST_NAME}"),
                "manifest schema 不是 wiki-files/v1|v2",
            )
        )
        return 0, 0, 0, conflicts

    entries = data.get("files") or []
    if not isinstance(entries, list):
        conflicts.append(
            _conflict(
                "page_unreadable",
                _join(rel, f"{files_dir.name}/{FILES_MANIFEST_NAME}"),
                "manifest.files 必须是数组",
            )
        )
        return 0, 0, 0, conflicts

    objects_dir = files_dir / OBJECTS_DIR_NAME
    object_count = 0
    object_bytes = 0
    seen_objects: set[str] = set()
    search_dirs = [objects_dir]
    if fallback_dir is not None:
        search_dirs.append(fallback_dir / OBJECTS_DIR_NAME)
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for obj in directory.rglob("*"):
            if not obj.is_file():
                continue
            obj_rel = obj.relative_to(directory).as_posix()
            if obj_rel in seen_objects:
                continue
            seen_objects.add(obj_rel)
            object_count += 1
            try:
                object_bytes += obj.stat().st_size
            except OSError:
                pass

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            conflicts.append(
                _conflict("page_unreadable", _join(rel, f"{files_dir.name}/{FILES_MANIFEST_NAME}"), f"files[{index}] 不是对象")
            )
            continue
        if entry.get("storage") != STORAGE_OBJECTS:
            continue
        sha = entry.get("sha256")
        size = entry.get("size")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            conflicts.append(
                _conflict(
                    "page_unreadable",
                    _join(rel, f"{files_dir.name}/{FILES_MANIFEST_NAME}"),
                    f"files[{index}].sha256 非法：{sha!r}",
                )
            )
            continue
        candidates = [files_dir / OBJECTS_DIR_NAME / sha[:2] / sha[2:4] / sha]
        if fallback_dir is not None:
            candidates.append(fallback_dir / OBJECTS_DIR_NAME / sha[:2] / sha[2:4] / sha)
        obj_path = next((path for path in candidates if path.is_file()), candidates[0])
        if not obj_path.is_file():
            conflicts.append(
                _conflict(
                    "object_missing",
                    _rel(root, obj_path),
                    f"manifest 声明的对象不在位（files[{index}]）",
                )
            )
            continue
        try:
            actual_size = obj_path.stat().st_size
        except OSError as exc:
            conflicts.append(_conflict("object_missing", _rel(root, obj_path), f"对象不可读：{exc}"))
            continue
        if isinstance(size, int) and actual_size != size:
            conflicts.append(
                _conflict(
                    "object_sha_mismatch",
                    _rel(root, obj_path),
                    f"对象大小不符（manifest {size}，实际 {actual_size}）",
                )
            )
            continue
        actual_sha = _sha256_file(obj_path)
        if actual_sha != sha:
            conflicts.append(
                _conflict(
                    "object_sha_mismatch",
                    _rel(root, obj_path),
                    f"对象 sha 不符（manifest {sha}，实际 {actual_sha}）",
                )
            )

    return len(entries), object_count, object_bytes, conflicts


def _files_dirs_mergeable(src: Path, dst: Path) -> bool:
    """中断续跑判定：目标目录是源目录的「已搬子集」，且同名文件 sha 全对。"""

    try:
        src_files = {_rel(src, p): p for p in src.rglob("*") if p.is_file()}
        dst_files = {_rel(dst, p): p for p in dst.rglob("*") if p.is_file()}
    except OSError:
        return False
    if not set(dst_files).issubset(src_files):
        return False
    for rel, dst_path in dst_files.items():
        src_path = src_files[rel]
        try:
            if dst_path.stat().st_size != src_path.stat().st_size:
                return False
            if _sha256_file(dst_path) != _sha256_file(src_path):
                return False
        except OSError:
            return False
    return True


# ---------------------------------------------------------------------------
# 内嵌旧路径识别
# ---------------------------------------------------------------------------

_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _scan_embedded_paths(root: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    edits: list[dict[str, str]] = []
    unknown: list[dict[str, str]] = []
    for path in _iter_json_files(root):
        rel = _rel(root, path)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        for field, value in _walk_strings(data):
            decision, new_value = _classify_embedded(root, value)
            if decision == "edit":
                edits.append({"file": rel, "field": field, "old": value, "new": new_value})
            elif decision == "unknown":
                unknown.append({"file": rel, "field": field, "value": value})
    return edits, unknown


def _iter_json_files(root: Path) -> Iterator[Path]:
    skip_dirs = {".git", "__cache__", "__temp__", OBJECTS_DIR_NAME, ".wiki"}
    for current, dirs, files in os.walk(root):
        keep: list[str] = []
        for name in dirs:
            if name in skip_dirs or name.startswith(".pytest"):
                continue
            child = Path(current) / name
            if child != root and _is_project_root(child):
                continue
            keep.append(name)
        dirs[:] = sorted(keep)
        for name in sorted(files):
            if name.endswith(".json"):
                yield Path(current) / name


def _walk_strings(value: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk_strings(item, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_strings(item, f"{prefix}[{index}]")
    elif isinstance(value, str):
        yield prefix, value


def _classify_embedded(root: Path, value: str) -> tuple[str | None, str]:
    """返回 ``(edit|unknown|None, 新值)``；只有**整串是现存旧路径**才判 edit。"""

    if not value or not value.strip() or value != value.strip():
        return None, value
    if any(ch.isspace() for ch in value):
        return None, value

    # URL / 外部绝对路径：形状不是本地布局，只提示不修改
    if "://" in value or value.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", value):
        if "/files/" in value.replace("\\", "/"):
            return "unknown", value
        return None, value

    normalized = value.replace("\\", "/")
    stripped = normalized.rstrip("/")
    if stripped == OLD_FILES_DIR or stripped.endswith("/" + OLD_FILES_DIR):
        # 整串是目录型引用（`files/` 或 `<page>/files/`）：不自动改，但必须提示
        return "unknown", value

    segments = normalized.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        return None, value

    for index, segment in enumerate(segments):
        if segment != OLD_FILES_DIR:
            continue
        prefix = "/".join(segments[:index])
        tail = segments[index + 1 :]
        if not tail:
            continue
        page_dir = root / prefix if prefix else root
        if not ((page_dir / OLD_FILES_DIR).is_dir() or (page_dir / FILES_DIR).is_dir()):
            continue
        if not _EXT_RE.search(tail[-1]):
            continue
        new_value = "/".join([*segments[:index], FILES_DIR, *tail])
        return "edit", new_value

    # 疑似路径：含 files/ 段、无空白、末段像文件，但前缀无法落到现存页面
    if OLD_FILES_DIR in segments and _EXT_RE.search(segments[-1]):
        return "unknown", value
    return None, value


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rename(src: Path, dst: Path) -> None:
    os.replace(src, dst)


def _move_files(src: Path, dst: Path) -> None:
    """``files/`` → ``__files__/``：同卷 rename；跨卷/中断残留按文件 sha 续跑。"""

    if src.is_dir() and dst.is_dir():
        _merge_files_tree(src, dst)
        shutil.rmtree(src)
        return
    if not src.is_dir():
        return
    try:
        _rename(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        _merge_files_tree(src, dst)
        shutil.rmtree(src)


def _merge_files_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for current, _dirs, files in os.walk(src):
        rel_dir = Path(current).relative_to(src)
        target_dir = dst / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            source = Path(current) / name
            target = target_dir / name
            if target.exists():
                if target.stat().st_size != source.stat().st_size or _sha256_file(target) != _sha256_file(source):
                    raise LayoutMigrationError(
                        f"续跑冲突：{target} 已存在且与 {source} 内容不一致"
                    )
                source.unlink()
            else:
                _rename(source, target)


def _verify_page(root: Path, rel: str) -> None:
    """单页改完立即校验：可扫描 / 元信息可读 / manifest 可读 / 对象 sha 对上。"""

    directory = root / rel if rel else root
    try:
        read_page_meta(str(root), rel)
    except StructureError as exc:
        raise LayoutMigrationError(f"页面 {rel or '<root>'} 元信息不可读：{exc.message}") from exc

    has_body = (directory / PLAIN_BODY_NAME).is_file() or (directory / RICH_BODY_NAME).is_file()
    if not has_body:
        raise LayoutMigrationError(f"页面 {rel or '<root>'} 缺正文权威（{PLAIN_BODY_NAME}/{RICH_BODY_NAME}）")

    entries, _notices = read_manifest(str(root), rel)
    objects_dir = directory / FILES_DIR / OBJECTS_DIR_NAME
    for entry in entries:
        if entry.storage != STORAGE_OBJECTS:
            continue
        obj_path = objects_dir / entry.sha256[:2] / entry.sha256[2:4] / entry.sha256
        if not obj_path.is_file():
            raise LayoutMigrationError(f"页面 {rel or '<root>'} 对象不在位：{obj_path}")
        if obj_path.stat().st_size != entry.size:
            raise LayoutMigrationError(f"页面 {rel or '<root>'} 对象大小不符：{obj_path}")
        if _sha256_file(obj_path) != entry.sha256:
            raise LayoutMigrationError(f"页面 {rel or '<root>'} 对象 sha 不符：{obj_path}")

    scanned = {page.relative for page in scan_page_dirs(str(root)).page_dirs}
    if rel not in scanned:
        raise LayoutMigrationError(f"页面 {rel or '<root>'} 迁移后不可被扫描")


def _rollback_page(root: Path, page: PagePlan, done: list[tuple[Path, Path]], files_moved: bool) -> list[str]:
    problems: list[str] = []
    if files_moved:
        try:
            _move_files(page.path / FILES_DIR, page.path / OLD_FILES_DIR)
        except Exception as exc:  # noqa: BLE001 - 回滚失败必须如实报
            problems.append(f"files 回滚失败：{exc}")
    for new_path, old_path in reversed(done):
        try:
            if new_path.exists() and not old_path.exists():
                _rename(new_path, old_path)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{_rel(root, new_path)} 回滚失败：{exc}")
    return problems


def _apply_pages(scan: Scan) -> tuple[bool, dict[str, Any] | None]:
    root = scan.root
    migrated_pages: list[str] = []
    for page in scan.pages:
        done: list[tuple[Path, Path]] = []
        files_moved = False
        try:
            for old_name, new_name in page.file_renames:
                old_path = page.path / old_name
                new_path = page.path / new_name
                _rename(old_path, new_path)
                done.append((new_path, old_path))
            if page.files_move:
                files_moved = True
                _move_files(page.path / OLD_FILES_DIR, page.path / FILES_DIR)
            _verify_page(root, page.rel)
        except Exception as exc:  # noqa: BLE001 - 失败要带断点返回，不静默
            problems = _rollback_page(root, page, done, files_moved)
            return False, {
                "page": page.rel or "<root>",
                "error": f"{type(exc).__name__}: {exc}",
                "rollback": "ok" if not problems else "partial",
                "rollback_problems": problems,
                "completed_pages": migrated_pages,
            }
        migrated_pages.append(page.rel or "<root>")
    return True, {"completed_pages": migrated_pages}


def _rollback_all_pages(scan: Scan) -> list[str]:
    """把本轮实际改过的页面全部反向搬回（编辑阶段失败时使用）。"""

    problems: list[str] = []
    for page in reversed(scan.pages):
        if not page.file_renames and not page.files_move:
            continue
        if page.files_move and (page.path / FILES_DIR).is_dir():
            try:
                _move_files(page.path / FILES_DIR, page.path / OLD_FILES_DIR)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{page.rel or '<root>'}/__files__ 回滚失败：{exc}")
        for old_name, new_name in reversed(page.file_renames):
            old_path = page.path / old_name
            new_path = page.path / new_name
            try:
                if new_path.exists() and not old_path.exists():
                    _rename(new_path, old_path)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{page.rel or '<root>'}/{new_name} 回滚失败：{exc}")
    return problems


def _prepare_edits(scan: Scan) -> dict[str, Any]:
    """在**任何改名之前**读源文件、按旧值去重并预检全部字面量。

    P2-1：同一文件里两个字段持相同旧路径时，只做一次 `replace` 就会把两处都改掉；
    这里按 ``old`` 去重，避免第二个 item 再找已消失的字面量。
    """

    root = scan.root
    grouped: dict[str, list[dict[str, str]]] = {}
    for edit in scan.edits:
        grouped.setdefault(edit["file"], []).append(edit)

    files: list[dict[str, Any]] = []
    replacements = 0
    for file_rel, items in grouped.items():
        actual_rel = _migrated_file_rel(root, file_rel)
        source = root / file_rel
        if not source.is_file():
            source = root / actual_rel
        if not source.is_file():
            raise LayoutMigrationError(f"内嵌路径文件不存在：{file_rel}")
        raw = source.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig")

        unique: dict[str, str] = {}
        for item in items:
            old, new = item["old"], item["new"]
            if old in unique and unique[old] != new:
                raise LayoutMigrationError(
                    f"{file_rel} 同一旧路径出现不同新值：{old!r}（字段 {item['field']}）"
                )
            unique.setdefault(old, new)
        for old, new in unique.items():
            literal_old = json.dumps(old, ensure_ascii=False)
            literal_new = json.dumps(new, ensure_ascii=False)
            if literal_old in text:
                text = text.replace(literal_old, literal_new)
                continue
            literal_old_ascii = json.dumps(old)
            if literal_old_ascii in text:
                text = text.replace(literal_old_ascii, json.dumps(new))
                continue
            raise LayoutMigrationError(
                f"{file_rel} 缺少预期字符串 {old!r}（迁移前预检）"
            )
        replacements += len(unique)
        files.append(
            {
                "actual": root / actual_rel,
                "actual_rel": actual_rel,
                "source_rel": file_rel if (root / file_rel).is_file() else actual_rel,
                "raw": raw,
                "text": text,
                "bom": bom,
            }
        )

    return {"files": files, "fields": sum(len(items) for items in grouped.values()), "replacements": replacements}


def _write_edits(prepared: dict[str, Any]) -> dict[str, Any]:
    for item in prepared["files"]:
        tmp = item["actual"].with_suffix(item["actual"].suffix + ".layout-v2.tmp")
        payload = item["text"].encode("utf-8")
        if item["bom"]:
            payload = b"\xef\xbb\xbf" + payload
        tmp.write_bytes(payload)
        _rename(tmp, item["actual"])
    return {
        "files": len(prepared["files"]),
        "edits": prepared["fields"],
        "replacements": prepared["replacements"],
    }


def _restore_edited_sources(scan: Scan, prepared: dict[str, Any]) -> list[str]:
    """编辑写入失败时把已写文件恢复成迁移前字节（页面回滚之后调用）。"""

    problems: list[str] = []
    for item in prepared["files"]:
        target = scan.root / item["source_rel"]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(item["raw"])
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{item['source_rel']} 内容回滚失败：{exc}")
        for leftover in (
            scan.root / item["actual_rel"],
            target,
        ):
            tmp = leftover.with_suffix(leftover.suffix + ".layout-v2.tmp")
            try:
                if tmp.is_file():
                    tmp.unlink()
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{tmp} 暂存清理失败：{exc}")
    return problems


def _migrated_file_rel(root: Path, rel: str) -> str:
    """把迁移前的项目相对路径里的页面 ``files/`` 段换成 ``__files__``。"""

    segments = rel.split("/")
    for index, segment in enumerate(segments):
        if segment != OLD_FILES_DIR:
            continue
        prefix = "/".join(segments[:index])
        page_dir = root / prefix if prefix else root
        if (page_dir / OLD_FILES_DIR).is_dir() or (page_dir / FILES_DIR).is_dir():
            segments[index] = FILES_DIR
            break
    return "/".join(segments)


def _git_worktree_dirty(root: Path) -> str | None:
    """迁移前工作树是否干净；不干净返回 `git status --porcelain` 摘要（无 git 视为干净）。"""

    if not (root / ".git").exists():
        return None
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        return f"git status 失败：{(result.stderr or result.stdout).strip()[:200]}"
    return result.stdout.strip() or None


def _git_commit(root: Path) -> dict[str, Any]:
    if not (root / ".git").exists():
        return {"status": "skipped", "reason": "not a git repository"}

    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )

    add = run(["add", "-A"])
    if add.returncode != 0:
        return {"status": "failed", "stage": "add", "detail": (add.stderr or add.stdout).strip()[:500]}

    identity: list[str] = []
    name = run(["config", "user.name"]).stdout.strip()
    email = run(["config", "user.email"]).stdout.strip()
    if not name:
        identity += ["-c", "user.name=study-arca"]
    if not email:
        identity += ["-c", "user.email=study-arca@local"]
    commit = run([*identity, "commit", "-q", "-m", COMMIT_MESSAGE])
    if commit.returncode != 0:
        detail = (commit.stdout or "") + (commit.stderr or "")
        if "nothing to commit" in detail:
            return {"status": "clean"}
        return {"status": "failed", "stage": "commit", "detail": detail.strip()[:500]}
    head = run(["rev-parse", "HEAD"]).stdout.strip()
    return {"status": "committed", "message": COMMIT_MESSAGE, "commit": head}


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def migrate_layout_v2(
    target: str | Path,
    *,
    dry_run: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """执行（或模拟）一个迁移单元；返回 ``sa.layout-migration-plan/1`` 形状的字典。"""

    scan = scan_layout(target, strict=strict)
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "command": COMMAND,
        "target": str(scan.root),
        "dry_run": bool(dry_run),
        "project": scan.is_project,
        "renames": scan.renames,
        "edits": scan.edits,
        "unknown": scan.unknown,
        "conflicts": scan.conflicts,
        "stats": scan.stats,
    }

    if scan.conflicts:
        result["status"] = STATUS_CONFLICT
        return result
    if not scan.renames:
        result["status"] = STATUS_ALREADY
        if not dry_run:
            # P3：新布局也可能缺受管 gitignore 规则；补齐是幂等增量，不改布局
            result["gitignore"] = ensure_space_gitignore(str(scan.root)).to_dict()
        return result

    dirty = _git_worktree_dirty(scan.root)
    if dirty:
        scan.conflicts.append(
            _conflict(
                "worktree_dirty",
                ".",
                "迁移前工作树有未提交改动，拒绝把无关改动裹进迁移提交："
                + "; ".join(dirty.splitlines()[:5]),
            )
        )
        scan.stats["conflicts"] = len(scan.conflicts)
        result["conflicts"] = scan.conflicts
        result["status"] = STATUS_CONFLICT
        return result

    if dry_run:
        result["status"] = STATUS_PLANNED
        return result

    # P2-2：编辑在**任何改名之前**预检；失败时项目尚未动过
    try:
        prepared_edits = _prepare_edits(scan)
    except LayoutMigrationError as exc:
        scan.conflicts.append(_conflict("edit_preflight", ".", str(exc)))
        scan.stats["conflicts"] = len(scan.conflicts)
        result["conflicts"] = scan.conflicts
        result["status"] = STATUS_CONFLICT
        return result

    ok, page_report = _apply_pages(scan)
    if not ok:
        result["status"] = STATUS_FAILED
        result["breakpoint"] = page_report
        return result

    if scan.record_rename:
        old_record = scan.root / OLD_RECORD_NAME
        new_record = scan.root / PROJECT_RECORD_NAME
        try:
            _rename(old_record, new_record)
        except Exception as exc:  # noqa: BLE001
            problems = _rollback_all_pages(scan)
            result["status"] = STATUS_FAILED
            result["breakpoint"] = {
                "stage": "record",
                "error": f"{type(exc).__name__}: {exc}",
                "rollback_problems": problems,
            }
            return result

    try:
        edit_report = _write_edits(prepared_edits)
    except Exception as exc:  # noqa: BLE001 - 编辑失败必须整项目回滚，不留半新半旧
        problems = _rollback_all_pages(scan)
        if scan.record_rename and (scan.root / PROJECT_RECORD_NAME).is_file():
            try:
                _rename(scan.root / PROJECT_RECORD_NAME, scan.root / OLD_RECORD_NAME)
            except Exception as rollback_exc:  # noqa: BLE001
                problems.append(f"record 回滚失败：{rollback_exc}")
        problems.extend(_restore_edited_sources(scan, prepared_edits))
        result["status"] = STATUS_FAILED
        result["breakpoint"] = {
            "stage": "embedded_paths",
            "error": f"{type(exc).__name__}: {exc}",
            "rollback": "ok" if not problems else "partial",
            "rollback_problems": problems,
            "completed_pages": page_report["completed_pages"],
        }
        return result

    gitignore = ensure_space_gitignore(str(scan.root)).to_dict()
    commit = _git_commit(scan.root)

    result["status"] = STATUS_MIGRATED
    result["applied"] = {
        "pages": page_report,
        "edits": edit_report,
        "gitignore": gitignore,
        "commit": commit,
    }
    return result


def report_lines(result: Mapping[str, Any]) -> list[str]:
    """人读摘要（``--json`` 时由 CLI 跳过）。"""

    status = result.get("status")
    stats = result.get("stats") or {}
    lines = [
        f"layout-v2: {status} · pages={stats.get('pages', 0)} files={stats.get('files', 0)} "
        f"objects={stats.get('objects', 0)} bytes={stats.get('object_bytes', 0)}"
    ]
    if status == STATUS_ALREADY:
        lines.append("  已是新布局：无动作")
    for item in result.get("renames") or []:
        lines.append(f"  rename {item.get('kind', '')}: {item['from']} -> {item['to']}")
    for item in result.get("edits") or []:
        lines.append(f"  edit {item['file']} {item['field']}: {item['old']} -> {item['new']}")
    for item in result.get("unknown") or []:
        lines.append(f"  unknown {item['file']} {item['field']}: {item['value']}")
    for item in result.get("conflicts") or []:
        lines.append(f"  conflict[{item['kind']}] {item['path']}: {item['detail']}")
    if result.get("breakpoint"):
        lines.append(f"  breakpoint: {json.dumps(result['breakpoint'], ensure_ascii=False)}")
    if result.get("gitignore"):
        lines.append(f"  gitignore: {result['gitignore'].get('status')}")
    if result.get("applied"):
        applied = result["applied"]
        lines.append(
            f"  applied: pages={len(applied['pages']['completed_pages'])} "
            f"edits={applied['edits']['edits']} gitignore={applied['gitignore']['status']} "
            f"commit={applied['commit']['status']}"
        )
    return lines
