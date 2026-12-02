"""执行迁移方案（apply）：按 ``sa.migration-plan/1`` 落盘并产出迁移报告。

执行原语全部复用既有实现（P4.2 任务书 ③）：

- :func:`study_arca.entity.instantiate.instantiate` —— 建 session/component；
- :func:`study_arca.entity.page.attach_file` —— 挂材料/工件字节；
- :func:`study_arca.entity.page.write_body` —— 追加定论/进展；
- :func:`study_arca.network.ops.add_node` —— 来源/材料/断言/gap 节点；
- :func:`study_arca.migrate.preserve.preserve_tree` —— 原字节子树打包。

幂等与断点续做
--------------

- **alias 查重**：每个 v0 记录建实体前先查项目 alias 表；已登记即跳过（不重建）。
- **确定性 id**：实体 id = ``前缀-记录日期-slug``（slug 含 category+legacy_id），
  即使崩溃发生在「instantiate 之后、alias 落盘之前」，续跑也能按 id 反查并补登记。
- **追加内容带 marker**：``<!-- legacy:<domain>:<id> -->``；重复执行不重复写。
- **material/preserved 复用同名 File**：``put_file``/``attach_file`` 同名更新同一
  FileId，字节相同则物理内容不变。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .. import arca as arca_ops
from .. import refs
from ..entity import _substrate
from ..entity import card as card_mod
from ..entity import instantiate as entity_instantiate
from ..entity import page as page_mod
from ..network import ops as network_ops
from ..templates import TemplateRegistry
from ..templates import template as template_mod
from .alias import AliasTable
from .plan import PLAN_SCHEMA
from .preserve import preserve_tree
from .report import REPORT_SCHEMA

REPORT_GENERATOR = "study_arca.migrate.apply"

#: 内置模板注册顺序（特征先于入口、组件最后）
BUILTIN_ORDER = (
    "ftl-interactive",
    "ftl-survey",
    "ftl-material",
    "tst-task",
    "stp-topic",
    "stp-topic-interactive",
    "stp-topic-survey",
    "stp-task-survey-material",
    "cmp-materials",
)

#: aggregate 共享 session 的标题/slug（稳定，可复现）
SHARED_SESSIONS = {
    "findings": ("v0 断言与事实（迁移台账）", "v0-findings"),
    "legacy-outputs": ("v0 输出登记（迁移台账）", "v0-outputs"),
    "work-model": ("v0 工作模型（迁移台账）", "v0-work-model"),
    "v0-snapshots": ("v0 快照索引（迁移台账）", "v0-snapshots"),
    "cycle-presentation": ("v0 呈现与复核（迁移台账）", "v0-presentations"),
    "source-audit": ("v0 检索审计（迁移台账）", "v0-search-audit"),
}

#: preserved 分组 category → preserve_tree label
PRESERVED_LABELS = {
    "outputs-legacy": "v0-outputs-legacy",
    "dialect": "v0-dialect",
}

_CREATED = 0


class ApplyError(RuntimeError):
    """apply 的输入/执行错误（中断即抛出，已落盘部分保留供续做）。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_plan(plan: Any) -> dict:
    from .plan import MigrationPlan, validate_plan

    if isinstance(plan, MigrationPlan):
        data = plan.to_dict()
    elif isinstance(plan, dict):
        data = plan
    else:
        path = Path(plan)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApplyError(f"方案不可读（{path}）：{exc}") from exc
    errors = validate_plan(data)
    if errors:
        raise ApplyError("方案结构非法：" + "；".join(errors[:8]))
    if data.get("schema") != PLAN_SCHEMA:
        raise ApplyError(f"方案 schema 不是 {PLAN_SCHEMA}")
    return data


def _space_ref(target: Any) -> refs.SpaceRef:
    if isinstance(target, refs.SpaceRef):
        return target
    root = Path(target)
    space_id = refs.space_id_at(root)
    if space_id is None:
        raise ApplyError(f"目标不是可用的 Space（缺 space.json）：{root}")
    return refs.SpaceRef(root=root.resolve(), space_id=space_id, short_name=root.name)


