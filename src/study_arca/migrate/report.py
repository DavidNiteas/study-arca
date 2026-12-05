"""迁移报告 schema（``sa.migration-report/1``）：apply 产出 / verify 的四层对账输入。

报告是 apply 的**如实记录**，不是方案：它说明实际建了哪些实体、挂了哪些字节、
登记了哪些 alias、方案里的低置信度/降级是否原样带出。P4.3 verify 将在此之上做
L0 清单 / L1 身份 / L2 业务 / L3 字节四层判定。

字段表（顶层）
--------------

==================  ==========================================================
字段                 说明
==================  ==========================================================
``schema``          ``sa.migration-report/1``
``generated_at``    UTC ISO8601
``plan``            方案来源（schema/generated_at/coverage）
``source``          快照来源（schema/fixture_root/totals）
``target``          目标 arca/space 身份
``projects[]``      逐项目结果（实体/材料/preserved/alias/降级/对账）
``totals``          跨项目合计
``degradations[]``  方案降级原样带出（apply 不改写）
``low_confidence[]`` 方案低置信度原样带出（apply 不自行决定）
==================  ==========================================================

``projects[]`` 字段
-------------------

``v0_project_id`` / ``project_id`` / ``project_ref`` / ``project_created``：
    项目身份承接结果；
``groups[]``：方案分组的 confidence/rationale 摘要（P3-10，plan↔report 对账）；
``entities[]``：每个新实体 ``{group_id, legacy_id, entity_kind, entity_id,
    entity_ref, template_id, lineage, created, skipped}``（P3-8 台账可见性）；
``appends[]``：追加记录 ``{group_id, legacy_id, target, part, created, skipped}``；
``materials[]``：材料挂载 ``{group_id, legacy_id, status, file_id, sha256,
    files[], expected_files, attached_files, missing_files, sha_mismatch_files,
    skipped}``；``files[]`` 每项 ``{path, file_id, sha256, filename,
    path_on_disk, updated}``（``path_on_disk`` 是 flush 后的真实物理路径，P2-5）。
    ``status`` ∈ ``ok/partial/missing/empty/skipped``；缺源文件与 sha 失配进
    ``low_confidence``（``source_missing`` / ``sha_mismatch``，P2-6）。
``preserved[]``：``{group_id, label, file_id, sha256, file_count, total_bytes,
    archive, manifest_file_id, source_dir, include, updated}``（``include`` 为 1.0.4
    新增的可选子集过滤维度，``null`` = 全树）；
``documents[]``：P4.3 补迁的语义文档（brief/synthesis/analysis 文本）
    ``{path, category, title, sha256, bytes, file_id, filename, path_on_disk,
    status, skipped, files}``；
``project_legacy``：v0 项目状态承接 ``{v0_status, lifecycle, updated}``
    （写入 ``record.json`` 的 ``legacy_status`` / ``lifecycle``，P2-3）；
``aliases``：``{count, by_domain, entries}``；
``degradations`` / ``low_confidence``：方案条目 + apply 发现的 parent_unresolved；
``reconciliation``：``{records_total, records_accounted,
    records_excluded_preserved, records_complete, records_low_confidence,
    entities_created, entities_reused, appends, materials, documents,
    preserved_trees, aliases, unmapped}``。
"""

from __future__ import annotations

REPORT_SCHEMA = "sa.migration-report/1"

PROJECT_FIELDS = (
    "v0_project_id",
    "project_id",
    "project_ref",
    "project_created",
    "groups",
    "entities",
    "appends",
    "materials",
    "preserved",
    "aliases",
    "degradations",
    "low_confidence",
    "reconciliation",
)

RECONCILIATION_FIELDS = (
    "records_total",
    "records_accounted",
    "records_excluded_preserved",
    "records_complete",
    "records_low_confidence",
    "entities_created",
    "entities_reused",
    "appends",
    "materials",
    "preserved_trees",
    "aliases",
    "unmapped",
)


def validate_report(data: dict) -> list[str]:
    """结构校验（返回错误清单；P4.3 verify / 测试共用）。"""

    errors: list[str] = []
    if not isinstance(data, dict):
        return ["report 必须是对象"]
    if data.get("schema") != REPORT_SCHEMA:
        errors.append(f"schema 不是 {REPORT_SCHEMA}")
    for key in ("plan", "source", "target", "projects", "totals", "degradations", "low_confidence"):
        if key not in data:
            errors.append(f"缺顶层字段 {key}")
    projects = data.get("projects")
    if not isinstance(projects, list):
        errors.append("projects 必须是数组")
        return errors
    for index, project in enumerate(projects):
        if not isinstance(project, dict):
            errors.append(f"projects[{index}] 必须是对象")
            continue
        for key in PROJECT_FIELDS:
            if key not in project:
                errors.append(f"projects[{index}] 缺字段 {key}")
        aliases = project.get("aliases")
        if not isinstance(aliases, dict):
            errors.append(f"projects[{index}].aliases 必须是对象")
        else:
            for key in ("count", "by_domain", "entries"):
                if key not in aliases:
                    errors.append(f"projects[{index}].aliases 缺字段 {key}")
        reconciliation = project.get("reconciliation")
        if not isinstance(reconciliation, dict):
            errors.append(f"projects[{index}].reconciliation 必须是对象")
            continue
        for key in RECONCILIATION_FIELDS:
            if key not in reconciliation:
                errors.append(f"projects[{index}].reconciliation 缺字段 {key}")
        total = reconciliation.get("records_total")
        accounted = reconciliation.get("records_accounted")
        excluded = reconciliation.get("records_excluded_preserved")
        if None not in (total, accounted, excluded):
            if accounted != total - excluded:
                errors.append(
                    f"projects[{index}] 对账不完整：records_accounted != records_total - "
                    "records_excluded_preserved"
                )
            if reconciliation.get("records_complete") is not (accounted + excluded == total):
                errors.append(f"projects[{index}] records_complete 与对账三角不一致")
    return errors


__all__ = [
    "PROJECT_FIELDS",
    "RECONCILIATION_FIELDS",
    "REPORT_SCHEMA",
    "validate_report",
]
