"""语义迁移方案（plan）：v0 快照 → 分组映射初稿 ``sa.migration-plan/1``。

P4.2 的核心是「LLM 提议 → 人确认 → LLM 执行」流水线的**中间层**：本模块产出
**待用户过目的方案初稿**（规则引擎 + 语义标注，不是在线调 LLM）。真正的语义
修正发生在用户过目阶段；``apply`` 只执行已确认的方案。

输入：P4.1 ``sa.v0-snapshot/1``（文件路径 / dict / ScanResult）。
输出：``sa.migration-plan/1``（JSON）：

- ``groups[]``：语义分组（如「cycle 疑问 10 条 → 10 个话题 session」），每组含
  source（v0 记录）/ target（新体系落点）/ confidence / rationale / per_record；
- ``low_confidence[]``：语义模糊/引用解析不到/无规则可映射的条目——**暂停上报，
  不自行决定**；
- ``preserved[]``：走 preserved-bytes 的原字节树（report/deliverables/publish/
  notes/_dev/dialect/legacy outputs）；
- ``degradations[]``：语义降级逐条（权限/多对多复核/时序迭代/轮次分组 + 次级）。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from .v0 import ScanResult
from .v0.rules import DEGRADATIONS, RULES, Rule, degradation_list, rule_for

PLAN_SCHEMA = "sa.migration-plan/1"
GENERATOR = "study_arca.migrate.plan"
_CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}
_TITLE_LIMIT = 120
_SLUG_LIMIT = 56
#: RULES 顺序 = 分组输出顺序（父/被引实体先出现；apply 两阶段的双保险）
_CATEGORY_ORDER = {rule.category: index for index, rule in enumerate(RULES)}


class PlanError(ValueError):
    """plan 输入/结构错误。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_snapshot(snapshot: Any) -> dict:
    if isinstance(snapshot, ScanResult):
        return snapshot.to_dict()
    if isinstance(snapshot, dict):
        data = snapshot
    else:
        path = Path(snapshot)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PlanError(f"快照不可读（{path}）：{exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != "sa.v0-snapshot/1":
        raise PlanError("输入不是 sa.v0-snapshot/1 快照")
    if not isinstance(data.get("projects"), list):
        raise PlanError("快照缺少 projects 数组")
    return data


def _as_text(value: Any, *, limit: int = _TITLE_LIMIT) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = " ".join(value.split())
    elif isinstance(value, (list, tuple)):
        parts = [_as_text(item, limit=limit) for item in value[:3]]
        text = "；".join(part for part in parts if part)
    elif isinstance(value, dict):
        for key in ("title", "summary", "text", "statement", "label", "id"):
            if value.get(key):
                return _as_text(value[key], limit=limit)
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    text = " ".join(text.split())
    return text[:limit]


def _title_for(rule: Rule, record: dict, index: int) -> str:
    data = record.get("data")
    if rule.title_fields:
        for field in rule.title_fields:
            if isinstance(data, dict):
                text = _as_text(data.get(field))
                if text:
                    return text
            elif data is not None:
                text = _as_text(data)
                if text:
                    return text
    elif data is not None and not isinstance(data, dict):
        text = _as_text(data)
        if text:
            return text
    legacy_id = record.get("id") or f"{rule.category}-{index:04d}"
    return f"{rule.kind} {legacy_id}"


def _parse_date(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        try:
            return date.fromisoformat(text[:10]).isoformat()
        except ValueError:
            return None


def _record_date(record: dict, fallback: str) -> str:
    data = record.get("data")
    if isinstance(data, dict):
        for field in ("at", "created", "as_of", "retrieved_at", "first_asserted", "frozen_at"):
            value = _parse_date(data.get(field))
            if value:
                return value
    return fallback


def _project_date(project: dict, project_record: dict | None) -> str:
    if project_record:
        for field in ("created", "as_of"):
            value = _parse_date(project_record.get("data", {}).get(field))
            if value:
                return value
    return "2026-12-03"


def _slug_token(text: str) -> str:
    raw = "".join(ch.lower() if (ch.isascii() and ch.isalnum()) else "-" for ch in text)
    raw = "-".join(part for part in raw.split("-") if part)
    if not raw:
        raw = "item"
    return raw[:_SLUG_LIMIT].strip("-") or "item"


def _slug_for(rule: Rule, legacy_id: str, index: int) -> str:
    return _slug_token(f"{rule.category}-{legacy_id}")


def _synthetic_legacy_id(
    rule: Rule, record: dict, index: int, counts: dict[tuple[str, str], int]
) -> str:
    """无 v0 id 的记录（unknown/search-query）的稳定合成 id（P3-14）。

    哈希取**记录内容**而不是位置：输入重排不改变 id；同内容多条用出现序号兜底。
    """

    payload = json.dumps(record.get("data"), ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
    key = (rule.category, digest)
    occurrence = counts.get(key, 0) + 1
    counts[key] = occurrence
    suffix = "" if occurrence == 1 else f"-{occurrence}"
    return f"{rule.category}-{digest}{suffix}"


def _ids_by_domain(records: Iterable[dict]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for record in records:
        record_id = record.get("id")
        if isinstance(record_id, str) and record_id:
            found.setdefault(record.get("domain"), set()).add(record_id)
    return found


def _round_by_question(records: Iterable[dict]) -> dict[str, str]:
    """cycle.round.questions[] → {question_id: round_id}（问题本身没有 round 字段）。"""

    mapping: dict[str, str] = {}
    for record in records:
        if record.get("kind") != "cycle.round":
            continue
        data = record.get("data") if isinstance(record.get("data"), dict) else {}
        round_id = record.get("id")
        questions = data.get("questions")
        if isinstance(questions, str):
            try:
                questions = json.loads(questions)
            except json.JSONDecodeError:
                questions = [questions]
        if isinstance(questions, list) and isinstance(round_id, str):
            for question in questions:
                if isinstance(question, str):
                    mapping[question] = round_id
    return mapping


def _ref_value(data: Any, field: str) -> str | None:
    if not isinstance(data, dict):
        return None
    value = data.get(field)
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, str) and value else None


def _files_under(file_index: list[dict], prefix: str) -> list[dict]:
    clean = prefix.strip("/")
    return [
        {"path": item["path"], "sha256": item["sha256"], "bytes": item["bytes"]}
        for item in file_index
        if item["path"] == clean or item["path"].startswith(clean + "/")
    ]


def _files_for_record(rule: Rule, record: dict, file_index: list[dict]) -> list[dict]:
    if rule.files_from is None:
        return []
    data = record.get("data") if isinstance(record.get("data"), dict) else {}
    if rule.files_from == "source_dir":
        source = record.get("source") or ""
        base = source.split("#", 1)[0]
        directory = os.path.dirname(base).replace("\\", "/")
        return _files_under(file_index, directory)
    path = data.get("path")
    if not isinstance(path, str) or not path:
        return []
    path = path.replace("\\", "/").strip("/")
    if rule.files_from == "provided":
        path = f"brief/provided/{path}"
    exact = [item for item in file_index if item["path"] == path]
    if exact:
        return [{"path": item["path"], "sha256": item["sha256"], "bytes": item["bytes"]} for item in exact]
    directory = os.path.dirname(path)
    return _files_under(file_index, directory) if directory else []


def _preserved_entries(project: dict) -> list[dict]:
    """项目级 preserved-bytes 清单（不依赖记录，按文件系统快照路径判断）。"""

    files = project.get("files") or []
    entries: list[tuple[str, str, list[str] | None, str]] = [
        ("v0-report", "report", None, "report 域整体下线（A19）；原始编排/预览字节只读保留"),
        ("v0-deliverables", "deliverables", None, "交付目录树（deck/report 各版本）只读保留"),
        ("v0-publish", "publish", None, "发布包/清单只读保留"),
        ("v0-notes", "analysis/notes", None, "代理工作笔记（过程件，无业务身份）只读子树"),
        ("v0-dev", "_dev", None, "开发治理过程件只读子树（01 §2.8；门禁原件）"),
        ("v0-dialect", "dialect", None, "方言机制退役，原文只读保留"),
        ("v0-outputs-legacy", "outputs", ["*.record.json", "*.review.json"], "outputs 双历史：遗留散文件原字节 preserved（01 §2.8）"),
        # P1-2 保底：原始记录容器整份进 preserved（载荷落盘是主，原件是保底）
        ("v0-cycle-records", "research", ["cycle.json"], "研究循环原始记录容器（载荷落盘的保底原件）"),
        ("v0-ledger-records", "synthesis", ["ledger.json"], "复盘账本原始记录容器（载荷落盘的保底原件）"),
        ("v0-findings-records", "analysis/findings", ["*.json"], "断言层原始记录（claims/facts/conflicts）"),
        ("v0-work-model-records", "work-model", ["model.json"], "工作模型原始记录（w-####/unknowns）"),
        ("v0-outputs-registry", "outputs", ["registry.json"], "输出登记现行权威原件（01 §2.8 正常迁移的字节保底）"),
    ]
    result: list[dict] = []
    for label, source_dir, include, reason in entries:
        matched = [
            item
            for item in files
            if item["path"].startswith(source_dir.rstrip("/") + "/")
            and (
                include is None
                or any(PurePosixPath(item["path"]).match(pattern) for pattern in include)
            )
        ]
        if not matched:
            continue
        result.append(
            {
                "project_id": project["id"],
                "group_id": f"preserved-{label}",
                "label": label,
                "source_dir": source_dir,
                "include": include,
                "reason": reason,
                "file_count": len(matched),
                "bytes": sum(item["bytes"] for item in matched),
                "paths": [item["path"] for item in matched],
            }
        )
    return result


def _document_entries(project: dict) -> list[dict]:
    """P4.3 补迁（2026-12-03 用户裁定 2）+ P4.5 基线清扫（裁定 B）：v1 有语义落点的非记录文档。

    只收「内容本身是读者/下游要用的语义资产」的文本/结构文件；脚本、索引、README、
    快照 JSON、仓库归档包等“无 v1 语义落点”的细节件不在此列（见 v1 完备性清单）。
    统一落到项目材料库组件（File + material 节点 + 报告 documents 行）。

    P4.5 增补：``project.json`` 本体（category=project-meta）与 ``analysis/structures``
    全部派生结构文件（category=structure；2026-12-03 用户裁定「并入 v0-materials session
    的 files」）。
    """

    files = project.get("files") or []
    records = project.get("records") or []
    selected: list[tuple[dict, str, str, dict]] = []

    def add_by_path(path: str, category: str, title: str, extra: dict | None = None) -> None:
        for item in files:
            if item["path"] == path:
                selected.append((item, category, title, extra or {}))
                return

    # P4.5 A1：project.json 本体（<2KB）作项目元数据文档留档
    add_by_path("project.json", "project-meta", "项目元数据（project.json）")

    add_by_path("brief/brief.md", "brief", "项目简报（brief.md）")

    # 对齐文档 ↔ ledger.alignment 的 model_sha256（按 round r-#### 对应）
    alignment_sha: dict[str, str] = {}
    for record in records:
        if record.get("kind") != "ledger.alignment":
            continue
        data = record.get("data") if isinstance(record.get("data"), dict) else {}
        round_id = data.get("round")
        sha = data.get("model_sha256")
        if isinstance(round_id, str) and isinstance(sha, str) and sha:
            alignment_sha[round_id] = sha

    for item in files:
        path = item["path"]
        if not path.startswith("synthesis/") or not path.endswith(".md"):
            continue
        if path == "synthesis/README.md":
            continue
        if path.startswith("synthesis/alignments/"):
            round_id = PurePosixPath(path).stem
            extra = {
                "alignment_round": round_id,
                "model_sha256": alignment_sha.get(round_id),
            }
            title = f"对齐正文 {round_id}"
            selected.append((item, "alignment", title, extra))
        else:
            selected.append((item, "synthesis", PurePosixPath(path).stem, {}))

    for item in files:
        path = item["path"]
        if path.startswith("analysis/datasets/") and path.endswith(".csv"):
            selected.append((item, "dataset", PurePosixPath(path).stem, {}))
        elif path == "analysis/coverage.md":
            selected.append((item, "analysis", "分析覆盖说明", {}))
        elif path.startswith("analysis/findings/") and path.endswith(".md"):
            selected.append((item, "analysis", f"断言层台账 {PurePosixPath(path).stem}", {}))
        elif path.startswith("analysis/structures/"):
            # P4.5 B：结构图/PDB/3D HTML 并入材料库（v0-materials session 的 files）
            selected.append((item, "structure", PurePosixPath(path).stem, {}))

    result: list[dict] = []
    seen: set[str] = set()
    for item, category, title, extra in selected:
        if item["path"] in seen:
            continue
        seen.add(item["path"])
        entry = {
            "project_id": project["id"],
            "path": item["path"],
            "category": category,
            "title": title,
            "sha256": item["sha256"],
            "bytes": item["bytes"],
        }
        for key, value in extra.items():
            if value not in (None, ""):
                entry[key] = value
        result.append(entry)
    result.sort(key=lambda entry: entry["path"])
    return result


#: P4.5 A1：v0 project.json 的元数据字段（用户裁定 12 字段；缺省不写空）
PROJECT_METADATA_FIELDS = (
    "question",
    "out_of_scope",
    "acceptance",
    "owner",
    "deliverables",
    "requester",
    "review_level",
    "as_of",
    "stale_days",
    "schema",
    "workspace_type",
    "workflow",
)


def _project_metadata(project_record: dict | None) -> dict:
    data = (project_record or {}).get("data") if project_record else None
    if not isinstance(data, dict):
        return {}
    return {
        field: data[field]
        for field in PROJECT_METADATA_FIELDS
        if data.get(field) not in (None, "", [], {})
    }


def _cold_storage_entries(project: dict) -> list[dict]:
    """P4.5 B：archive/ 冷存储文件的指针清单（不搬字节；sha 由 fixtures.json 钉住）。"""

    files = project.get("files") or []
    return [
        {"path": item["path"], "sha256": item["sha256"], "bytes": item["bytes"]}
        for item in files
        if item["path"].startswith("archive/")
    ]


#: P4.5 B：脚手架/过程件的精确路径口径（与 v1-gaps 192 清单一致；不扫 preserved 树）
_SCAFFOLD_PATHS = {
    ".gitattributes",
    ".gitignore",
    "analysis/datasets/.gitkeep",
    "brief/inbox/README.md",
    "outputs/README.md",
    "references/README.md",
    "references/index.json",
    "synthesis/README.md",
    "work-model/README.md",
    "work-orders/README.md",
    "research/README.md",
    "search/index.json",
}


def _closure_classes(project: dict) -> dict[str, list[str]]:
    """P4.5 B：142 缺口文件的闭合分类（供迁移报告 degradations 注记）。

    structures 走 documents 补塞、不算降级；其余四类登记关闭。
    """

    files = project.get("files") or []
    classes: dict[str, list[str]] = {
        "research-ir": [],
        "tools": [],
        "archive": [],
        "scaffold": [],
    }
    for item in files:
        path = item["path"]
        if path.startswith("analysis/research-ir/") and path.endswith(".json"):
            classes["research-ir"].append(path)
        elif path.startswith("tools/"):
            classes["tools"].append(path)
        elif path.startswith("archive/"):
            classes["archive"].append(path)
        elif path in _SCAFFOLD_PATHS or (
            path.startswith("brief/") and path.endswith(".md") and path.count("/") == 1
        ):
            # brief 根级授权摘录/纠偏说明：语义已由 agreement/props 与 preserved 承接
            classes["scaffold"].append(path)
    for key in classes:
        classes[key] = sorted(set(classes[key]))
    return classes




def _plan_project(project: dict) -> dict:
    files = project.get("files") or []
    records = project.get("records") or []
    file_index = list(files)
    ids_by_domain = _ids_by_domain(records)
    round_map = _round_by_question(records)
    project_record = next((rec for rec in records if rec.get("kind") == "project"), None)
    fallback_date = _project_date(project, project_record)

    groups: list[dict] = []
    low: list[dict] = []
    counters: dict[str, int] = {}
    synthetic_counts: dict[tuple[str, str], int] = {}
    grouped: dict[str, list[tuple[Rule, dict, int]]] = {}

    for record in records:
        rule = rule_for(record.get("kind"))
        if rule is None:
            low.append(
                {
                    "project_id": project["id"],
                    "domain": record.get("domain"),
                    "legacy_id": record.get("id"),
                    "kind": record.get("kind"),
                    "source": record.get("source"),
                    "reason": "无映射规则（语义归属未定，暂停上报）",
                }
            )
            continue
        index = counters.get(rule.kind, 0)
        counters[rule.kind] = index + 1
        grouped.setdefault(rule.category, []).append((rule, record, index))

    for category in sorted(grouped, key=lambda item: _CATEGORY_ORDER.get(item, 999)):
        items = grouped[category]
        first_rule = items[0][0]
        rule_list = {item[0] for item in items}
        confidence = min((rule.confidence for rule in rule_list), key=_CONFIDENCE_ORDER.get)
        degradation_ids: list[str] = []
        for rule in rule_list:
            for degradation in rule.degradations:
                if degradation not in degradation_ids:
                    degradation_ids.append(degradation)
        rationale = first_rule.rationale
        if len(rule_list) > 1:
            rationale += "（同类记录合并处理）"

        per_record: list[dict] = []
        for rule, record, index in items:
            legacy_id = record.get("id")
            if not isinstance(legacy_id, str) or not legacy_id:
                legacy_id = _synthetic_legacy_id(rule, record, index, synthetic_counts)
            title = _title_for(rule, record, index)
            item: dict[str, Any] = {
                "legacy_id": legacy_id,
                "original_id": record.get("id"),
                "kind": record.get("kind"),
                "domain": rule.domain,
                "source": record.get("source"),
                "title": title,
                "slug": _slug_for(rule, legacy_id, index),
                "date": _record_date(record, fallback_date),
                "mode": rule.mode,
                "node_type": rule.node_type,
                "append_part": rule.append_part,
                # P1-2：记录载荷随方案走（apply 写正文/节点 props 的唯一数据源）
                "payload": record.get("data"),
            }
            if rule.mode == "material":
                item["files"] = _files_for_record(rule, record, file_index)
            # append：引用解析；解析不到不自行决定 → 低置信度上报
            if rule.mode == "append":
                ref = _ref_value(record.get("data"), rule.ref_field or "")
                ref_domain = rule.ref_domain or rule.domain
                item["ref"] = {"domain": ref_domain, "legacy_id": ref} if ref else None
                if not ref or ref not in ids_by_domain.get(ref_domain, set()):
                    low.append(
                        {
                            "project_id": project["id"],
                            "domain": rule.domain,
                            "legacy_id": legacy_id,
                            "kind": record.get("kind"),
                            "source": record.get("source"),
                            "reason": f"追加目标解析不到：{rule.ref_field}={ref!r}（{ref_domain}）",
                        }
                    )
                    continue
            # 父实体：显式字段或 round.questions 反查
            parent: dict[str, str] | None = None
            if rule.parent_from_round:
                parent_id = round_map.get(legacy_id)
                if parent_id:
                    parent = {"domain": "cycle", "legacy_id": parent_id}
            elif rule.parent_field:
                parent_id = _ref_value(record.get("data"), rule.parent_field)
                if parent_id:
                    parent = {"domain": rule.parent_domain or rule.domain, "legacy_id": parent_id}
            if parent is not None and parent["legacy_id"] not in ids_by_domain.get(parent["domain"], set()):
                # P1-1：两阶段后仍解析不到的父链 → 低置信度上报（不静默丢）
                low.append(
                    {
                        "project_id": project["id"],
                        "domain": rule.domain,
                        "legacy_id": legacy_id,
                        "kind": record.get("kind"),
                        "source": record.get("source"),
                        "reason": f"parent_unresolved：{rule.parent_field or 'round.questions'}="
                        f"{parent['domain']}:{parent['legacy_id']}",
                    }
                )
                continue
            if parent is not None:
                item["parent"] = parent
            per_record.append(item)

        if not per_record:
            continue
        source_records = [
            {
                "legacy_id": item["legacy_id"],
                "original_id": item["original_id"],
                "kind": item["kind"],
                "source": item["source"],
            }
            for item in per_record
        ]
        groups.append(
            {
                "group_id": f"{project['id']}::{category}",
                "project_id": project["id"],
                "category": category,
                "source": {
                    "domain": first_rule.domain,
                    "kinds": sorted({item["kind"] for item in per_record}),
                    "record_count": len(per_record),
                    "records": source_records,
                },
                "target": {
                    "mode": first_rule.mode,
                    "lineage": first_rule.lineage,
                    "template_id": first_rule.template_id,
                    "shared": first_rule.shared,
                    "count": len(per_record),
                    "label": first_rule.category if first_rule.mode == "preserved" else None,
                },
                "confidence": confidence,
                "rationale": rationale,
                "degradations": degradation_list(tuple(degradation_ids)),
                "per_record": per_record,
            }
        )

    preserved = _preserved_entries(project)
    documents = _document_entries(project)
    project_data = (project_record or {}).get("data") if project_record else None
    v0_status = project_data.get("status") if isinstance(project_data, dict) else None
    # 门禁原件降级：只有 _dev/03 存在时才登记（D16）
    has_gate = any(item["path"].startswith("_dev/03") for item in files)
    closure = _closure_classes(project)
    project_degradations = _collect_degradations(
        groups, project["id"], has_gate=has_gate, closure=closure
    )
    return {
        "project_id": project["id"],
        "project_json_id": project.get("project_json_id"),
        "profile": project.get("profile"),
        "title": _as_text(
            (project_record or {}).get("data", {}).get("title") if project_record else project["id"]
        )
        or project["id"],
        "v0_git": project.get("git"),
        # P2-3：v0 项目状态随方案走，apply 落 project record 的 lifecycle/legacy_status
        "v0_status": v0_status if isinstance(v0_status, str) and v0_status else None,
        # P4.5 A1：project.json 元数据随方案走（apply 写项目页正文/record props）
        "metadata": _project_metadata(project_record),
        # P4.5 B：archive/ 冷存储指针（path+sha256，不搬字节）
        "cold_storage": _cold_storage_entries(project),
        "groups": groups,
        "low_confidence": low,
        "preserved": preserved,
        "documents": documents,
        "degradations": project_degradations,
    }


def _collect_degradations(
    groups: list[dict],
    project_id: str,
    *,
    has_gate: bool,
    closure: dict[str, list[str]] | None = None,
) -> list[dict]:
    counts: dict[str, int] = {}
    for group in groups:
        for definition in group["degradations"]:
            counts[definition["id"]] = counts.get(definition["id"], 0) + group["source"]["record_count"]
    result: list[dict] = []
    for degradation_id in sorted(counts):
        definition = dict(DEGRADATIONS[degradation_id])
        definition["affected_records"] = counts[degradation_id]
        definition["project_id"] = project_id
        result.append(definition)
    if has_gate:
        definition = dict(DEGRADATIONS["D16"])
        definition["affected_records"] = 1
        definition["project_id"] = project_id
        result.append(definition)
    # P4.5 B：142 缺口文件的四类闭合登记（附关闭文件清单，供迁移报告审计）
    closure = closure or {}
    for degradation_id, key in (
        ("D17", "research-ir"),
        ("D18", "tools"),
        ("D19", "archive"),
        ("D20", "scaffold"),
    ):
        paths = list(closure.get(key) or [])
        if not paths:
            continue
        definition = dict(DEGRADATIONS[degradation_id])
        definition["affected_records"] = len(paths)
        definition["closed_files"] = paths
        definition["project_id"] = project_id
        result.append(definition)
    return result


def _merge_degradations(items: list[dict]) -> list[dict]:
    """同一降级 id 跨项目合并成一条（projects[] + 总受影响记录数）。"""

    merged: dict[str, dict] = {}
    for item in items:
        degradation_id = item["id"]
        target = merged.setdefault(
            degradation_id,
            {
                **{key: value for key, value in item.items() if key not in ("project_id", "affected_records")},
                "projects": [],
                "affected_records": 0,
            },
        )
        project_id = item.get("project_id")
        if project_id and project_id not in target["projects"]:
            target["projects"].append(project_id)
        target["affected_records"] += int(item.get("affected_records") or 0)
    return [merged[key] for key in sorted(merged)]


def plan(snapshot: Any, *, project_ids: Iterable[str] | str | None = None) -> "MigrationPlan":
    """把 v0 快照转成待确认的迁移方案（``sa.migration-plan/1``）。"""

    data = _load_snapshot(snapshot)
    wanted = None
    if project_ids is not None:
        wanted = {project_ids} if isinstance(project_ids, str) else set(project_ids)

    project_plans = []
    for project in data["projects"]:
        if wanted is not None and project.get("id") not in wanted:
            continue
        project_plans.append(_plan_project(project))
    if wanted is not None and not project_plans:
        raise PlanError(f"快照里找不到项目：{sorted(wanted)}")

    groups = [group for project in project_plans for group in project["groups"]]
    low = [item for project in project_plans for item in project["low_confidence"]]
    preserved = [item for project in project_plans for item in project["preserved"]]
    documents = [item for project in project_plans for item in project["documents"]]
    degradations = _merge_degradations(
        [item for project in project_plans for item in project["degradations"]]
    )

    raw_totals = {
        project["id"]: len(project.get("records") or []) for project in data["projects"]
    }
    if wanted is None:
        records_total = sum(raw_totals.values())
    else:
        records_total = sum(raw_totals.get(project_id, 0) for project_id in wanted)
    covered = sum(group["source"]["record_count"] for group in groups)
    low_count = len(low)
    coverage = {
        "records_total": records_total,
        "records_covered": covered,
        "records_low_confidence": low_count,
        "records_accounted": covered + low_count,
        "groups": len(groups),
        "preserved_trees": len(preserved),
    }
    coverage["complete"] = coverage["records_accounted"] == coverage["records_total"]

    payload = {
        "schema": PLAN_SCHEMA,
        "generated_at": _now(),
        "generator": GENERATOR,
        "source": {
            "snapshot_schema": data.get("schema"),
            "generated_at": data.get("generated_at"),
            "fixture_root": data.get("fixture_root"),
            "totals": data.get("totals"),
        },
        "projects": [
            {
                "project_id": project["project_id"],
                "project_json_id": project.get("project_json_id"),
                "profile": project["profile"],
                "title": project["title"],
                "v0_git": project["v0_git"],
                "v0_status": project.get("v0_status"),
                "metadata": project.get("metadata") or {},
                "cold_storage": project.get("cold_storage") or [],
                "groups": len(project["groups"]),
                "documents": len(project["documents"]),
                "records": sum(group["source"]["record_count"] for group in project["groups"])
                + len(project["low_confidence"]),
            }
            for project in project_plans
        ],
        "groups": groups,
        "low_confidence": low,
        "preserved": preserved,
        "documents": documents,
        "degradations": degradations,
        "coverage": coverage,
        "rules": {
            "schema": "sa.migration-rules/1",
            "count": len(RULES),
            "kinds": [rule.kind for rule in RULES],
        },
    }
    return MigrationPlan(payload)


class MigrationPlan:
    """``sa.migration-plan/1`` 的轻量包装（dict 语义 + JSON 落盘）。"""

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

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return (
            f"<MigrationPlan groups={len(self._data.get('groups', []))} "
            f"low={len(self._data.get('low_confidence', []))}>"
        )


def validate_plan(data: dict) -> list[str]:
    """结构校验（返回错误清单；供 apply/report 与测试共用）。

    P2-6：不止查字段存在，还查**对账三角**——各分组 ``record_count`` 求和 +
    ``low_confidence`` 条数 == ``records_total``；且 coverage 内部三个数字自洽。
    """

    errors: list[str] = []
    if not isinstance(data, dict):
        return ["plan 必须是对象"]
    if data.get("schema") != PLAN_SCHEMA:
        errors.append(f"schema 不是 {PLAN_SCHEMA}")
    for key in ("groups", "low_confidence", "preserved", "degradations"):
        if not isinstance(data.get(key), list):
            errors.append(f"{key} 必须是数组")
    coverage = data.get("coverage")
    groups = data.get("groups") if isinstance(data.get("groups"), list) else []
    low = data.get("low_confidence") if isinstance(data.get("low_confidence"), list) else []
    group_total = 0
    for group in groups:
        for key in ("group_id", "project_id", "category", "source", "target", "confidence", "rationale"):
            if key not in group:
                errors.append(f"group 缺字段 {key}")
        if group.get("confidence") not in ("high", "medium", "low"):
            errors.append(f"group {group.get('group_id')} confidence 非法")
        per_record = group.get("per_record")
        if not isinstance(per_record, list):
            errors.append(f"group {group.get('group_id')} 缺 per_record")
            continue
        source = group.get("source") if isinstance(group.get("source"), dict) else {}
        count = source.get("record_count")
        if not isinstance(count, int) or count < 0:
            errors.append(f"group {group.get('group_id')} record_count 非法")
            continue
        if count != len(per_record):
            errors.append(
                f"group {group.get('group_id')} record_count={count} != per_record={len(per_record)}"
            )
        group_total += count
    if not isinstance(coverage, dict):
        errors.append("coverage 必须是对象")
        return errors
    total = coverage.get("records_total")
    covered = coverage.get("records_covered")
    low_count = coverage.get("records_low_confidence")
    accounted = coverage.get("records_accounted")
    if covered != group_total:
        errors.append(f"coverage.records_covered={covered} != 分组求和 {group_total}")
    if low_count != len(low):
        errors.append(f"coverage.records_low_confidence={low_count} != low_confidence {len(low)}")
    if accounted != group_total + len(low):
        errors.append(
            f"coverage.records_accounted={accounted} != 分组求和+low={group_total + len(low)}"
        )
    if total != accounted:
        errors.append(f"coverage.records_total={total} != records_accounted={accounted}（对账三角不闭合）")
    if coverage.get("complete") is not (total == accounted):
        errors.append("coverage.complete 与对账三角不一致")
    return errors


__all__ = ["GENERATOR", "MigrationPlan", "PLAN_SCHEMA", "PlanError", "plan", "validate_plan"]