def _project_date_slug(v0_project_id: str, created_at: str | None) -> tuple[datetime, str]:
    m = __import__("re").match(r"^p-(\d{8})-(.+)$", v0_project_id)
    if m:
        try:
            stamp = datetime.strptime(m.group(1), "%Y%m%d")
        except ValueError:
            stamp = None
        if stamp is not None:
            slug = m.group(2).strip().lower()
            if __import__("re").match(r"^[a-z0-9][a-z0-9-]{0,63}$", slug):
                return stamp, slug
    if created_at:
        try:
            return datetime.fromisoformat(created_at[:10]), refs.slugify(v0_project_id)
        except ValueError:
            pass
    return datetime(2026, 12, 3), refs.slugify(v0_project_id)


def _ensure_project(space: refs.SpaceRef, project_plan: dict, plan_project: dict) -> tuple[refs.ProjectRef, bool, datetime]:
    v0_id = plan_project["project_id"]
    stamp, slug = _project_date_slug(v0_id, (plan_project.get("v0_git") or {}).get("created"))
    expected_id = f"p-{stamp:%Y%m%d}-{slug}"
    root = space.root / expected_id
    if (root / "record.json").is_file():
        return refs.resolve_project(root), False, stamp
    payload = arca_ops.new_project(
        space, title=plan_project.get("title") or v0_id, slug=slug, date=stamp
    )
    return refs.resolve_project(payload["project_ref"]), True, stamp


def _builtin_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parents[3] / "templates" / "builtin",
        Path(__file__).resolve().parents[2] / "resources" / "templates" / "builtin",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise ApplyError("找不到内置模板目录（templates/builtin）")


def _register_builtins(project: refs.ProjectRef) -> list[dict]:
    registry = TemplateRegistry(project=project)
    base = _builtin_dir()
    receipts: list[dict] = []
    for template_id in BUILTIN_ORDER:
        path = base / f"{template_id}.1.json"
        if not path.is_file():
            raise ApplyError(f"内置模板缺失：{path}")
        template = template_mod.parse_template(
            json.loads(path.read_text(encoding="utf-8"))
        )
        target = registry.dir_for("project") / template_mod.filename_for(template.template_id, template.version)
        if target.is_file():
            receipts.append({"template_id": template.template_id, "registered": False})
            continue
        receipts.append(
            {**registry.register(template, level="project"), "registered": True}
        )
    return receipts


def _entity_id(project: refs.ProjectRef, item: dict, template_id: str) -> str:
    registered = TemplateRegistry(project=project).load(template_id)
    from ..entity.features import lineage_prefix

    prefix = lineage_prefix(registered.template.tag)
    day = datetime.fromisoformat(item["date"]).strftime("%Y%m%d")
    return f"{prefix}-{day}-{item['slug']}"


def _resolve_entity(project: refs.ProjectRef, entity_id: str):
    try:
        return refs.resolve_entity(entity_id, project=project)
    except Exception:  # noqa: BLE001 - 不存在即返回 None
        return None


def _resolve_alias_ref(project: refs.ProjectRef, table: AliasTable, new_ref: str | None):
    if not new_ref:
        return None
    if new_ref.startswith(("ses-", "task-", "sec-", "ch-", "bk-")):
        return refs.resolve_entity(new_ref, project=project)
    return None


def _parent_ref(project: refs.ProjectRef, table: AliasTable, item: dict):
    parent = item.get("parent")
    if not parent:
        return None
    entry = table.get(parent["domain"], parent["legacy_id"])
    if entry is None:
        return None
    return _resolve_alias_ref(project, table, entry["new_ref"])


def _marker(domain: str, legacy_id: str) -> str:
    return f"<!-- legacy:{domain}:{legacy_id} -->"


def _part_body(text: str, part: str, title: str | None) -> str:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("## "):
            continue
        content = stripped[3:].strip()
        if f"{{#{part}}}" in content or (title and content.replace(f"{{#{part}}}", "").strip().startswith(title)):
            start = index
            break
    if start is None:
        return ""
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].strip().startswith(("# ", "## ")):
            end = index
            break
    return "\n".join(lines[start + 1 : end]).strip()


