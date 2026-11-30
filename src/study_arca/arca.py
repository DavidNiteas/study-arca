"""arca / Space / Project 业务操作（wiki 操作的业务组合）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.2（五层词汇 + arca 四规则 +
发现链 + 身份双轨）、§2.6 L2（arca 业务层 = wiki 操作层的业务组合绑定，永不直接触物理
层）、§2.9（Project 只建最小根页；v0 逻辑子树模板已废）。

依赖纪律（§2 分层铁律）：

- 只经 **arca_wiki 的公开 Python API** 触达底座（`adapters.filesystem.backend` +
  `core.space.commands`），**不走子进程调 `aw` CLI**，也不 import `arca_forge`；
- arca 只记成员短名 + 相对路径，不复制 Space 内部状态（§2.2 arca 规则 4）。

写入形态：本模块是唯一写 arca/space/project 的位置；引用解析与只读标记在
:mod:`study_arca.refs`。全部函数返回可 JSON 序列化的 payload，CLI 只负责打印。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.errors import AdapterRejected
from arca_wiki import fsops as wiki_fsops
from arca_wiki.core.identity.ids import mint_id, validate_space_id
from arca_wiki.core.space import commands as wiki_commands

from . import refs
from .refs import (
    ARCA_META_NAME,
    ARCA_SCHEMA,
    PROJECT_RECORD_NAME,
    PROJECT_SCHEMA,
    ArcaRef,
    ProjectRef,
    RefError,
    SpaceMember,
    SpaceRef,
)

__all__ = [
    "ArcaError",
    "SPACE_ROOT_PAGE_ID",
    "create_space",
    "init_arca",
    "list_projects",
    "new_project",
    "space_dir_for",
]

#: Space 根页的固定 PageId（与 wiki `init_space` 的默认同形；一个 Space 单根）
SPACE_ROOT_PAGE_ID = "page_root"

#: arca 默认承载根级文档的 Space 短名（§2.2 arca 规则 2：纯容器）
HOME_SPACE_NAME = "home"


class ArcaError(Exception):
    """arca 业务操作被拒绝（领域错误，CLI 层转成 `ProjectError` 的退出码口径）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _visible_entries(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(entry.name for entry in root.iterdir() if not entry.name.startswith("."))


def _write_arca_meta(arca: ArcaRef) -> Path:
    """整文件重写 `arca.json`：保留首次创建时间，刷新 `updated_at`（字段语义诚实，P3-4）。"""

    path = arca.root / ARCA_META_NAME
    payload = arca.to_dict()
    now = _now_iso()
    payload["created_at"] = arca.created_at or now
    payload["updated_at"] = now
    _write_json(path, payload)
    return path


def _space_id_for(short_name: str) -> str:
    """Space 短名 → `space_id`（学 wiki P1.6：不带前缀补 `space_`，非 ASCII 走稳定哈希）。"""

    slug = wiki_fsops.slugify_title(short_name)
    if not slug:
        import hashlib

        slug = "s" + hashlib.sha256(short_name.encode("utf-8")).hexdigest()[:8]
    try:
        return validate_space_id(f"space_{slug}")
    except Exception as exc:  # pragma: no cover - validate_space_id 抛 InvalidId
        raise ArcaError(f"space_id 非法（{short_name!r} → space_{slug}）：{exc}") from exc


def _init_space_dir(root: Path, short_name: str, *, force: bool = False) -> SpaceRef:
    """调 arca_wiki 的 `init_space` 建 Space 布局（`.wiki/space.json` + 根页）。"""

    root.mkdir(parents=True, exist_ok=True)
    try:
        meta = wiki_backend.init_space(
            str(root),
            space_id=_space_id_for(short_name),
            root_page_id=SPACE_ROOT_PAGE_ID,
            force=force,
        )
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise ArcaError(f"Space 初始化被拒绝（{root}）：{exc.message}{suffix}") from exc
    except OSError as exc:
        raise ArcaError(f"Space 初始化失败（{root}）：{exc}") from exc
    return SpaceRef(root=root, space_id=meta.space_id, short_name=short_name)


def _usable_model(space: SpaceRef) -> Any:
    result = wiki_backend.load_space(str(space.root))
    if result.model is None or result.errors:
        detail = "; ".join(f"{item.code}: {item.message}" for item in result.errors[:5])
        raise ArcaError(f"Space 物理树不可用（{space.root}）：{detail}")
    return result


# ---------------------------------------------------------------------------
# arca init
# ---------------------------------------------------------------------------


def init_arca(
    directory: str | Path,
    *,
    name: str | None = None,
    force: bool = False,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """显式创建 arca（§2.2 arca 规则 1）：目录 + `arca.json` + 默认 `home` Space。

    - 纯容器：`home` Space 承载根级文档/跨项目笔记，arca 本身不放内容页；
    - 显式成员制：members 只登记短名 + 相对路径；
    - 身份固定：已是 arca 时拒绝改写 `arca_id`（`--force` 也只补齐缺失件）。
    """

    root = Path(directory)
    if root.exists() and not root.is_dir():
        raise ArcaError(f"目标不是目录：{root}")

    meta_path = root / ARCA_META_NAME
    existing: ArcaRef | None = None
    if meta_path.is_file():
        try:
            existing = refs.read_arca_meta(root)
        except RefError as exc:
            raise ArcaError(f"既有 {ARCA_META_NAME} 不可读，拒绝覆盖：{exc}") from exc
        # --force 语义 = 「补齐既有 arca」：不传 --name 时沿用既有身份，不按目录名重算
        arca_id = refs.parse_arca_id(name) if name else existing.arca_id
        display_name = (name or existing.name).strip()
        if existing.arca_id != arca_id:
            raise ArcaError(
                f"目录已是 arca（{existing.arca_id}），拒绝改写身份为 {arca_id}"
                "（--force 也不改写 arca_id）"
            )
        if not force:
            raise ArcaError(f"目录已是 arca（{existing.arca_id}）；重建/补齐请显式 --force")
    else:
        arca_id = refs.parse_arca_id(name or root.name)
        display_name = (name or root.name).strip()
    if not display_name:
        raise ArcaError("arca 需要一个非空名字（--name 或目录名）")

    conflicts = [entry for entry in _visible_entries(root) if entry != ARCA_META_NAME]
    if conflicts and not force and existing is None:
        preview = ", ".join(conflicts[:5]) + ("…" if len(conflicts) > 5 else "")
        raise ArcaError(
            f"目标目录已有 {len(conflicts)} 个既有条目（{preview}）；"
            "确认要把该目录当 arca 根请显式 --force"
        )

    root.mkdir(parents=True, exist_ok=True)
    members = list(existing.members) if existing is not None else []
    home_member = next((member for member in members if member.name == HOME_SPACE_NAME), None)
    home_root = root / (home_member.path if home_member is not None else HOME_SPACE_NAME)
    if home_member is None:
        _init_space_dir(home_root, HOME_SPACE_NAME)
        members.append(SpaceMember(name=HOME_SPACE_NAME, path=HOME_SPACE_NAME))
    elif not (home_root / refs.SPACE_META_REL).is_file():
        # P2-2：home 已在 members 登记但目录/.wiki 缺失（被手工删掉）→ --force 补齐。
        # 不可补齐时 _init_space_dir 会抛 ArcaError，绝不返回「静默成功」。
        _init_space_dir(home_root, HOME_SPACE_NAME)
    arca = ArcaRef(
        root=root,
        arca_id=arca_id,
        name=existing.name if existing is not None else display_name,
        members=tuple(members),
        created_at=existing.created_at if existing is not None else None,
    )
    written = _write_arca_meta(arca)
    refs.register_space_in_cache(
        HOME_SPACE_NAME, arca.member_path(HOME_SPACE_NAME), path=cache_path
    )
    home = arca.member_path(HOME_SPACE_NAME)
    home_space_id = refs.space_id_at(home)
    if home_space_id is None:  # pragma: no cover - 兜底：重建后仍读不出身份即报错
        raise ArcaError(f"home Space 缺少有效身份（{home}），重建失败")
    return {
        "status": "committed",
        "command": "arca init",
        "arca_id": arca.arca_id,
        "name": arca.name,
        "arca_ref": str(root.resolve()),
        "arca_meta": str(written.resolve()),
        "members": [member.to_dict() for member in arca.members],
        "home_space": {
            "short_name": HOME_SPACE_NAME,
            "space_ref": str(home.resolve()),
            "space_id": home_space_id,
        },
    }


# ---------------------------------------------------------------------------
# space create
# ---------------------------------------------------------------------------


def space_dir_for(arca: ArcaRef, short_name: str, path: str | Path | None = None) -> Path:
    """Space 落点：显式路径或 `<arca>/<short_name>`；必须在 arca 根内（成员要相对路径）。"""

    target = Path(path) if path is not None else arca.root / short_name
    resolved = target.resolve()
    arca_root = arca.root.resolve()
    if resolved != arca_root and arca_root not in resolved.parents:
        raise ArcaError(
            f"Space 目录必须位于 arca 根内（{arca_root}）：{resolved}"
            "；arca 成员只登记相对路径，散装 Space 由本机短名缓存收留（不在本批）"
        )
    return resolved


def create_space(
    arca_ref: str | Path | ArcaRef | None,
    *,
    name: str,
    path: str | Path | None = None,
    force: bool = False,
    cache_path: Path | None = None,
    start: Path | None = None,
) -> dict[str, Any]:
    """建 Space 目录（wiki `init_space`）+ 登记 arca.json members + 本机短名缓存。"""

    arca = arca_ref if isinstance(arca_ref, ArcaRef) else refs.resolve_arca(arca_ref, start=start)
    short_name = refs.normalize_short_name(name)
    if arca.member(short_name) is not None:
        raise ArcaError(
            f"arca（{arca.arca_id}）已登记同名 Space：{short_name}"
        )

    target = space_dir_for(arca, short_name, path)
    meta_path = target / refs.SPACE_META_REL
    if meta_path.is_file():
        existing_meta = refs.space_id_at(target) or "未知 space_id"
        intended_id = _space_id_for(short_name)
        if existing_meta != intended_id:
            # P3-5：wiki `init_space` 对「已是别的 Space」的目录必拒且不改写身份，
            # 文案不得再引导 --force（那会失败），如实说明可行路径。
            raise ArcaError(
                f"目标目录已是另一个 Space（{existing_meta}，而短名 {short_name} 对应 {intended_id}）；"
                "--force 不会改写既有 Space 的身份，请换 --name 或 --path"
            )
        if not force:
            raise ArcaError(
                f"目标目录已是该 Space（{existing_meta}），无需重建；"
                "确需重写 Space 必需文件请显式 --force"
            )
    space = _init_space_dir(target, short_name, force=force)
    member = SpaceMember(name=short_name, path=Path(target).relative_to(arca.root.resolve()).as_posix())
    arca = ArcaRef(
        root=arca.root,
        arca_id=arca.arca_id,
        name=arca.name,
        members=arca.members + (member,),
    )
    _write_arca_meta(arca)
    cache_file = refs.register_space_in_cache(short_name, target, path=cache_path)
    return {
        "status": "committed",
        "command": "space create",
        "short_name": short_name,
        "space_id": space.space_id,
        "space_ref": str(target),
        "arca_id": arca.arca_id,
        "arca_ref": str(arca.root.resolve()),
        "cache": str(cache_file),
        "member": member.to_dict(),
    }


# ---------------------------------------------------------------------------
# project new / list
# ---------------------------------------------------------------------------


def _project_id_for(title: str, slug: str | None, date: datetime) -> str:
    raw = (slug or wiki_fsops.slugify_title(title) or refs.slugify(title)).strip().lower()
    candidate = f"p-{date:%Y%m%d}-{raw}"
    if not refs.PROJECT_ID_RE.match(candidate):
        raise ArcaError(
            f"project_id 非法：{candidate!r}（应为 p-YYYYMMDD-<小写 slug>；用 --slug 指定 ASCII 短名）"
        )
    return candidate


def new_project(
    space_ref: str | Path | SpaceRef | None,
    *,
    title: str,
    slug: str | None = None,
    date: datetime | None = None,
    start: Path | None = None,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """建项目 = 最小根页（wiki Page）+ `record.json`（`sa.project/1`）。

    **不建 v0 逻辑子树模板**（01 §2.9 取代声明）；**不写 kind 字段**（A17 kind 退役）。
    """

    space = space_ref if isinstance(space_ref, SpaceRef) else refs.resolve_space(
        space_ref, start=start, cache_path=cache_path
    )
    if space.space_id is None:
        space = SpaceRef(root=space.root, space_id=refs.space_id_at(space.root), short_name=space.short_name)
    display_title = (title or "").strip()
    if not display_title:
        raise ArcaError("项目标题不能为空（--title）")

    stamp = date or datetime.now()
    project_id = _project_id_for(display_title, slug, stamp)
    project_root = space.root / project_id
    if project_root.exists():
        raise ArcaError(f"项目目录已存在：{project_root}")

    loaded = _usable_model(space)
    page_id = mint_id("page")
    try:
        model, receipt = wiki_commands.apply_command(
            loaded.model,
            wiki_commands.CreatePage(
                parent_id=loaded.model.root_page_id,
                title=display_title,
                page_id=page_id,
                content="",
            ),
        )
        page_paths = dict(loaded.page_paths)
        page_paths[page_id] = project_id
        wiki_backend.save_space(model, str(space.root), page_paths=page_paths)
    except AdapterRejected as exc:
        raise ArcaError(f"项目根页创建被拒绝：{exc.message}") from exc

    record = {
        "schema": PROJECT_SCHEMA,
        "project_id": project_id,
        "name": display_title,
        "space_id": space.space_id,
        "root_page_id": page_id,
        "created_at": _now_iso(),
        "legacy": False,
    }
    _write_json(project_root / PROJECT_RECORD_NAME, record)
    return {
        "status": "committed",
        "command": "project new",
        "project_id": project_id,
        "name": display_title,
        "space_id": space.space_id,
        "space_ref": str(space.root),
        "project_ref": str(project_root),
        "root_page_id": page_id,
        "record": str((project_root / PROJECT_RECORD_NAME).resolve()),
    }


def list_projects(
    space_ref: str | Path | SpaceRef | None,
    *,
    start: Path | None = None,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """列出 Space 内带 `record.json` 的项目（只读；按 project_id 排序）。"""

    space = space_ref if isinstance(space_ref, SpaceRef) else refs.resolve_space(
        space_ref, start=start, cache_path=cache_path
    )
    rows: list[dict[str, Any]] = []
    if space.root.is_dir():
        for entry in sorted(space.root.iterdir(), key=lambda item: item.name):
            record_path = entry / PROJECT_RECORD_NAME
            if not entry.is_dir() or not record_path.is_file():
                continue
            try:
                record = refs.read_project_record(entry)
            except RefError as exc:
                # P3-6：坏 record 不静默跳过——列表继续，但如实告警（不中断）
                print(
                    f"[WARN] 跳过无法读取的项目记录：{record_path}（{exc}）",
                    file=sys.stderr,
                )
                continue
            rows.append(
                {
                    "project_id": record.get("project_id"),
                    "name": record.get("name"),
                    "root_page_id": record.get("root_page_id"),
                    "created_at": record.get("created_at"),
                    "legacy": bool(record.get("legacy", False)),
                    "project_ref": str(entry),
                }
            )
    return {
        "status": "ok",
        "command": "project list",
        "space_ref": str(space.root),
        "space_id": space.space_id,
        "count": len(rows),
        "projects": rows,
    }
