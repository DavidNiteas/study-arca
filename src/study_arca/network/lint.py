"""network lint：结构错误（error）+ 提示（warning/info）+ 开放矛盾清单。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.2 + `02-施工路线图.md` P2.3 ③。

**分级口径**：

| 级别 | 判据 | 例子 |
|---|---|---|
| error | 网络结构不成立（拒载同一套规则） | 环 / self-loop / 悬空端点 / 非法 type/rel / 重复 id / session 节点无 session 引用 |
| warning | 结构成立但语义上需人看一眼 | refs 指向不存在的对象 / 已撤回节点仍挂着边 |
| info | 正常状态的显式登记 | 开放矛盾清单 / 已撤回节点清单 / 空网络 |

**开放矛盾不是错误**：`contradiction` 边是「未消解张力」的显式登记，lint 单列报告、
不判失败（01 §2.9.2：网络是推理网络，承载的是正在使用的矛盾，而不是精确知识图谱）。

**status 三态**：`ok`（结构成立且引用解析完成）/ `degraded`（结构成立但引用解析被跳过，
报告带 `refs_unchecked` warning；退码仍 0）/ `invalid`（结构不成立，退码 1）。
"""

from __future__ import annotations

import json
from typing import Any

from .. import refs
from ..refs import is_entity_ref, network_id_for_entity
from . import _substrate, model
from .errors import NetworkError, NetworkMissingError