def _display_title(entity: Any, card: dict, part: str) -> str:
    template_id = card.get("template_id")
    if template_id:
        try:
            registered = TemplateRegistry(project=entity.project_ref).load(
                template_id, card.get("template_version")
            )
            section = registered.template.section(part)
            if section is not None:
                return section.display_title
        except Exception:  # noqa: BLE001
            pass
    return template_mod.DEFAULT_TITLES.get(part, part)


def _append_line(entity: Any, part: str, line: str) -> dict:
    card = card_mod.load_card(entity)
    descriptor = card["parts"].get(part)
    if descriptor is None:
        raise ApplyError(
            f"{entity.entity_id} 没有 part {part!r}（可用：{sorted(card['parts'])}）"
        )
    space = entity.project_ref.space_ref
    current = page_mod.read_page_text(space, descriptor["page_id"])
    title = _display_title(entity, card, part)
    body = _part_body(current, part, title)
    updated = (body.rstrip() + "\n" + line).strip() if body.strip() else line
    receipt = page_mod.write_body(entity, updated + "\n", part=part)
    return receipt


def _material_name(path: str) -> str:
    name = path.replace("/", "__").replace("\\", "__")
    if len(name) <= 110:
        return name
    import hashlib

    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()[:10]
    return f"{digest}__{Path(path).name}"[:110]


def _existing_node(component: Any, domain: str, legacy_id: str) -> bool:
    try:
        network = network_ops.model.load_network(component)
    except Exception:  # noqa: BLE001 - 网络不存在
        return False
    for node in network.get("nodes") or []:
        props = node.get("props") or {}
        if props.get("legacy_domain") == domain and props.get("legacy_id") == legacy_id:
            return True
    return False


def _ensure_network(entity: Any) -> None:
    if not entity.network_path.exists():
        network_ops.init_network(entity)


def _get_or_create_session(
    project: refs.ProjectRef,
    table: AliasTable,
    *,
    item: dict,
    template_id: str,
    title: str,
    slug: str,
    parent: Any = None,
    anchor: tuple[str, str] | None = None,
) -> tuple[Any, bool]:
    """按 alias → 确定性 id → instantiate 的顺序拿一个 session（幂等）。"""

    if anchor is not None:
        entry = table.get(anchor[0], anchor[1])
        existing = _resolve_alias_ref(project, table, entry["new_ref"]) if entry else None
        if existing is not None:
            return existing, True
    expected = None
    try:
        expected = _entity_id(project, {**item, "slug": slug}, template_id)
    except Exception:  # noqa: BLE001 - 模板未注册等由 instantiate 报更清楚
        pass
    if expected:
        existing = _resolve_entity(project, expected)
        if existing is not None:
            if anchor is not None:
                table.add(anchor[0], anchor[1], expected, kind="aggregate-anchor")
            return existing, True
    payload = entity_instantiate.instantiate(
        project,
        template_id=template_id,
        title=title,
        slug=slug,
        parent=parent,
        date=datetime.fromisoformat(item["date"]),
    )
    ref = refs.SessionRef(
        payload["session_id"], project, Path(payload["session_ref"])
    )
    if anchor is not None:
        table.add(anchor[0], anchor[1], payload["session_id"], kind="aggregate-anchor")
    return ref, False


