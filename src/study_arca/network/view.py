"""network 只读视图：摘要 / 依据链回溯 / 矛盾清单 / 缺口清单 / 节点覆盖。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.2。

**依据链回溯是反向 DAG 的直接用途**：边从结论指向依据（`from` = 结论、`to` = 依据），
从任一节点出发沿 `basis` 边走到底，得到「这条结论站得住哪些东西上」的全部路径
（多路汇流 = 多条路径，不是把依据揉成一条链）。视图不写任何东西。
"""

from __future__ import annotations

from typing import Any

from ..refs import SessionRef
from . import model
from .errors import NetworkOpError

#: 回溯路径上限（防止宽网络路径爆炸；命中即 `truncated=true`，不静默截断）
MAX_TRACE_PATHS = 200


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


def _open_contradictions(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> int:
    index = {node["node_id"]: node for node in nodes}
    count = 0
    for edge in edges:
        if edge["rel"] != "contradiction":
            continue
        if not index[edge["from"]].get("retracted") and not index[edge["to"]].get("retracted"):
            count += 1
    return count


def show_network(session: SessionRef) -> dict[str, Any]:
    """网络摘要：节点/边计数、按 type 分组、开放矛盾数、缺口与撤回数。"""

    network = model.load_network(session)
    nodes, edges = network["nodes"], network["edges"]
    counts = _counts(nodes, edges)
    return {
        "session_id": session.session_id,
        "network_id": network["network_id"],
        "path": str(session.network_path),
        "created_at": network["created_at"],
        "node_count": counts["nodes"],
        "edge_count": counts["edges"],
        "nodes_by_type": counts["by_type"],
        "edges_by_rel": counts["by_rel"],
        "gaps": counts["by_type"]["gap"],
        "retracted": sum(1 for node in nodes if node.get("retracted")),
        "open_contradictions": _open_contradictions(nodes, edges),
    }


def trace_network(
    session: SessionRef,
    node_id: str,
    *,
    max_paths: int = MAX_TRACE_PATHS,
) -> dict[str, Any]:
    """从某节点沿 `basis` 反向走到底，输出全部依据链（多路汇流 = 多条路径）。"""

    network = model.load_network(session)
    index = {node["node_id"]: node for node in network["nodes"]}
    if node_id not in index:
        raise NetworkOpError(f"节点不存在：{node_id}（网络 {network['network_id']}）")
    outgoing: dict[str, list[str]] = {}
    for edge in network["edges"]:
        if edge["rel"] == "basis":
            outgoing.setdefault(edge["from"], []).append(edge["to"])
    for targets in outgoing.values():
        targets.sort()

    chains: list[list[str]] = []
    truncated = False

    def walk(current: str, chain: list[str]) -> bool:
        """返回是否因达到上限而截断。"""

        nonlocal truncated
        targets = [target for target in outgoing.get(current, []) if target not in chain]
        if not targets:
            chains.append(list(chain))
            if len(chains) >= max_paths:
                truncated = True
                return True
            return False
        for target in targets:
            chain.append(target)
            if walk(target, chain):
                chain.pop()
                return True
            chain.pop()
        return False

    walk(node_id, [node_id])
    if not chains:  # pragma: no cover - walk 至少产出一条（叶子即链）
        chains = [[node_id]]
    return {
        "session_id": session.session_id,
        "network_id": network["network_id"],
        "node": model.node_summary(index[node_id]),
        "chains": [[model.node_summary(index[item]) for item in chain] for chain in chains],
        "chain_count": len(chains),
        "truncated": truncated,
    }


def contradictions_network(session: SessionRef) -> dict[str, Any]:
    """全部 `contradiction` 边 + 两端节点摘要（`open` 标注是否仍有张力）。"""

    network = model.load_network(session)
    index = {node["node_id"]: node for node in network["nodes"]}
    items = []
    for edge in network["edges"]:
        if edge["rel"] != "contradiction":
            continue
        from_node = model.node_summary(index[edge["from"]])
        to_node = model.node_summary(index[edge["to"]])
        items.append(
            {
                "edge_id": edge["edge_id"],
                "note": edge.get("note"),
                "open": not from_node["retracted"] and not to_node["retracted"],
                "from": from_node,
                "to": to_node,
            }
        )
    return {
        "session_id": session.session_id,
        "network_id": network["network_id"],
        "count": len(items),
        "open_count": sum(1 for item in items if item["open"]),
        "items": items,
    }


def gaps_network(session: SessionRef) -> dict[str, Any]:
    """全部 `gap` 节点 + 指向/来自它们的边（缺口清单）。"""

    network = model.load_network(session)
    index = {node["node_id"]: node for node in network["nodes"]}
    items = []
    for node in network["nodes"]:
        if node["type"] != "gap":
            continue
        edges = []
        for edge in network["edges"]:
            if edge["from"] == node["node_id"]:
                edges.append(
                    {
                        "edge_id": edge["edge_id"],
                        "rel": edge["rel"],
                        "direction": "from-gap",
                        "note": edge.get("note"),
                        "other": model.node_summary(index[edge["to"]]),
                    }
                )
            elif edge["to"] == node["node_id"]:
                edges.append(
                    {
                        "edge_id": edge["edge_id"],
                        "rel": edge["rel"],
                        "direction": "to-gap",
                        "note": edge.get("note"),
                        "other": model.node_summary(index[edge["from"]]),
                    }
                )
        items.append({"node": model.node_summary(node), "edges": edges})
    return {
        "session_id": session.session_id,
        "network_id": network["network_id"],
        "count": len(items),
        "items": items,
    }


def coverage_network(session: SessionRef) -> dict[str, Any]:
    """节点覆盖：全节点按 type 分组的节点摘要（基础/逻辑两类各自成组）。"""

    network = model.load_network(session)
    groups: dict[str, list[dict[str, Any]]] = {node_type: [] for node_type in model.NODE_TYPES}
    for node in network["nodes"]:
        groups.setdefault(node["type"], []).append(model.node_summary(node))
    return {
        "session_id": session.session_id,
        "network_id": network["network_id"],
        "node_count": len(network["nodes"]),
        "by_type": groups,
        "counts": {node_type: len(items) for node_type, items in groups.items()},
    }