def _counts(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    by_type = {node_type: 0 for node_type in model.NODE_TYPES}
    for node in nodes:
        if node["type"] in by_type:
            by_type[node["type"]] += 1
    by_rel = {rel: 0 for rel in model.EDGE_RELS}
    for edge in edges:
        if edge["rel"] in by_rel:
            by_rel[edge["rel"]] += 1
    return {"nodes": len(nodes), "edges": len(edges), "by_type": by_type, "by_rel": by_rel}


def _ref_warnings(entity: Any, nodes: list[dict[str, Any]]) -> list[str]:
    """悬空引用检查（warning 级：refs 可前向书写，且可指向网络之外的合法对象）。"""

    if entity.project_ref is None:
        return [f"[refs_unchecked] {entity.kind} 无所属项目，跳过 refs 解析（无法定位 Space/项目）"]
    try:
        space = entity.project_ref.space_ref
        wmodel, page_paths = _substrate.load_model(space)
        entity_rel = _substrate.rel_posix(space.root, entity.root)
    except NetworkError as exc:
        return [f"[refs_unchecked] Space 模型不可用，跳过 refs 解析：{exc}"]
    entity_pages = {
        page_id
        for page_id, path in page_paths.items()
        if path == entity_rel or path.startswith(entity_rel + "/")
    }
    page_ids = set(wmodel.pages)
    file_shas = {
        record.sha256
        for record in wmodel.files.values()
        if record.owner_page_id in entity_pages
    }
    known_entities: dict[str, set[str]] = {}
    for kind in refs.ENTITY_KINDS:
        ids = {
            path.name
            for path in refs.iter_entity_dirs(entity.project_ref.root, kind)
        }
        ids.add(entity.entity_id)
        known_entities[kind] = ids

    warnings: list[str] = []
    for index, node in enumerate(nodes):
        for ref_index, item in enumerate(node.get("refs") or []):
            kind, value = item.get("kind"), item.get("value")
            location = f"nodes[{index}]({node['node_id']}).refs[{ref_index}]"
            if kind == "page" and value not in page_ids:
                warnings.append(f"[ref_dangling] {location}: page {value!r} 不在 Space 的 Page 树中")
            elif kind in known_entities and value not in known_entities[kind]:
                warnings.append(
                    f"[ref_dangling] {location}: {kind} {value!r} 不在本项目实体列表中"
                )
            elif kind == "file" and value not in file_shas:
                warnings.append(
                    f"[ref_dangling] {location}: file sha256 {value!r} 不是本实体子树的 File"
                )
    return warnings


def lint_network(entity: Any) -> dict[str, Any]:
    """跑一次完整 lint，返回结构化报告（不抛异常；结构错误进 `errors`）。"""

    if not is_entity_ref(entity):
        raise NetworkError(f"entity 必须是实体引用（SessionRef/EntityRef）：{entity!r}")
    report: dict[str, Any] = {
        "kind": entity.kind,
        "session_id": entity.entity_id,
        "entity_id": entity.entity_id,
        "network_id": None,
        "network_path": str(entity.network_path),
        "status": "ok",
        "errors": [],
        "warnings": [],
        "infos": [],
        "counts": None,
        "contradictions": [],
        "open_contradiction_count": 0,
        "retracted_nodes": [],
    }
    try:
        text = model.read_network_text(entity)
    except NetworkMissingError as exc:
        report["status"] = "invalid"
        report["errors"].append(f"[network_missing] {exc}")
        return report
    except NetworkError as exc:  # pragma: no cover - 读失败极少见
        report["status"] = "invalid"
        report["errors"].append(f"[network_unreadable] {exc}")
        return report
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        report["status"] = "invalid"
        report["errors"].append(f"[network_bad_json] {entity.network_path} 不是合法 JSON：（{exc}）")
        return report

    issues = model.collect_issues(
        data,
        expected_session_id=entity.entity_id,
        expected_network_id=network_id_for_entity(entity.entity_id),
    )
    errors = [issue for issue in issues if issue.severity == model.SEVERITY_ERROR]
    report["errors"] = [f"[{issue.code}] {issue.path}: {issue.message}" for issue in errors]
    if isinstance(data, dict):
        report["network_id"] = data.get("network_id")
    if errors:
        report["status"] = "invalid"
        return report

    nodes = data["nodes"]
    edges = data["edges"]
    index = {node["node_id"]: node for node in nodes}
    report["counts"] = _counts(nodes, edges)

    retracted = [model.node_summary(node) for node in nodes if node.get("retracted")]
    report["retracted_nodes"] = retracted
    if retracted:
        report["infos"].append(
            f"[retracted_nodes] {len(retracted)} 个节点已撤回（保留历史，不物理删除）"
        )

    for edge in edges:
        for side in ("from", "to"):
            endpoint = index.get(edge[side])
            if endpoint is not None and endpoint.get("retracted"):
                report["warnings"].append(
                    f"[edge_touches_retracted] {edge['edge_id']} ({edge['rel']}) "
                    f"{side}={edge[side]}：端点已撤回，边保留为历史"
                )

    contradictions = []
    open_count = 0
    for edge in edges:
        if edge["rel"] != "contradiction":
            continue
        from_node = model.node_summary(index[edge["from"]])
        to_node = model.node_summary(index[edge["to"]])
        is_open = not from_node["retracted"] and not to_node["retracted"]
        open_count += 1 if is_open else 0
        contradictions.append(
            {
                "edge_id": edge["edge_id"],
                "note": edge.get("note"),
                "open": is_open,
                "from": from_node,
                "to": to_node,
            }
        )
    report["contradictions"] = contradictions
    report["open_contradiction_count"] = open_count
    if contradictions:
        report["infos"].append(
            f"[contradictions] {len(contradictions)} 条矛盾登记（开放 {open_count}）"
            "——开放矛盾是推理中的显式张力，不是错误"
        )
    if not nodes:
        report["infos"].append("[empty_network] 网络为空（尚无推理操作）")
    else:
        touched = {edge["from"] for edge in edges} | {edge["to"] for edge in edges}
        isolated_gaps = [
            node["node_id"]
            for node in nodes
            if node["type"] == "gap" and node["node_id"] not in touched
        ]
        if isolated_gaps:
            report["infos"].append(
                f"[isolated_gaps] {len(isolated_gaps)} 个 gap 节点无任何边"
                f"（{', '.join(isolated_gaps)}）——缺席也是信息：开放问题可能尚未被认领，"
                "也可能该连到品种/裁定上；显式列出便于人/agent 看到"
            )

    # P4.5 D（W6）：source 节点若用 v0 记录坐标当定位（v0_source_id/v0_path），
    # 提示改挂 refs.file；info 级，不告警不阻断。
    for node in nodes:
        if node.get("type") != "source":
            continue
        props = node.get("props") or {}
        coords = [
            key for key in ("v0_source_id", "v0_path") if props.get(key) not in (None, "", [], {})
        ]
        if not coords:
            continue
        report["infos"].append(
            f"[source_internal_coord] {node['node_id']}：props 含 {', '.join(coords)}"
            "（项目内记录坐标）；建议用 refs.file 指向受管文件，坐标仅作溯源注记"
        )

    ref_warnings = _ref_warnings(entity, nodes)
    report["warnings"].extend(ref_warnings)
    # P3-2：引用解析被跳过时不是「完全体检通过」——降为 degraded（退码不变，仍 0）
    report["status"] = (
        "degraded"
        if any(item.startswith("[refs_unchecked]") for item in ref_warnings)
        else "ok"
    )
    return report