def _ensure_materials(
    project: refs.ProjectRef, table: AliasTable, item: dict
) -> Any:
    """材料库容器（宿主任务 session + cmp-materials 组件），幂等。"""

    host, _ = _get_or_create_session(
        project,
        table,
        item=item,
        template_id="stp-task-survey-material",
        title="v0 迁移材料与工件",
        slug="v0-materials-host",
        anchor=("group", "materials-host"),
    )
    entry = table.get("group", "materials")
    if entry is not None:
        existing = _resolve_alias_ref(project, table, entry["new_ref"])
        if existing is not None:
            return existing
    expected = None
    try:
        expected = _entity_id(
            project, {**item, "slug": "v0-materials"}, "cmp-materials"
        )
    except Exception:  # noqa: BLE001
        pass
    if expected:
        existing = _resolve_entity(project, expected)
        if existing is not None:
            table.add("group", "materials", expected, kind="materials-component")
            return existing
    payload = entity_instantiate.add_component(
        host,
        template_id="cmp-materials",
        title="材料库（v0 迁移）",
        slug="v0-materials",
        date=datetime.fromisoformat(item["date"]),
    )
    component = refs.SessionRef(
        payload["session_id"], project, Path(payload["session_ref"])
    )
    table.add("group", "materials", payload["session_id"], kind="materials-component")
    return component


def _record_line(item: dict) -> str:
    return f"- `{item['legacy_id']}` {item['title']} {_marker(item['domain'], item['legacy_id'])}"


