"""执行迁移方案（apply）：按 ``sa.migration-plan/1`` 落盘并产出迁移报告。

执行原语全部复用既有实现：

- :func:`study_arca.entity.instantiate.instantiate` —— 建 session/component；
- :func:`study_arca.entity.page.attach_file` —— 挂材料/工件字节；
- :func:`study_arca.entity.page.write_body` —— 写记录载荷/追加定论；
- :func:`study_arca.network.ops.add_node` —— 来源/材料/断言/gap 节点；
- :func:`study_arca.migrate.preserve.preserve_tree` —— 原字节子树打包。

两阶段执行
---------------

1. **骨架阶段**：遍历方案全部组，只建 session/aggregate/material 容器，**不挂 parent、
   不写引用**——此时不依赖任何父实体是否已出现。
2. **关系与载荷阶段**：统一挂 parent（物理 MovePage + 卡 parent 字段）、写记录载荷、
   追加定论、加网络节点。此时全部实体已存在，父链解析必然成功。
   「两阶段后仍解析不到」→ 该条进报告 ``low_confidence``（``parent_unresolved``）
   并在实体上留 progress/body 注记，不静默丢失。

幂等与断点续做
--------------

- **alias 查重**：每个 v0 记录建实体前先查项目 alias 表；已登记即跳过（不重建）。
- **确定性 id**：实体 id = ``前缀-记录日期-slug``（slug 含 category+legacy_id），
  即使崩溃发生在「instantiate 之后、alias 落盘之前」，续跑也能按 id 反查并补登记。
- **记录载荷带 marker**：``<!-- legacy:<domain>:<id> -->``（按 part 分别检查），
  重复执行不重复写。
- **material/preserved 复用同名 File**：``put_file``/``attach_file`` 同名更新同一
  FileId，字节相同则物理内容不变。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.layout import FILES_DIR, PROJECT_RECORD_NAME
from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.identity.ids import mint_id
from arca_wiki.core.space import commands as wiki_commands

from .. import arca as arca_ops
from .. import refs
from .. import managed_write
from .. import large_text
from ..large_text import LargeTextError
from ..entity import _substrate
from ..entity import card as card_mod
from ..entity import instantiate as entity_instantiate
from ..entity import page as page_mod
from ..network import ops as network_ops
from ..resources_io import resource_path
from ..templates import TemplateRegistry
from ..templates import template as template_mod
from .alias import AliasTable
from .plan import PLAN_SCHEMA
from .preserve import preserve_tree
from .report import REPORT_SCHEMA
from .v0.rules import (
    BODY_FIELDS,
    FIELD_LABELS,
    NODE_PROPS_FIELDS,
    PRESERVED_GROUP_LABELS,
)

REPORT_GENERATOR = "study_arca.migrate.apply"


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


MIG_TASK_DATA = {
    "schema": "arca.session-template/1",
    "id": "stp-mig-task",
    "name": "迁移任务（仅 task 特征）",
    "description": "迁移专用任务入口：抽象/正文/归档骨架 + task 的 goal/progress/conclusions 三段；不预铺 survey/material。",
    "version": "1",
    "entity_kind": "session",
    "role": "entry",
    "tag": "task",
    "features": ["tst-task@1"],
    "sections": [
        {"part": "abstract", "required": True, "page_policy": "inline", "title": "摘要"},
        {"part": "body", "required": True, "page_policy": "inline", "title": "正文"},
        {"part": "archive", "required": False, "page_policy": "inline", "title": "归档"},
    ],
}


SHARED_SESSIONS = {
    "findings": ("v0 断言与事实（迁移台账）", "v0-findings"),
    "legacy-outputs": ("v0 输出登记（迁移台账）", "v0-outputs"),
    "work-model": ("v0 工作模型（迁移台账）", "v0-work-model"),
    "v0-snapshots": ("v0 快照索引（迁移台账）", "v0-snapshots"),
    "cycle-presentation": ("v0 呈现与复核（迁移台账）", "v0-presentations"),
    "source-audit": ("v0 检索审计（迁移台账）", "v0-search-audit"),
}


class ApplyError(RuntimeError):
    """apply 的输入/执行错误（中断即抛出，已落盘部分保留供续做）。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _version_chain_summary(project_root: Path, *, rejected: list[dict] | None = None) -> dict:
    """迁移后的版本链汇总：blob 数 / objects 字节数 / large-text 注册数 / 被拒数。

    - 直接扫项目内 `**/__files__/manifest.json`（含项目根页与嵌套 Page），统计
      `storage=objects` 条目与声明字节；
    - large-text 注册数读 `.arca/large-text.json`；
    - `rejected` 来自批量写器捕获的闸门拒绝。**0 = 本轮无闸门拒绝**；apply 为
      fail-stop，一旦拒绝即中止，不会出现在成功报表里（字段为将来「跳过被拒项」
      模式预留）。
    """

    blobs = 0
    objects_bytes = 0
    for manifest_path in sorted(project_root.rglob(f"{FILES_DIR}/manifest.json")):
        if ".git" in manifest_path.parts:
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        entries = data.get("files") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict) and entry.get("storage") == "objects":
                blobs += 1
                size = entry.get("size")
                if isinstance(size, int) and not isinstance(size, bool):
                    objects_bytes += size
    try:
        registered = len(large_text.read_registry(project_root))
        registry_error = None
    except LargeTextError as exc:
        registered = 0
        registry_error = str(exc)
    payload = {
        "blobs": blobs,
        "objects_bytes": objects_bytes,
        "large_text_registered": registered,
        "rejected": len(rejected or []),
        "rejected_items": list(rejected or []),
    }
    if registry_error:
        payload["registry_error"] = registry_error
    return payload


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


def _project_date_slug(plan_project: dict, created_at: str | None) -> tuple[datetime, str]:
    """项目日期/ slug：优先源项目 project.json 的 id。

        目录名与 project_json_id 可能不同（DemoEngine 的目录名带后缀）；真实 id 含正确
        日期，必须优先，否则会合成出「双日期」项目 id 且 alias 对不上。
    """

    candidates = [plan_project.get("project_json_id"), plan_project.get("project_id")]
    for v0_id in candidates:
        if not isinstance(v0_id, str):
            continue
        match = re.match(r"^p-(\d{8})-(.+)$", v0_id)
        if not match:
            continue
        try:
            stamp = datetime.strptime(match.group(1), "%Y%m%d")
        except ValueError:
            continue
        slug = match.group(2).strip().lower()
        if re.match(r"^[a-z0-9][a-z0-9-]{0,63}$", slug):
            return stamp, slug
    if created_at:
        try:
            return datetime.fromisoformat(created_at[:10]), refs.slugify(
                str(plan_project.get("project_id") or "project")
            )
        except ValueError:
            pass
    return datetime(2026, 12, 3), refs.slugify(
        str(plan_project.get("project_id") or "project")
    )


def _ensure_project(
    space: refs.SpaceRef, plan_project: dict
) -> tuple[refs.ProjectRef, bool, datetime]:
    v0_id = plan_project["project_id"]
    stamp, slug = _project_date_slug(plan_project, None)
    expected_id = f"p-{stamp:%Y%m%d}-{slug}"
    root = space.root / expected_id
    if (root / PROJECT_RECORD_NAME).is_file():
        return refs.resolve_project(root), False, stamp
    payload = arca_ops.new_project(
        space, title=plan_project.get("title") or v0_id, slug=slug, date=stamp
    )
    return refs.resolve_project(payload["project_ref"]), True, stamp


def _v0_project_lifecycle(status: str) -> str:
    """源项目状态 → v1 生命周期三态：delivered→archived。"""

    return {
        "active": "active",
        "suspended": "suspended",
        "paused": "suspended",
        "archived": "archived",
        "delivered": "archived",
    }.get(status, "active")