def apply(
    plan: Any,
    fixture_root: str | Path,
    target_space: Any,
    *,
    include_preserved: bool = True,
    fail_after: int | None = None,
    progress: Callable[[dict], None] | None = None,
) -> "ApplyResult":
    """按方案落盘到 ``target_space``，返回 ``sa.migration-report/1``。

    ``fail_after`` 仅测试用：成功创建 N 个实体后抛出 :class:`ApplyError`，
    验证「中断 → 续做」不会重复建实体。``include_preserved=False`` 可跳过
    大目录树打包（局部迁移测试用）。
    """

    data = _load_plan(plan)
    space = _space_ref(target_space)
    fixture = Path(fixture_root)
    if not fixture.is_dir():
        raise ApplyError(f"fixture_root 不存在：{fixture}")

    groups_by_project: dict[str, list[dict]] = {}
    for group in data.get("groups", []):
        groups_by_project.setdefault(group["project_id"], []).append(group)
    preserved_by_project: dict[str, list[dict]] = {}
    for entry in data.get("preserved", []):
        preserved_by_project.setdefault(entry["project_id"], []).append(entry)
    low_by_project: dict[str, list[dict]] = {}
    for entry in data.get("low_confidence", []):
        low_by_project.setdefault(entry["project_id"], []).append(entry)
    degradation_by_project: dict[str, list[dict]] = {}
    for entry in data.get("degradations", []):
        for project_id in entry.get("projects", []):
            degradation_by_project.setdefault(project_id, []).append(entry)

    project_reports: list[dict] = []
    created_counter = {"value": 0}

    for plan_project in data.get("projects", []):
        v0_project_id = plan_project["project_id"]
        fixture_project = fixture / v0_project_id
        if not fixture_project.is_dir():
            raise ApplyError(f"fixture 中找不到项目：{fixture_project}")
        project, project_created, stamp = _ensure_project(space, plan_project, plan_project)
        templates = _register_builtins(project)
        table = AliasTable.load(project)
        table.add("project", v0_project_id, project.project_id, kind="project")
        table.save()

        project_report: dict[str, Any] = {
            "v0_project_id": v0_project_id,
            "project_id": project.project_id,
            "project_ref": str(project.root),
            "project_created": project_created,
            "created_at": stamp.date().isoformat(),
            "templates": templates,
            "entities": [],
            "appends": [],
            "materials": [],
            "preserved": [],
        }
        group_sessions: dict[str, Any] = {}

        for group in groups_by_project.get(v0_project_id, []):
            target = group["target"]
            mode = target["mode"]
            if mode == "project":
                continue
            if progress:
                progress(
                    {
                        "phase": "group",
                        "project_id": v0_project_id,
                        "group_id": group["group_id"],
                        "mode": mode,
                        "records": group["source"]["record_count"],
                    }
                )
            if mode == "session":
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"])
                    if entry is not None:
                        existing = _resolve_alias_ref(project, table, entry["new_ref"])
                        if existing is not None:
                            project_report["entities"].append(
                                {
                                    "group_id": group["group_id"],
                                    "legacy_id": item["legacy_id"],
                                    "entity_kind": getattr(existing, "kind", "session"),
                                    "entity_id": existing.entity_id,
                                    "entity_ref": str(existing.root),
                                    "template_id": target["template_id"],
                                    "created": False,
                                    "skipped": True,
                                }
                            )
                            continue
                    parent = _parent_ref(project, table, item)
                    entity, reused = _get_or_create_session(
                        project,
                        table,
                        item=item,
                        template_id=target["template_id"],
                        title=item["title"],
                        slug=item["slug"],
                        parent=parent,
                    )
                    table.add(item["domain"], item["legacy_id"], entity.entity_id, kind="session")
                    _tick(created_counter, fail_after, item)
                    project_report["entities"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": item["legacy_id"],
                            "entity_kind": "session",
                            "entity_id": entity.entity_id,
                            "entity_ref": str(entity.root),
                            "template_id": target["template_id"],
                            "created": not reused,
                            "skipped": reused,
                        }
                    )
            elif mode == "append":
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"])
                    if entry is not None:
                        project_report["appends"].append(
                            {
                                "group_id": group["group_id"],
                                "legacy_id": item["legacy_id"],
                                "target": entry["new_ref"],
                                "part": item.get("append_part"),
                                "created": False,
                                "skipped": True,
                            }
                        )
                        continue
                    ref_info = item.get("ref") or {}
                    target_entry = table.get(ref_info.get("domain"), ref_info.get("legacy_id"))
                    entity = _resolve_alias_ref(project, table, target_entry["new_ref"]) if target_entry else None
                    if entity is None:
                        raise ApplyError(
                            f"追加目标未落盘：{item['domain']}:{item['legacy_id']} → "
                            f"{ref_info.get('domain')}:{ref_info.get('legacy_id')}"
                        )
                    part = item.get("append_part") or "body"
                    marker = _marker(item["domain"], item["legacy_id"])
                    space_obj = project.space_ref
                    card = card_mod.load_card(entity)
                    descriptor = card["parts"].get(part)
                    current = (
                        page_mod.read_page_text(space_obj, descriptor["page_id"])
                        if descriptor is not None
                        else ""
                    )
                    already = marker in current
                    if not already:
                        _append_line(entity, part, _record_line(item))
                    table.add(item["domain"], item["legacy_id"], entity.entity_id, kind="appended")
                    project_report["appends"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": item["legacy_id"],
                            "target": entity.entity_id,
                            "part": part,
                            "created": not already,
                            "skipped": already,
                        }
                    )
            elif mode == "aggregate":
                shared = target.get("shared") or target.get("label") or group["category"]
                first = group["per_record"][0]
                title, slug = SHARED_SESSIONS.get(shared, (f"v0 {shared}（迁移台账）", f"v0-{shared}"))
                entity, reused = _get_or_create_session(
                    project,
                    table,
                    item=first,
                    template_id=target["template_id"],
                    title=title,
                    slug=slug,
                    anchor=("group", shared),
                )
                group_sessions[shared] = entity
                if not reused:
                    _tick(created_counter, fail_after, first)
                    project_report["entities"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": None,
                            "entity_kind": "session",
                            "entity_id": entity.entity_id,
                            "entity_ref": str(entity.root),
                            "template_id": target["template_id"],
                            "created": True,
                            "skipped": False,
                        }
                    )
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"])
                    if entry is not None:
                        project_report["appends"].append(
                            {
                                "group_id": group["group_id"],
                                "legacy_id": item["legacy_id"],
                                "target": entity.entity_id,
                                "part": "progress",
                                "created": False,
                                "skipped": True,
                            }
                        )
                        continue
                    _append_if_missing(entity, item, "progress")
                    if item.get("node_type"):
                        _ensure_network(entity)
                        if not _existing_node(entity, item["domain"], item["legacy_id"]):
                            network_ops.add_node(
                                entity,
                                type=item["node_type"],
                                label=item["title"],
                                props={
                                    "legacy_domain": item["domain"],
                                    "legacy_id": item["legacy_id"],
                                    "kind": item.get("kind"),
                                    "source": item.get("source"),
                                },
                            )
                    table.add(item["domain"], item["legacy_id"], entity.entity_id, kind="aggregate")
                    project_report["appends"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": item["legacy_id"],
                            "target": entity.entity_id,
                            "part": "progress",
                            "created": True,
                            "skipped": False,
                        }
                    )
            elif mode == "material":
                component = _ensure_materials(project, table, group["per_record"][0])
                for item in group["per_record"]:
                    if table.get(item["domain"], item["legacy_id"]) is not None:
                        project_report["materials"].append(
                            {
                                "group_id": group["group_id"],
                                "legacy_id": item["legacy_id"],
                                "skipped": True,
                                "updated": False,
                            }
                        )
                        continue
                    attached: list[dict] = []
                    for file_entry in item.get("files") or []:
                        source = fixture_project / file_entry["path"]
                        if not source.is_file():
                            continue
                        result = page_mod.attach_file(
                            component,
                            source,
                            name=_material_name(file_entry["path"]),
                        )
                        attached.append(
                            {
                                "path": file_entry["path"],
                                "file_id": result["file_id"],
                                "sha256": result["sha256"],
                                "filename": result["filename"],
                                "path_on_disk": result["path"],
                                "updated": result["updated"],
                            }
                        )
                    _ensure_network(component)
                    if not _existing_node(component, item["domain"], item["legacy_id"]):
                        refs_payload = [
                            {"kind": "file", "value": entry["sha256"], "note": entry["path"]}
                            for entry in attached
                        ]
                        network_ops.add_node(
                            component,
                            type="source" if item.get("kind") == "source" else "material",
                            label=item["title"],
                            props={
                                "legacy_domain": item["domain"],
                                "legacy_id": item["legacy_id"],
                                "kind": item.get("kind"),
                                "source_path": item.get("source"),
                            },
                            refs=refs_payload,
                        )
                    new_ref = attached[0]["file_id"] if attached else component.entity_id
                    table.add(item["domain"], item["legacy_id"], new_ref, kind="file")
                    project_report["materials"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": item["legacy_id"],
                            "file_id": attached[0]["file_id"] if attached else None,
                            "sha256": attached[0]["sha256"] if attached else None,
                            "files": attached,
                            "skipped": False,
                        }
                    )
            elif mode == "preserved":
                continue
            else:
                raise ApplyError(f"未知 target.mode：{mode!r}（{group['group_id']}）")
            table.save()

        if include_preserved:
            for entry in preserved_by_project.get(v0_project_id, []):
                result = preserve_tree(
                    project,
                    entry["source_dir"],
                    label=entry["label"],
                    include=entry.get("include"),
                    source_root=fixture_project,
                )
                project_report["preserved"].append(
                    {
                        "group_id": entry.get("group_id"),
                        "label": entry["label"],
                        "source_dir": entry["source_dir"],
                        "file_id": result["file_id"],
                        "sha256": result["sha256"],
                        "file_count": result["file_count"],
                        "total_bytes": result["total_bytes"],
                        "archive": result["archive"],
                        "manifest_file_id": result["manifest_file_id"],
                        "updated": result["updated"],
                    }
                )
                if progress:
                    progress(
                        {
                            "phase": "preserved",
                            "project_id": v0_project_id,
                            "label": entry["label"],
                            "files": result["file_count"],
                        }
                    )

        # preserved 记录 → alias 指向 zip / 源文件包
        preserve_files = {entry["label"]: entry for entry in project_report["preserved"]}
        for group in groups_by_project.get(v0_project_id, []):
            if group["target"]["mode"] != "preserved":
                continue
            label = PRESERVED_LABELS.get(group["category"])
            packed = preserve_files.get(label)
            for item in group["per_record"]:
                if table.get(item["domain"], item["legacy_id"]) is not None:
                    continue
                new_ref = packed["file_id"] if packed else None
                if new_ref:
                    table.add(item["domain"], item["legacy_id"], new_ref, kind="preserved")
        table.save()

        aliases = table.entries
        by_domain: dict[str, int] = {}
        for entry in aliases:
            by_domain[entry["domain"]] = by_domain.get(entry["domain"], 0) + 1
        covered = sum(
            group["source"]["record_count"] for group in groups_by_project.get(v0_project_id, [])
        )
        low = low_by_project.get(v0_project_id, [])
        project_report["aliases"] = {
            "count": len(aliases),
            "by_domain": by_domain,
            "entries": aliases,
        }
        project_report["degradations"] = degradation_by_project.get(v0_project_id, [])
        project_report["low_confidence"] = low
        project_report["reconciliation"] = {
            "records_total": covered + len(low),
            "records_accounted": covered + len(low),
            "entities_created": sum(
                1 for item in project_report["entities"] if item["created"]
            ),
            "entities_reused": sum(
                1 for item in project_report["entities"] if item["skipped"]
            ),
            "appends": len(project_report["appends"]),
            "materials": len(project_report["materials"]),
            "preserved_trees": len(project_report["preserved"]),
            "aliases": len(aliases),
            "unmapped": [item["legacy_id"] for item in low],
        }
        project_reports.append(project_report)

    totals = {
        "projects": len(project_reports),
        "records_total": sum(
            item["reconciliation"]["records_total"] for item in project_reports
        ),
        "entities_created": sum(
            item["reconciliation"]["entities_created"] for item in project_reports
        ),
        "entities_reused": sum(
            item["reconciliation"]["entities_reused"] for item in project_reports
        ),
        "appends": sum(item["reconciliation"]["appends"] for item in project_reports),
        "materials": sum(item["reconciliation"]["materials"] for item in project_reports),
        "preserved_trees": sum(
            item["reconciliation"]["preserved_trees"] for item in project_reports
        ),
        "aliases": sum(item["reconciliation"]["aliases"] for item in project_reports),
    }
    arca_ref = refs.find_ancestor_arca(space.root)
    report = {
        "schema": REPORT_SCHEMA,
        "generated_at": _now(),
        "generator": REPORT_GENERATOR,
        "plan": {
            "schema": data.get("schema"),
            "generated_at": data.get("generated_at"),
            "coverage": data.get("coverage"),
        },
        "source": data.get("source"),
        "target": {
            "arca_id": getattr(arca_ref, "arca_id", None),
            "space_id": space.space_id,
            "space_ref": str(space.root),
            "short_name": space.short_name,
        },
        "projects": project_reports,
        "totals": totals,
        "degradations": data.get("degradations", []),
        "low_confidence": data.get("low_confidence", []),
    }
    return ApplyResult(report)


def _tick(counter: dict, fail_after: int | None, item: dict) -> None:
    counter["value"] += 1
    if fail_after is not None and counter["value"] >= fail_after:
        raise ApplyError(
            f"注入失败（fail_after={fail_after}，最后创建 {item.get('legacy_id')}）"
        )


def _append_if_missing(entity: Any, item: dict, part: str) -> None:
    marker = _marker(item["domain"], item["legacy_id"])
    card = card_mod.load_card(entity)
    descriptor = card["parts"].get(part)
    current = (
        page_mod.read_page_text(entity.project_ref.space_ref, descriptor["page_id"])
        if descriptor is not None
        else ""
    )
    if marker not in current:
        _append_line(entity, part, _record_line(item))


class ApplyResult:
    """``sa.migration-report/1`` 的轻量包装。"""

    def __init__(self, data: dict):
        self._data = data

    @property
    def schema(self) -> str:
        return self._data["schema"]

    def to_dict(self) -> dict:
        return self._data

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self._data, ensure_ascii=False, indent=indent)

    def write(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_json() + "\n", encoding="utf-8", newline="\n")
        return target

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<ApplyResult projects={len(self._data.get('projects', []))} "
            f"entities={self._data.get('totals', {}).get('entities_created')}>"
        )


__all__ = [
    "ApplyError",
    "ApplyResult",
    "BUILTIN_ORDER",
    "PRESERVED_LABELS",
    "SHARED_SESSIONS",
    "apply",
]