def _sync_project_legacy_status(
    project: refs.ProjectRef,
    v0_status: str | None,
    *,
    metadata: dict | None = None,
    cold_storage: list[dict] | None = None,
) -> dict | None:
    """把源项目状态写进 ``__record__.json`` 的 ``legacy_status`` + ``lifecycle``。

        v1 Project 还没有 lifecycle 字段，最小侵入落点是 record 扩展
        （``__record__.json`` 是项目 sidecar，不进 Space 语义投影，故不影响快照哈希）。
     A1/B：同一 sidecar 再承载 ``v0_metadata``（12 字段结构化 props）与
        ``v0_cold_storage``（archive 冷存储指针）。幂等：值相同不重写。
    """

    if not v0_status and not metadata and not cold_storage:
        return None
    lifecycle = _v0_project_lifecycle(v0_status) if v0_status else None
    record = refs.read_project_record(project.root)
    changed = False
    if v0_status:
        if record.get("legacy_status") != v0_status or record.get("lifecycle") != lifecycle:
            record["legacy_status"] = v0_status
            record["lifecycle"] = lifecycle
            changed = True
    if metadata:
        if record.get("v0_metadata") != metadata:
            record["v0_metadata"] = metadata
            changed = True
    if cold_storage:
        if record.get("v0_cold_storage") != cold_storage:
            record["v0_cold_storage"] = cold_storage
            changed = True
    elif cold_storage == [] and "v0_cold_storage" in record:
        record["v0_cold_storage"] = []
    if not changed:
        return {
            "v0_status": v0_status,
            "lifecycle": lifecycle,
            "updated": False,
        }
    path = project.root / refs.PROJECT_RECORD_NAME
    temp = path.parent / (path.name + ".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)
    return {"v0_status": v0_status, "lifecycle": lifecycle, "updated": True}


def _builtin_dir() -> Path:
    """定位随包内置模板目录。"""

    candidate = resource_path("templates", "builtin")
    if candidate.is_dir():
        return candidate
    raise ApplyError("找不到内置模板目录（package resources/templates/builtin）")


def _register_templates(project: refs.ProjectRef) -> list[dict]:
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
        target = registry.dir_for("project") / template_mod.filename_for(
            template.template_id, template.version
        )
        if target.is_file():
            receipts.append({"template_id": template.template_id, "registered": False})
            continue
        receipts.append(
            {**registry.register(template, level="project"), "registered": True}
        )

    mig_task = template_mod.parse_template(MIG_TASK_DATA)
    target = registry.dir_for("project") / template_mod.filename_for(
        mig_task.template_id, mig_task.version
    )
    if target.is_file():
        receipts.append({"template_id": mig_task.template_id, "registered": False})
    else:
        receipts.append(
            {**registry.register(mig_task, level="project"), "registered": True}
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
    except Exception:  # noqa: BLE001
        return None


def _resolve_alias_ref(project: refs.ProjectRef, new_ref: str | None, writer: Any = None):
    """alias 目标解析：本批新建的实体只在内存批写器里（磁盘上还没有），先问批写器。"""

    if not new_ref:
        return None
    if writer is not None and writer.has(new_ref):
        return writer.ref(new_ref)
    if new_ref.startswith(("ses-", "task-", "sec-", "ch-", "bk-")):
        return refs.resolve_entity(new_ref, project=project)
    return None


def _parent_ref(project: refs.ProjectRef, table: AliasTable, item: dict, writer: Any = None):
    parent = item.get("parent")
    if not parent:
        return None
    entry = table.get(parent["domain"], parent["legacy_id"], kind="session")
    if entry is None:
        return None
    return _resolve_alias_ref(project, entry["new_ref"], writer)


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
        if f"{{#{part}}}" in content or (
            title and content.replace(f"{{#{part}}}", "").strip().startswith(title)
        ):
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


def _heading_matches(line: str, part: str, title: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("## "):
        return False
    content = stripped[3:].strip()
    if f"{{#{part}}}" in content:
        return True
    plain = content.replace(f"{{#{part}}}", "").strip()
    return bool(title) and plain.startswith(title)


def _replace_section(text: str, part: str, title: str, body: str) -> str:
    """把 `text` 里 part 对应 `##` 段整段替换为 body（inline part 用）。"""

    from ..entity.page import ANCHOR_PARTS

    anchor = f" {{#{part}}}" if part in ANCHOR_PARTS else ""
    heading = f"## {title}{anchor}"
    block_lines = [heading, ""] + body.rstrip("\n").splitlines()
    lines = text.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if _heading_matches(line, part, title)),
        None,
    )
    if start is None:
        head = lines if text.strip() else []
        if head:
            return "\n".join(head).rstrip("\n") + "\n\n" + "\n".join(block_lines) + "\n"
        return "\n".join(block_lines) + "\n"
    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("# ") or stripped.startswith("## "):
            end = index
            break
    new_lines = lines[:start] + block_lines
    if end < len(lines):
        new_lines += [""] + lines[end:]
    return "\n".join(new_lines).rstrip("\n") + "\n"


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


def _format_value(field: str, value: Any) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if field == "approval" and isinstance(value, dict):
        actor = value.get("actor", "")
        statement = value.get("statement", "")
        return f"批准人：{actor}｜声明：{statement}"
    if field == "visual_review" and isinstance(value, dict):
        parts = [
            f"{label}={value.get(key)}"
            for key, label in (
                ("status", "状态"),
                ("viewed", "已查看"),
                ("reviewer", "复核人"),
                ("mode", "模式"),
                ("notes", "说明"),
            )
            if value.get(key) not in (None, "")
        ]
        return "；".join(parts)
    if isinstance(value, list):
        return "；".join(
            _format_value(field, item) if not isinstance(item, dict) else json.dumps(item, ensure_ascii=False)
            for item in value
        )
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value).replace("\n", " ").strip()


def _payload_block(item: dict, part: str, fields: tuple[str, ...]) -> str:
    data = item.get("payload")
    if not isinstance(data, dict):
        return ""
    lines = [
        _marker(item["domain"], item["legacy_id"]),
        f"### v0 {item['kind']} `{item['legacy_id']}`",
    ]
    for field in fields:
        value = data.get(field)
        if value in (None, "", [], {}):
            continue
        label = FIELD_LABELS.get(field, field)
        lines.append(f"- **{label}**：{_format_value(field, value)}")
    if len(lines) <= 2:
        return ""
    return "\n".join(lines)


def _node_props(item: dict) -> dict[str, Any]:
    data = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    props: dict[str, Any] = {
        "legacy_domain": item.get("domain"),
        "legacy_id": item.get("legacy_id"),
        "kind": item.get("kind"),
        "source": item.get("source"),
    }
    for field in NODE_PROPS_FIELDS.get(item.get("kind"), ()):
        value = data.get(field)
        if value not in (None, "", [], {}):
            props[field] = value
    return props


PROJECT_META_BEGIN = "###### sa:generated:v0-project-meta:begin"
PROJECT_META_END = "###### sa:generated:v0-project-meta:end"


def _render_project_page(metadata: dict | None, cold_storage: list[dict] | None) -> str:
    """ A1/B：项目页正文块（问题声明/范围外/验收标准/干系人 + 冷存储指针）。

        规范化 Markdown 段落；用起止标记包裹，重跑幂等替换。元数据缺失的段不写。
    """

    metadata = metadata or {}
    cold_storage = cold_storage or []
    lines: list[str] = [PROJECT_META_BEGIN, "## 项目元数据（v0 project.json）", ""]

    question = _format_value("question", metadata["question"]) if metadata.get("question") else ""
    if question:
        lines += ["### 问题声明", "", question, ""]

    def bullets(field: str) -> list[str]:
        value = metadata.get(field)
        if not value:
            return []
        if isinstance(value, list):
            return [f"- {_format_value(field, entry)}" for entry in value]
        return [f"- {_format_value(field, value)}"]

    out_of_scope = bullets("out_of_scope")
    if out_of_scope:
        lines += ["### 范围外", ""] + out_of_scope + [""]
    acceptance = bullets("acceptance")
    if acceptance:
        lines += ["### 验收标准", ""] + acceptance + [""]

    stakeholders: list[str] = []
    if metadata.get("owner"):
        stakeholders.append(f"- **所有者**：{_format_value('owner', metadata['owner'])}")
    if metadata.get("requester"):
        stakeholders.append(f"- **需求方**：{_format_value('requester', metadata['requester'])}")
    if metadata.get("deliverables"):
        stakeholders.append(
            f"- **交付物**：{_format_value('deliverables', metadata['deliverables'])}"
        )
    if metadata.get("review_level"):
        stakeholders.append(
            f"- **评审级别**：{_format_value('review_level', metadata['review_level'])}"
        )
    if stakeholders:
        lines += ["### 干系人", ""] + stakeholders + [""]

    others: list[str] = []
    for field in ("as_of", "stale_days", "schema", "workspace_type", "workflow"):
        if metadata.get(field) not in (None, "", [], {}):
            label = FIELD_LABELS.get(field, field)
            others.append(f"- **{label}**：{_format_value(field, metadata[field])}")
    if others:
        lines += ["### 其他元数据", ""] + others + [""]

    lines += ["### 冷存储指针", ""]
    if cold_storage:
        for entry in cold_storage:
            lines.append(
                f"- `{entry['path']}` · sha256 `{entry.get('sha256')}` · "
                f"{entry.get('bytes', 0)} B · 冷存储=原项目备份源"
            )
    else:
        lines.append("- 本项目无 archive 冷存储文件。")
    lines += ["", PROJECT_META_END]
    return "\n".join(lines).rstrip() + "\n"


class _BatchWriter:
    """阶段 A/B 的内存批量写：一次 load、多次命令、最后一次 save_space。

        为什么需要：逐实体 `PutFile + save_space` 在 21 session 规模就 20s+；批量把
        全部卡/正文/网络/材料变更累积到同一 SpaceModel，最后一次物化。

    （instantiate 批化）：阶段 A 的骨架创建也走本批写器（:mod:`entity.instantiate`
        的 `workspace` 端口）——每实体不再 load+save 全空间，骨架在内存累积到项目收尾
        统一物化。卡读取对「本批新建 / 已改写」的实体走内存字节（磁盘上还没有），其余读盘。
    """

    def __init__(self, project: refs.ProjectRef):
        self.project = project
        self.space = project.space_ref
        self.model, self.page_paths = _substrate.load_model(self.space)
        self.blobs: dict[str, bytes] = {}
        self.roots: dict[str, Path] = {}
        self.disk_roots: dict[str, Path] = {}
        self.old_roots: list[Path] = []
        self.networks: dict[str, tuple[dict, str]] = {}
        self.created: set[str] = set()
        self._disk_ids: dict[str, set[str]] = {}
        #: 闸门拒绝项（M2-B 汇总报表；当前 apply 为 fail-stop，成功路径通常为 0）
        self.rejected: list[dict] = []


    def load_model(self) -> tuple[Any, dict[str, str]]:
        return self.model, self.page_paths

    def commit(
        self, model: Any, page_paths: dict[str, str], blobs: dict[str, bytes]
    ) -> None:
        """接收 instantiate 的单实体结果（模型 + 落点映射 + 卡字节），只换内存不落盘。"""

        self.model = model
        self.page_paths = page_paths
        self.blobs.update(blobs)

    def entity_exists(self, entity_id: str, kind_name: str) -> bool:
        """id 冲突检查：本批已建 ∪ 磁盘既有（磁盘集按 kind 只 walk 一次并缓存）。"""

        if entity_id in self.created:
            return True
        known = self._disk_ids.get(kind_name)
        if known is None:
            known = {
                path.name for path in refs.iter_entity_dirs(self.project.root, kind_name)
            }
            self._disk_ids[kind_name] = known
        return entity_id in known

    def register_created(self, entity_id: str, root: Path) -> None:
        """登记本批新建的实体（阶段 B 的落点/卡读取都以这里为准）。"""

        self.created.add(entity_id)
        self.roots[entity_id] = Path(root)
        self.disk_roots[entity_id] = Path(root)

    def has(self, entity_id: str) -> bool:
        """该实体是否由本批新建（磁盘上还没有）。"""

        return entity_id in self.created

    def register(self, entity: Any) -> None:
        self.roots[entity.entity_id] = Path(entity.root)
        self.disk_roots[entity.entity_id] = Path(entity.root)

    def ref(self, entity_id: str) -> refs.SessionRef:
        root = self.roots.get(entity_id)
        if root is None:
            entity = refs.resolve_entity(entity_id, project=self.project)
            root = Path(entity.root)
            self.roots[entity_id] = root
            self.disk_roots[entity_id] = root
        return refs.SessionRef(entity_id, self.project, root)

    def card_ref(self, entity_id: str) -> refs.SessionRef:
        """卡仍在**未移动的旧根**上（flush 前不删），读卡必须走旧根。"""

        if entity_id not in self.roots:
            self.ref(entity_id)
        root = self.disk_roots.get(entity_id) or self.roots[entity_id]
        return refs.SessionRef(entity_id, self.project, root)

    def _page_id(self, root: Path) -> str:
        page_id = _substrate.owner_page_id(self.space, self.page_paths, root)
        if page_id is None:
            raise ApplyError(f"实体根页不在 Page 树：{root}")
        return page_id

    def _file_record(self, page_id: str, filename: str):
        return next(
            (
                record
                for record in self.model.files.values()
                if record.owner_page_id == page_id and record.filename == filename
            ),
            None,
        )

    def load_card(self, entity_id: str) -> dict:
        """读卡：本批新建/已改写的卡走内存字节（磁盘上还没有最新版），其余读盘。"""

        entity = self.ref(entity_id)
        kind = card_mod.kind_spec_for(entity)
        page_id = self._page_id(self.roots[entity_id])
        record = self._file_record(page_id, kind.card_filename)
        if record is not None:
            payload = self.blobs.get(record.file_id)
            if payload is not None:
                data = json.loads(payload.decode("utf-8"))
                card_mod.validate_card(data, kind)
                return dict(data)
        return card_mod.load_card(self.card_ref(entity_id))

    def _put_file(
        self,
        page_id: str,
        filename: str,
        payload: bytes,
        media_type: str,
        *,
        file_id: str | None = None,
    ) -> str:
        existing = self._file_record(page_id, filename)
        target = file_id or (existing.file_id if existing is not None else mint_id("file"))

        try:
            plan = managed_write.plan_write(
                self.space.root, self.page_paths.get(page_id, ""), filename, payload
            )
        except LargeTextError as exc:
            self.rejected.append(
                {"page_id": page_id, "filename": filename, "reason": str(exc)}
            )
            raise ApplyError(str(exc)) from exc
        try:
            self.model, _receipt = wiki_commands.apply_command(
                self.model,
                wiki_commands.PutFile(
                    owner_page_id=page_id,
                    filename=filename,
                    media_type=media_type,
                    size=len(payload),
                    sha256=hashlib.sha256(payload).hexdigest(),
                    file_id=target,
                    storage=plan.storage,
                ),
            )
        except CommandRejected as exc:
            raise ApplyError(f"批量 File 写入被拒绝（{filename}）：{exc}") from exc
        self.blobs[target] = payload
        return target

    def attach_parent(self, entity_id: str, parent_id: str) -> None:
        self.ref(entity_id)
        self.ref(parent_id)
        card = self.load_card(entity_id)
        current = card.get("parent") or {}
        if current.get("session_id") == parent_id:
            return
        child_page = self._page_id(self.roots[entity_id])
        parent_page = self._page_id(self.roots[parent_id])
        child_rel = self.page_paths[child_page]
        parent_rel = self.page_paths[parent_page]
        new_rel = f"{parent_rel}/{entity_id}" if parent_rel else entity_id
        if child_rel == new_rel:
            return
        card["parent"] = {"session_id": parent_id, "mode": "direct"}
        kind = card_mod.kind_spec_for(self.ref(entity_id))
        payload = card_mod.card_bytes(card, kind)
        self._put_file(child_page, kind.card_filename, payload, "application/json")
        try:
            self.model, _receipt = wiki_commands.apply_command(
                self.model,
                wiki_commands.MovePage(page_id=child_page, new_parent_id=parent_page),
            )
        except CommandRejected as exc:
            raise ApplyError(
                f"批量挂父被拒绝：{entity_id} → {parent_id}（{exc}）"
            ) from exc
        old_root = self.roots[entity_id]
        new_root = self.space.root / new_rel
        moved: dict[str, tuple[Path, Path]] = {}
        for known, root in list(self.roots.items()):
            rel = _substrate.rel_posix(self.space.root, root)
            if rel == child_rel or rel.startswith(child_rel + "/"):
                target_root = (
                    new_root
                    if rel == child_rel
                    else new_root / rel[len(child_rel) :].lstrip("/")
                )
                moved[known] = (root, target_root)
        for page_id, relative in list(self.page_paths.items()):
            if relative == child_rel or relative.startswith(child_rel + "/"):
                self.page_paths[page_id] = new_rel + relative[len(child_rel) :]
        for known, (old, new) in moved.items():
            self.disk_roots[known] = old
            self.roots[known] = new
        self.old_roots.append(old_root)

    def write_part(self, entity_id: str, part: str, block: str) -> bool:
        entity = self.card_ref(entity_id)
        card = self.load_card(entity_id)
        descriptor = card["parts"].get(part)
        if descriptor is None:
            return False
        page_id = descriptor["page_id"]
        record = self.model.pages.get(page_id)
        current = record.content if record is not None and isinstance(record.content, str) else ""
        title = _display_title(entity, card, part)
        body = _part_body(current, part, title)
        if body and block.splitlines()[0] in body:
            return False
        updated = (body.rstrip() + "\n" + block).strip() if body.strip() else block
        final = _replace_section(current, part, title, updated)
        try:
            self.model, _receipt = wiki_commands.apply_command(
                self.model,
                wiki_commands.WriteContent(
                    page_id=page_id,
                    content_profile=_substrate.PLAIN_PROFILE,
                    content=final,
                ),
            )
        except CommandRejected as exc:
            raise ApplyError(f"批量正文写入被拒绝（{entity_id}/{part}）：{exc}") from exc
        return True

    def write_payload(self, entity_id: str, item: dict, *, only_part: str | None = None) -> list[str]:
        written: list[str] = []
        for part, fields in BODY_FIELDS.get(item["kind"], {}).items():
            if only_part is not None and part != only_part:
                continue
            block = _payload_block(item, part, fields)
            if block and self.write_part(entity_id, part, block):
                written.append(part)
        return written

    def append_line(self, entity_id: str, part: str, line: str) -> None:
        self.write_part(entity_id, part, line)

    def clear_parent_note(self, entity_id: str, domain: str, legacy_id: str) -> None:
        marker = f"<!-- parent-unresolved:{domain}:{legacy_id} -->"
        entity = self.card_ref(entity_id)
        card = self.load_card(entity_id)
        for part, descriptor in card["parts"].items():
            page_id = descriptor["page_id"]
            record = self.model.pages.get(page_id)
            current = record.content if record is not None and isinstance(record.content, str) else ""
            title = _display_title(entity, card, part)
            body = _part_body(current, part, title)
            if marker not in body:
                continue
            lines = body.splitlines()
            cleaned: list[str] = []
            skip_next = False
            for line in lines:
                if skip_next:
                    skip_next = False
                    if line.strip().startswith("- ⚠ parent_unresolved"):
                        continue
                if line.strip() == marker:
                    skip_next = True
                    continue
                cleaned.append(line)
            final = _replace_section(current, part, title, "\n".join(cleaned).strip())
            self.model, _receipt = wiki_commands.apply_command(
                self.model,
                wiki_commands.WriteContent(
                    page_id=page_id,
                    content_profile=_substrate.PLAIN_PROFILE,
                    content=final,
                ),
            )

    def has_node(self, entity_id: str, domain: str, legacy_id: str) -> bool:
        if entity_id in self.networks:
            network = self.networks[entity_id][0]
        else:
            if entity_id not in self.roots:
                self.ref(entity_id)
            root = self.roots.get(entity_id)
            if root is None:
                return False
            path = self.disk_roots.get(entity_id, root) / FILES_DIR / network_ops.model.FILENAME
            if not path.is_file():
                return False
            network = json.loads(path.read_text(encoding="utf-8"))
        for node in network.get("nodes") or []:
            props = node.get("props") or {}
            if props.get("legacy_domain") == domain and props.get("legacy_id") == legacy_id:
                return True
        return False

    def add_node(
        self,
        entity_id: str,
        *,
        node_type: str,
        label: str,
        props: dict,
        refs_payload: list[dict] | None = None,
    ) -> None:
        self.ref(entity_id)
        if entity_id not in self.networks:
            root = self.roots[entity_id]
            disk_root = self.disk_roots.get(entity_id, root)
            page_id = self._page_id(root)
            file_path = disk_root / FILES_DIR / network_ops.model.FILENAME
            if file_path.is_file():
                network = json.loads(file_path.read_text(encoding="utf-8"))
                record = next(
                    (
                        item
                        for item in self.model.files.values()
                        if item.owner_page_id == page_id
                        and item.filename == network_ops.model.FILENAME
                    ),
                    None,
                )
                file_id = record.file_id if record is not None else mint_id("file")
            else:
                network = network_ops.model.new_network(entity_id)
                file_id = mint_id("file")
            self.networks[entity_id] = (network, file_id)
        network, file_id = self.networks[entity_id]
        existing = [node["node_id"] for node in network.get("nodes") or []]
        node = network_ops.model.new_node(
            type=node_type,
            label=label,
            props=props,
            refs=refs_payload or [],
            node_id=network_ops.model.new_node_id(existing),
        )
        network["nodes"].append(node)
        page_id = self._page_id(self.roots[entity_id])
        self._put_file(
            page_id,
            network_ops.model.FILENAME,
            network_ops.model.network_bytes(network),
            "application/json",
            file_id=file_id,
        )

    def attach_file(
        self,
        entity_id: str,
        source: Path,
        *,
        name: str,
        expected_sha256: str | None = None,
    ) -> dict:
        payload = Path(source).read_bytes()
        root = Path(self.ref(entity_id).root)
        page_id = self._page_id(root)
        media = page_mod.MEDIA_TYPES.get(Path(name).suffix.lower(), page_mod.DEFAULT_MEDIA_TYPE)
        existing = next(
            (
                record
                for record in self.model.files.values()
                if record.owner_page_id == page_id and record.filename == name
            ),
            None,
        )
        file_id = self._put_file(page_id, name, payload, media)
        digest = hashlib.sha256(payload).hexdigest()
        return {
            "file_id": file_id,
            "sha256": digest,
            "filename": name,
            "path": str(root / FILES_DIR / name),
            "updated": existing is not None,
            "sha_mismatch": bool(expected_sha256) and expected_sha256 != digest,
        }

    def write_project_page(self, project: refs.ProjectRef, block: str) -> bool:
        """ A1/B：把项目元数据/冷存储块写进项目根页正文（幂等）。"""

        record = refs.read_project_record(project.root)
        page_id = record.get("root_page_id")
        if not isinstance(page_id, str) or page_id not in self.model.pages:
            return False
        page = self.model.pages[page_id]
        current = page.content if isinstance(page.content, str) else ""
        if PROJECT_META_BEGIN in current and PROJECT_META_END in current:
            head = current.split(PROJECT_META_BEGIN, 1)[0]
            tail = current.split(PROJECT_META_END, 1)[1]
            tail = tail.lstrip("\n")
            final = head + block + ("\n" + tail if tail.strip() else "")
        elif current.strip():
            final = current.rstrip("\n") + "\n\n" + block
        else:
            final = block
        if final == current:
            return False
        try:
            self.model, _receipt = wiki_commands.apply_command(
                self.model,
                wiki_commands.WriteContent(
                    page_id=page_id,
                    content_profile=_substrate.PLAIN_PROFILE,
                    content=final,
                ),
            )
        except CommandRejected as exc:
            raise ApplyError(f"项目页正文写入被拒绝（{project.project_id}）：{exc}") from exc
        return True

    def write_round_props(self, entity_id: str, item: dict) -> bool:
        """ A2：round session 的网络节点 props 记 topic/topic_title。"""

        data = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        topic = data.get("topic")
        topic_title = data.get("topic_title")
        if topic in (None, "", [], {}) and topic_title in (None, "", [], {}):
            return False
        if self.has_node(entity_id, item["domain"], item["legacy_id"]):
            return False
        self.add_node(
            entity_id,
            node_type="structured",
            label=str(topic_title or topic),
            props={
                "legacy_domain": item["domain"],
                "legacy_id": item["legacy_id"],
                "kind": item["kind"],
                "source": item.get("source"),
                "topic": topic,
                "topic_title": topic_title,
            },
        )
        return True

    def write_alignment_ref(
        self,
        entity_id: str,
        item: dict,
        documents_by_path: dict[str, dict],
    ) -> str | None:
        """ A4：对齐 session 正文加「对齐文档」引用段 + props 记 model_sha256。"""

        data = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        round_id = data.get("round")
        if not isinstance(round_id, str) or not round_id:
            return None
        path = f"synthesis/alignments/{round_id}.md"
        doc = documents_by_path.get(path)
        model_sha256 = data.get("model_sha256")
        if doc is None and model_sha256 in (None, "", [], {}):
            return None
        lines = [
            "### 对齐文档",
            "",
            f"- 路径：`{path}`" + ("（材料库 documents，category=alignment）" if doc else "（仅登记）"),
        ]
        if model_sha256:
            lines.append(f"- 模型摘要：{_format_value('model_sha256', model_sha256)}")
        block = "\n".join(lines)
        self.write_part(entity_id, "body", block)
        if not self.has_node(entity_id, item["domain"], item["legacy_id"]):
            self.add_node(
                entity_id,
                node_type="structured",
                label=f"对齐文档 {round_id}",
                props={
                    "legacy_domain": item["domain"],
                    "legacy_id": item["legacy_id"],
                    "kind": item["kind"],
                    "source": item.get("source"),
                    "alignment_doc": path,
                    "round": round_id,
                    "model_sha256": model_sha256,
                },
            )
        return path

    def flush(self) -> None:
        for entity_id, (network, file_id) in self.networks.items():
            network_ops.model.validate_network(
                network,
                expected_session_id=entity_id,
                expected_network_id=refs.network_id_for_entity(entity_id),
            )
            page_id = self._page_id(self.roots[entity_id])
            self._put_file(
                page_id,
                network_ops.model.FILENAME,
                network_ops.model.network_bytes(network),
                "application/json",
                file_id=file_id,
            )
        try:
            wiki_backend.save_space(
                self.model,
                str(self.space.root),
                page_paths=dict(self.page_paths),
                blobs=dict(self.blobs),
                prune=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise ApplyError(f"批量落盘失败：{exc}") from exc
        for old_root in self.old_roots:
            if old_root.exists():
                shutil.rmtree(old_root, ignore_errors=True)


_SEGMENT_MAX_BYTES = 80


def _truncate_utf8(text: str, limit_bytes: int) -> str:
    """按 UTF-8 字节上限截断，末尾多字节字符不会截半。"""

    data = text.encode("utf-8")
    if len(data) <= limit_bytes:
        return text
    return data[:limit_bytes].decode("utf-8", "ignore")


def _material_name(path: str) -> str:
    """源相对路径 → 物理安全的材料文件名（ASCII、≤80 字节、保留扩展名）。

    旧实现只按 110 **字符**截断，超长/中文路径会被承载层
    ``safe_file_name`` 静默回退成 ``file``/``file-2``/破折号名，报告与物理盘不符。
    这里先做 ASCII 化（承载层逻辑名只允许 ASCII，非 ASCII 一律换成 ``-``），
    再按字节预算截断；一旦发生转换/截断就加内容哈希前缀，保证可追溯且不碰撞。
    """

    raw = path.replace("/", "__").replace("\\", "__")
    safe = "".join(
        char if (char.isascii() and (char.isalnum() or char in "-_.")) else "-"
        for char in raw
    ).strip("-. ")
    if not safe:
        safe = "file"
    if safe == raw and len(safe.encode("utf-8")) <= _SEGMENT_MAX_BYTES:
        return safe

    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()[:10]
    stem, dot, ext = safe.rpartition(".")
    if not dot or not ext:
        stem, ext = safe, ""
    ext_part = f".{ext}" if ext else ""
    budget = _SEGMENT_MAX_BYTES - len(digest) - 2 - len(ext_part.encode("utf-8"))
    if budget < 1:
        ext_part = ""
        budget = _SEGMENT_MAX_BYTES - len(digest) - 2
    stem = _truncate_utf8(stem, budget).strip("-_.")
    return f"{digest}__{stem or 'file'}{ext_part}"


def _document_name(path: str) -> str:
    """文档物理名：``doc__`` 前缀 + 路径展平，确保与材料文件不撞名。"""

    return _material_name(f"doc/{path}")


def _apply_documents(
    writer: "_BatchWriter",
    project: refs.ProjectRef,
    table: AliasTable,
    fixture_project: Path,
    v0_project_id: str,
    project_report: dict,
    documents: list[dict],
) -> None:
    """补迁：把有 v1 语义落点的文档挂进材料库。

        落点 = 材料库组件 File（按 sha 寻址）+ ``v0-doc`` material 节点（props 带
        类别/路径/sha）+ 报告 ``documents`` 行。幂等：节点已在即跳过（不重写字节）。
    """

    if not documents:
        return
    entry = table.get("group", "materials", kind="materials-component")
    component = _resolve_alias_ref(project, entry["new_ref"], writer) if entry else None
    if component is None:
        for doc in documents:
            project_report["documents"].append(
                {
                    "path": doc["path"],
                    "category": doc.get("category"),
                    "title": doc.get("title"),
                    "status": "missing_component",
                    "skipped": True,
                    "files": [],
                }
            )
            project_report["low_confidence"].append(
                {
                    "project_id": v0_project_id,
                    "domain": "documents",
                    "legacy_id": doc["path"],
                    "kind": "document",
                    "source": doc["path"],
                    "reason": "documents_component_missing",
                }
            )
        return
    component_id = component.entity_id
    for doc in documents:
        row: dict[str, Any] = {
            "path": doc["path"],
            "category": doc.get("category"),
            "title": doc.get("title"),
            "sha256": doc.get("sha256"),
            "bytes": doc.get("bytes"),
            "skipped": False,
            "files": [],
        }
        if doc.get("alignment_round"):
            row["alignment_round"] = doc["alignment_round"]
        if doc.get("model_sha256"):
            row["model_sha256"] = doc["model_sha256"]
        if writer.has_node(component_id, "v0-doc", doc["path"]):
            row.update(status="skipped", skipped=True)
            project_report["documents"].append(row)
            continue
        source = fixture_project / doc["path"]
        if not source.is_file():
            row.update(status="missing")
            project_report["documents"].append(row)
            project_report["low_confidence"].append(
                {
                    "project_id": v0_project_id,
                    "domain": "documents",
                    "legacy_id": doc["path"],
                    "kind": "document",
                    "source": doc["path"],
                    "reason": "document_missing",
                }
            )
            continue
        result = writer.attach_file(
            component_id,
            source,
            name=_document_name(doc["path"]),
            expected_sha256=doc.get("sha256"),
        )
        row.update(
            status="ok",
            file_id=result["file_id"],
            filename=result["filename"],
            path_on_disk=result["path"],
            updated=result["updated"],
        )
        row["files"] = [
            {
                "file_id": result["file_id"],
                "sha256": result["sha256"],
                "filename": result["filename"],
                "path_on_disk": result["path"],
                "updated": result["updated"],
            }
        ]
        if result.get("sha_mismatch"):
            row["status"] = "partial"
            project_report["low_confidence"].append(
                {
                    "project_id": v0_project_id,
                    "domain": "documents",
                    "legacy_id": doc["path"],
                    "kind": "document",
                    "source": doc["path"],
                    "reason": "sha_mismatch",
                }
            )
        writer.add_node(
            component_id,
            node_type="material",
            label=doc.get("title") or Path(doc["path"]).stem,
            props={
                "legacy_domain": "v0-doc",
                "legacy_id": doc["path"],
                "category": doc.get("category"),
                "path": doc["path"],
                "sha256": result["sha256"],
                "bytes": doc.get("bytes"),
                **(
                    {"alignment_round": doc["alignment_round"]}
                    if doc.get("alignment_round")
                    else {}
                ),
                **(
                    {"model_sha256": doc["model_sha256"]}
                    if doc.get("model_sha256")
                    else {}
                ),
            },
            refs_payload=[
                {"kind": "file", "value": result["sha256"], "note": doc["path"]}
            ],
        )
        project_report["documents"].append(row)


def _reconcile_entity_refs(project: refs.ProjectRef, project_report: dict) -> None:
    """flush 后按物理树回填实体真实路径。

    报告里的 ``entity_ref`` 是创建时位置；嵌套 session 在 phase B 被 MovePage 搬入
    父 session，旧路径已不存在。报告必须写**当前物理路径**（验证命令按 id 判存在，
    但报告自身不应指向空路径）。
    """

    paths: dict[str, Path] = {}
    for kind in ("session", "section", "chapter", "book"):
        for root in refs.iter_entity_dirs(project.root, kind):
            paths[root.name] = root
    for row in project_report.get("entities") or []:
        root = paths.get(row.get("entity_id"))
        if root is not None:
            row["entity_ref"] = str(root)


def _reconcile_material_paths(
    project: refs.ProjectRef, project_report: dict, component: Any
) -> None:
    """flush 后按页面 manifest 回填材料**真实物理路径**。

    承载层 ``safe_file_name`` 可能在渲染时改名（长度/非法字符/同名冲突）；
    报告必须写盘上真相，不能写 attach 时的逻辑名。
    """

    if component is None:
        return
    candidates = [Path(component.root) / FILES_DIR / "manifest.json"]
    candidates.extend(project.root.rglob(f"{component.entity_id}/{FILES_DIR}/manifest.json"))
    manifest_path = next((path for path in candidates if path.is_file()), None)
    if manifest_path is None:
        return
    page_dir = manifest_path.parent.parent
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return
    by_id = {
        entry.get("file_id"): entry.get("path")
        for entry in manifest.get("files") or []
        if isinstance(entry, dict)
    }
    for rows in (
        project_report.get("materials") or [],
        project_report.get("documents") or [],
    ):
        for row in rows:
            for item in row.get("files") or []:
                relative = by_id.get(item.get("file_id"))
                if not relative:
                    continue
                item["path_on_disk"] = str(page_dir / FILES_DIR / relative)
                item["filename"] = str(relative).split("/")[-1]


def _get_or_create_session(
    project: refs.ProjectRef,
    table: AliasTable,
    *,
    item: dict,
    template_id: str,
    title: str,
    slug: str,
    parent: Any = None,
    anchor: tuple[str, str, str] | None = None,
    writer: Any = None,
) -> tuple[Any, bool]:
    """按 alias → 确定性 id → instantiate 的顺序拿一个 session（幂等）。"""

    if anchor is not None:
        entry = table.get(anchor[0], anchor[1], kind=anchor[2])
        existing = _resolve_alias_ref(project, entry["new_ref"], writer) if entry else None
        if existing is not None:
            return existing, True
    expected = None
    try:
        expected = _entity_id(project, {**item, "slug": slug}, template_id)
    except Exception:  # noqa: BLE001
        pass
    if expected:
        existing = (
            writer.ref(expected)
            if writer is not None and writer.has(expected)
            else _resolve_entity(project, expected)
        )
        if existing is not None:
            if anchor is not None:
                table.add(anchor[0], anchor[1], expected, kind=anchor[2])
            return existing, True
    payload = entity_instantiate.instantiate(
        project,
        template_id=template_id,
        title=title,
        slug=slug,
        parent=parent,
        date=datetime.fromisoformat(item["date"]),
        workspace=writer,
    )
    ref = refs.SessionRef(payload["session_id"], project, Path(payload["session_ref"]))
    if writer is not None:
        writer.register_created(payload["session_id"], ref.root)
    if anchor is not None:
        table.add(anchor[0], anchor[1], payload["session_id"], kind=anchor[2])
    return ref, False


def _ensure_materials(
    project: refs.ProjectRef, table: AliasTable, item: dict, writer: Any = None
) -> tuple[Any, Any, bool, bool]:
    """材料库容器（宿主任务 session + cmp-materials 组件），幂等。"""

    host, host_reused = _get_or_create_session(
        project,
        table,
        item=item,
        template_id="stp-task-survey-material",
        title="v0 迁移材料与工件",
        slug="v0-materials-host",
        anchor=("group", "materials-host", "aggregate-anchor"),
        writer=writer,
    )
    entry = table.get("group", "materials", kind="materials-component")
    if entry is not None:
        existing = _resolve_alias_ref(project, entry["new_ref"], writer)
        if existing is not None:
            return existing, host, False, False
    expected = None
    try:
        expected = _entity_id(project, {**item, "slug": "v0-materials"}, "cmp-materials")
    except Exception:  # noqa: BLE001
        pass
    if expected:
        existing = (
            writer.ref(expected)
            if writer is not None and writer.has(expected)
            else _resolve_entity(project, expected)
        )
        if existing is not None:
            table.add("group", "materials", expected, kind="materials-component")
            return existing, host, False, False
    payload = entity_instantiate.add_component(
        host,
        template_id="cmp-materials",
        title="材料库（v0 迁移）",
        slug="v0-materials",
        date=datetime.fromisoformat(item["date"]),
        workspace=writer,
    )
    component = refs.SessionRef(
        payload["session_id"], project, Path(payload["session_ref"])
    )
    if writer is not None:
        writer.register_created(payload["session_id"], component.root)
    table.add("group", "materials", payload["session_id"], kind="materials-component")
    return component, host, not host_reused, True


def _record_line(item: dict) -> str:
    return f"- `{item['legacy_id']}` {item['title']} {_marker(item['domain'], item['legacy_id'])}"


def _low_entry(
    project_id: str, item: dict, reason: str, *, detail: str | None = None
) -> dict:
    payload = {
        "project_id": project_id,
        "domain": item.get("domain"),
        "legacy_id": item.get("legacy_id"),
        "kind": item.get("kind"),
        "source": item.get("source"),
        "reason": reason,
    }
    if detail is not None:
        payload["detail"] = detail
    return payload


def _tick(counter: dict, fail_after: int | None, item: dict) -> None:
    counter["value"] += 1
    if fail_after is not None and counter["value"] >= fail_after:
        raise ApplyError(
            f"注入失败（fail_after={fail_after}，最后创建 {item.get('legacy_id')}）"
        )


def _entity_row(group: dict, item: dict, entity: Any, *, created: bool, lineage: str) -> dict:
    return {
        "group_id": group["group_id"],
        "legacy_id": item.get("legacy_id") if item else None,
        "entity_kind": getattr(entity, "kind", "session"),
        "entity_id": entity.entity_id,
        "entity_ref": str(entity.root),
        "template_id": group["target"].get("template_id"),
        "lineage": lineage,
        "created": created,
        "skipped": not created,
    }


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
        大目录树打包（局部迁移测试用）；被跳过的 preserved 记录**不计入**
        ``records_accounted``，单独进 ``records_excluded_preserved``。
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
    documents_by_project: dict[str, list[dict]] = {}
    for entry in data.get("documents", []) or []:
        documents_by_project.setdefault(entry["project_id"], []).append(entry)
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
        project, project_created, stamp = _ensure_project(space, plan_project)
        project_legacy = _sync_project_legacy_status(
            project,
            plan_project.get("v0_status"),
            metadata=plan_project.get("metadata") or {},
            cold_storage=plan_project.get("cold_storage") or [],
        )
        project_documents = documents_by_project.get(v0_project_id, [])
        templates = _register_templates(project)
        table = AliasTable.load(project)
        table.add("project", v0_project_id, project.project_id, kind="project")


        writer = _BatchWriter(project)

        groups = groups_by_project.get(v0_project_id, [])
        plan_low = list(low_by_project.get(v0_project_id, []))
        project_report: dict[str, Any] = {
            "v0_project_id": v0_project_id,
            "project_id": project.project_id,
            "project_ref": str(project.root),
            "project_created": project_created,
            "created_at": stamp.date().isoformat(),
            "project_legacy": project_legacy,
            "templates": templates,
            "groups": [
                {
                    "group_id": group["group_id"],
                    "category": group["category"],
                    "mode": group["target"]["mode"],
                    "confidence": group["confidence"],
                    "rationale": group["rationale"],
                    "record_count": group["source"]["record_count"],
                }
                for group in groups
            ],
            "entities": [],
            "appends": [],
            "materials": [],
            "documents": [],
            "preserved": [],
            "low_confidence": plan_low,
            "project_metadata": plan_project.get("metadata") or {},
            "cold_storage": plan_project.get("cold_storage") or [],
        }
        material_reported = False
        materials_component = None


        for group in groups:
            target = group["target"]
            mode = target["mode"]
            if mode not in ("session", "aggregate", "material"):
                continue
            if progress:
                progress(
                    {
                        "phase": f"skeleton:{mode}",
                        "project_id": v0_project_id,
                        "group_id": group["group_id"],
                        "records": group["source"]["record_count"],
                    }
                )
            if mode == "session":
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"], kind="session")
                    if entry is not None:
                        existing = _resolve_alias_ref(project, entry["new_ref"], writer)
                        if existing is not None:
                            project_report["entities"].append(
                                _entity_row(group, item, existing, created=False, lineage=target["lineage"])
                            )
                            continue
                    entity, reused = _get_or_create_session(
                        project,
                        table,
                        item=item,
                        template_id=target["template_id"],
                        title=item["title"],
                        slug=item["slug"],
                        parent=None,
                        writer=writer,
                    )
                    table.add(
                        item["domain"],
                        item["legacy_id"],
                        entity.entity_id,
                        kind="session",
                        original_id=item.get("original_id"),
                    )
                    if not reused:
                        _tick(created_counter, fail_after, item)
                    project_report["entities"].append(
                        _entity_row(group, item, entity, created=not reused, lineage=target["lineage"])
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
                    anchor=("group", shared, "aggregate-anchor"),
                    writer=writer,
                )
                if not reused:
                    _tick(created_counter, fail_after, first)
                    project_report["entities"].append(
                        _entity_row(group, None, entity, created=True, lineage=target["lineage"])
                    )
            elif mode == "material":
                component, host, host_created, component_created = _ensure_materials(
                    project, table, group["per_record"][0], writer
                )
                materials_component = component
                if not material_reported and (host_created or component_created):
                    project_report["entities"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": None,
                            "entity_kind": "session",
                            "entity_id": host.entity_id,
                            "entity_ref": str(host.root),
                            "template_id": "stp-task-survey-material",
                            "lineage": "material",
                            "created": host_created,
                            "skipped": not host_created,
                        }
                    )
                    project_report["entities"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": None,
                            "entity_kind": "session",
                            "entity_id": component.entity_id,
                            "entity_ref": str(component.root),
                            "template_id": "cmp-materials",
                            "lineage": "material",
                            "created": component_created,
                            "skipped": not component_created,
                        }
                    )
                    material_reported = True


        documents_by_path = {doc["path"]: doc for doc in project_documents}
        alignment_refs: list[dict] = []
        for group in groups:
            target = group["target"]
            mode = target["mode"]
            if mode == "project":
                continue
            if progress:
                progress(
                    {
                        "phase": f"relations:{mode}",
                        "project_id": v0_project_id,
                        "group_id": group["group_id"],
                        "records": group["source"]["record_count"],
                    }
                )
            if mode == "session":
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"], kind="session")
                    entity = (
                        _resolve_alias_ref(project, entry["new_ref"], writer) if entry else None
                    )
                    if entity is None:
                        raise ApplyError(
                            f"骨架缺失：{item['domain']}:{item['legacy_id']}（阶段 A 未建）"
                        )
                    entity_id = entity.entity_id
                    parent = (
                        _parent_ref(project, table, item, writer)
                        if item.get("parent")
                        else None
                    )
                    if item.get("parent") and parent is None:
                        project_report["low_confidence"].append(
                            _low_entry(
                                v0_project_id,
                                item,
                                f"parent_unresolved：{item['parent']['domain']}:"
                                f"{item['parent']['legacy_id']}",
                            )
                        )
                        note = (
                            f"- ⚠ parent_unresolved：`{item['parent']['domain']}:"
                            f"{item['parent']['legacy_id']}`"
                        )
                        writer.write_part(
                            entity_id,
                            "body" if "body" in writer.load_card(entity_id)["parts"] else "progress",
                            f"<!-- parent-unresolved:{item['domain']}:{item['legacy_id']} -->\n{note}",
                        )
                    elif parent is not None:
                        writer.clear_parent_note(
                            entity_id, item["domain"], item["legacy_id"]
                        )
                        writer.attach_parent(entity_id, parent.entity_id)
                    writer.write_payload(entity_id, item)
                    if item.get("kind") == "ledger.round":
                        writer.write_round_props(entity_id, item)
                    elif item.get("kind") == "ledger.alignment":
                        referenced = writer.write_alignment_ref(
                            entity_id, item, documents_by_path
                        )
                        if referenced:
                            alignment_refs.append(
                                {
                                    "legacy_id": item["legacy_id"],
                                    "target": entity_id,
                                    "alignment_doc": referenced,
                                    "model_sha256": (item.get("payload") or {}).get("model_sha256"),
                                }
                            )
            elif mode == "append":
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"], kind="appended")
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
                    target_entry = table.get(
                        ref_info.get("domain"), ref_info.get("legacy_id"), kind="session"
                    )
                    entity = (
                        _resolve_alias_ref(project, target_entry["new_ref"], writer)
                        if target_entry
                        else None
                    )
                    if entity is None:
                        project_report["low_confidence"].append(
                            _low_entry(
                                v0_project_id,
                                item,
                                f"追加目标未落盘：{ref_info.get('domain')}:{ref_info.get('legacy_id')}",
                            )
                        )
                        continue
                    part = item.get("append_part") or "body"
                    target_id = entity.entity_id
                    written = writer.write_payload(target_id, item, only_part=part)
                    if not written:
                        writer.append_line(target_id, part, _record_line(item))
                    table.add(item["domain"], item["legacy_id"], target_id, kind="appended")
                    project_report["appends"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": item["legacy_id"],
                            "target": entity.entity_id,
                            "part": part,
                            "created": True,
                            "skipped": False,
                        }
                    )
            elif mode == "aggregate":
                shared = target.get("shared") or target.get("label") or group["category"]
                anchor_entry = table.get("group", shared, kind="aggregate-anchor")
                entity = (
                    _resolve_alias_ref(project, anchor_entry["new_ref"], writer)
                    if anchor_entry
                    else None
                )
                if entity is None:
                    raise ApplyError(f"聚合 session 缺失：{shared}（阶段 A 未建）")
                for item in group["per_record"]:
                    entry = table.get(item["domain"], item["legacy_id"], kind="aggregate")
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
                    written = writer.write_payload(entity.entity_id, item, only_part="progress")
                    if not written:
                        writer.append_line(entity.entity_id, "progress", _record_line(item))
                    if item.get("node_type"):
                        if not writer.has_node(entity.entity_id, item["domain"], item["legacy_id"]):
                            writer.add_node(
                                entity.entity_id,
                                node_type=item["node_type"],
                                label=item["title"],
                                props=_node_props(item),
                            )
                    table.add(
                        item["domain"],
                        item["legacy_id"],
                        entity.entity_id,
                        kind="aggregate",
                        original_id=item.get("original_id"),
                    )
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
                entry = table.get("group", "materials", kind="materials-component")
                component = (
                    _resolve_alias_ref(project, entry["new_ref"], writer) if entry else None
                )
                if component is None:
                    raise ApplyError("材料库组件缺失（阶段 A 未建）")
                materials_component = component
                component_id = component.entity_id
                for item in group["per_record"]:
                    if table.get(item["domain"], item["legacy_id"], kind="file") is not None:
                        project_report["materials"].append(
                            {
                                "group_id": group["group_id"],
                                "legacy_id": item["legacy_id"],
                                "status": "skipped",
                                "skipped": True,
                                "updated": False,
                                "files": [],
                                "expected_files": len(item.get("files") or []),
                                "attached_files": 0,
                            }
                        )
                        continue
                    attached: list[dict] = []
                    missing: list[str] = []
                    mismatched: list[str] = []
                    expected_files = list(item.get("files") or [])
                    for file_entry in expected_files:
                        source = fixture_project / file_entry["path"]
                        expected = file_entry.get("sha256")
                        if not source.is_file():
                            missing.append(file_entry["path"])
                            project_report["low_confidence"].append(
                                _low_entry(
                                    v0_project_id,
                                    item,
                                    "source_missing",
                                    detail=file_entry["path"],
                                )
                            )
                            continue
                        result = writer.attach_file(
                            component_id,
                            source,
                            name=_material_name(file_entry["path"]),
                            expected_sha256=expected,
                        )
                        if result.get("sha_mismatch"):
                            mismatched.append(file_entry["path"])
                            project_report["low_confidence"].append(
                                _low_entry(
                                    v0_project_id,
                                    item,
                                    "sha_mismatch",
                                    detail=file_entry["path"],
                                )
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
                    if missing and not attached:
                        status = "missing"
                    elif missing or mismatched:
                        status = "partial"
                    elif not expected_files:
                        status = "empty"
                    else:
                        status = "ok"
                    if not writer.has_node(component_id, item["domain"], item["legacy_id"]):
                        refs_payload = [
                            {"kind": "file", "value": entry["sha256"], "note": entry["path"]}
                            for entry in attached
                        ]
                        writer.add_node(
                            component_id,
                            node_type="source" if item.get("kind") == "source" else "material",
                            label=item["title"],
                            props={**_node_props(item), "source_path": item.get("source")},
                            refs_payload=refs_payload,
                        )
                    new_ref = attached[0]["file_id"] if attached else component_id
                    table.add(
                        item["domain"],
                        item["legacy_id"],
                        new_ref,
                        kind="file",
                        original_id=item.get("original_id"),
                    )
                    project_report["materials"].append(
                        {
                            "group_id": group["group_id"],
                            "legacy_id": item["legacy_id"],
                            "status": status,
                            "file_id": attached[0]["file_id"] if attached else None,
                            "sha256": attached[0]["sha256"] if attached else None,
                            "files": attached,
                            "expected_files": len(expected_files),
                            "attached_files": len(attached),
                            "missing_files": missing,
                            "sha_mismatch_files": mismatched,
                            "skipped": False,
                        }
                    )
            elif mode == "preserved":
                continue
            else:
                raise ApplyError(f"未知 target.mode：{mode!r}（{group['group_id']}）")

        _apply_documents(
            writer,
            project,
            table,
            fixture_project,
            v0_project_id,
            project_report,
            project_documents,
        )
        project_page_meta = writer.write_project_page(
            project,
            _render_project_page(
                project_report["project_metadata"], project_report["cold_storage"]
            ),
        )
        project_report["project_page_meta"] = {"updated": project_page_meta}
        project_report["alignment_refs"] = alignment_refs
        writer.flush()
        _reconcile_entity_refs(project, project_report)
        _reconcile_material_paths(project, project_report, materials_component)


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
                        "include": entry.get("include"),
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


        preserve_files = {entry["label"]: entry for entry in project_report["preserved"]}
        for group in groups:
            if group["target"]["mode"] != "preserved":
                continue
            label = PRESERVED_GROUP_LABELS.get(group["category"])
            packed = preserve_files.get(label)
            for item in group["per_record"]:
                if table.get(item["domain"], item["legacy_id"], kind="preserved") is not None:
                    continue
                new_ref = packed["file_id"] if packed else None
                if new_ref:
                    table.add(
                        item["domain"],
                        item["legacy_id"],
                        new_ref,
                        kind="preserved",
                        original_id=item.get("original_id"),
                    )
        table.save()


        aliases = table.entries
        by_domain: dict[str, int] = {}
        for entry in aliases:
            by_domain[entry["domain"]] = by_domain.get(entry["domain"], 0) + 1
        group_total = sum(group["source"]["record_count"] for group in groups)
        preserved_group_count = sum(
            group["source"]["record_count"]
            for group in groups
            if group["target"]["mode"] == "preserved"
        )
        excluded = 0 if include_preserved else preserved_group_count
        accounted = group_total + len(plan_low) - excluded
        total = plan_project.get("records") or (group_total + len(plan_low))
        if total != group_total + len(plan_low):
            total = group_total + len(plan_low)
        project_report["aliases"] = {
            "count": len(aliases),
            "by_domain": by_domain,
            "entries": aliases,
        }
        project_report["degradations"] = degradation_by_project.get(v0_project_id, [])
        project_report["reconciliation"] = {
            "records_total": total,
            "records_accounted": accounted,
            "records_excluded_preserved": excluded,
            "records_complete": accounted + excluded == total,
            "records_low_confidence": len(project_report["low_confidence"]),
            "entities_created": sum(
                1 for item in project_report["entities"] if item["created"]
            ),
            "entities_reused": sum(
                1 for item in project_report["entities"] if item["skipped"]
            ),
            "appends": len(project_report["appends"]),
            "materials": len(project_report["materials"]),
            "documents": len(project_report["documents"]),
            "preserved_trees": len(project_report["preserved"]),
            "aliases": len(aliases),
            "unmapped": [item["legacy_id"] for item in project_report["low_confidence"]],
        }
        project_report["version_chain"] = _version_chain_summary(
            project.root, rejected=writer.rejected
        )
        project_reports.append(project_report)

    totals = {
        "projects": len(project_reports),
        "records_total": sum(
            item["reconciliation"]["records_total"] for item in project_reports
        ),
        "records_accounted": sum(
            item["reconciliation"]["records_accounted"] for item in project_reports
        ),
        "records_excluded_preserved": sum(
            item["reconciliation"]["records_excluded_preserved"] for item in project_reports
        ),
        "entities_created": sum(
            item["reconciliation"]["entities_created"] for item in project_reports
        ),
        "entities_reused": sum(
            item["reconciliation"]["entities_reused"] for item in project_reports
        ),
        "appends": sum(item["reconciliation"]["appends"] for item in project_reports),
        "materials": sum(item["reconciliation"]["materials"] for item in project_reports),
        "documents": sum(item["reconciliation"]["documents"] for item in project_reports),
        "preserved_trees": sum(
            item["reconciliation"]["preserved_trees"] for item in project_reports
        ),
        "aliases": sum(item["reconciliation"]["aliases"] for item in project_reports),
    }
    totals["version_chain"] = {
        "blobs": sum(item["version_chain"]["blobs"] for item in project_reports),
        "objects_bytes": sum(
            item["version_chain"]["objects_bytes"] for item in project_reports
        ),
        "large_text_registered": sum(
            item["version_chain"]["large_text_registered"] for item in project_reports
        ),
        "rejected": sum(item["version_chain"]["rejected"] for item in project_reports),
        "rejected_note": (
            "0 = 本轮无闸门拒绝；apply 为 fail-stop，拒绝即中止，不会出现在成功报表"
        ),
    }
    totals["records_complete"] = all(
        item["reconciliation"]["records_complete"] for item in project_reports
    )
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
        "low_confidence": [
            item for project in project_reports for item in project["low_confidence"]
        ],
    }
    return ApplyResult(report)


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

    def __repr__(self) -> str:
        return (
            f"<ApplyResult projects={len(self._data.get('projects', []))} "
            f"entities={self._data.get('totals', {}).get('entities_created')}>"
        )


__all__ = [
    "ApplyError",
    "ApplyResult",
    "BUILTIN_ORDER",
    "MIG_TASK_DATA",
    "SHARED_SESSIONS",
    "apply",
]
