"""推理网络 → 内联 SVG（view 门户 V2；V3 `sa view export --format svg` 复用）。

本模块只做**纯渲染**：输入一份网络字典（`arca.network/1` 的 `{"nodes": [...], "edges": [...]}`
形态，或门户自建的等价结构），输出一段可直接嵌进 HTML 的 `<svg>` 字符串。

设计口径（01 §6 裁定）：

- **零第三方依赖**：布局用简单分层（`basis` 反向 DAG 的结论在上、依据在下），不引 dagre 等；
- **`basis` 边分层**：`from`（结论）在 `to`（依据）上一行，纯 `basis` 链 A→B→C 的 y 单调递增；
- **`contradiction` 虚线 + 专属 class**（`edge contradiction`）；`basis` 为实线（`edge basis`）；
- **节点按类型着色**（`source/material/structured/session/dispute/gap` 各一色，未知灰）；
- **文本一律 `html.escape(quote=True)`**：`<`、`>`、`&`、`"`、`'` 全部转义，拼进属性/文本都安全，
  且输出仍是合法 XML（`xml.etree.fromstring` 可解析）；
- **未知环不崩**：`basis` 分层用有界松弛 + 上限截断，遇到环只是分层退化，不递归爆栈。

输出带 `xmlns="http://www.w3.org/2000/svg"` 单根元素；空网络也返回一份合法 SVG（含占位文字）。
"""

from __future__ import annotations

import html
from typing import Any, Mapping, Sequence

# 画布几何常量（单位 px）
NODE_W = 148
NODE_H = 42
COL_GAP = 28
ROW_GAP = 86
MARGIN = 24

#: 节点类型 → (填充色, 描边色)。未知类型走 `_UNKNOWN_COLORS`。
_TYPE_COLORS: dict[str, tuple[str, str]] = {
    "source": ("#e8f0f8", "#2f5d8a"),
    "material": ("#e6f5f0", "#2f7a67"),
    "structured": ("#f0ecf7", "#6f659e"),
    "session": ("#fdf0e6", "#c07a34"),
    "dispute": ("#fbe9e9", "#b23b3b"),
    "gap": ("#f3f4f6", "#6b7280"),
}
_UNKNOWN_COLORS = ("#f3f4f6", "#9ca3af")

_ESCAPE = lambda value: html.escape(str(value), quote=True)  # noqa: E731


def _node_id(node: Mapping[str, Any], index: int) -> str:
    value = node.get("node_id")
    return value if isinstance(value, str) and value else f"__node_{index}"


def _assign_levels(
    node_ids: Sequence[str], edges: Sequence[Mapping[str, Any]]
) -> dict[str, int]:
    """按 `basis` 边做有界分层：`from`（结论）在 `to`（依据）之上。

    纯 DAG 上收敛到最长路径分层；遇到未知环时松弛次数用节点数封顶、最终再截断到
    `[0, n-1]`，保证分层有限且渲染不崩（不追求环上的语义正确性）。
    """

    known = set(node_ids)
    level: dict[str, int] = {node_id: 0 for node_id in node_ids}
    basis_edges = [
        (edge.get("from"), edge.get("to"))
        for edge in edges
        if isinstance(edge, Mapping)
        and edge.get("rel") == "basis"
        and edge.get("from") in known
        and edge.get("to") in known
    ]
    count = max(1, len(node_ids))
    for _ in range(count):
        changed = False
        for source, target in basis_edges:
            candidate = level[source] + 1
            if candidate > level[target] and candidate <= count:
                level[target] = candidate
                changed = True
        if not changed:
            break
    ceiling = count - 1
    return {node_id: min(value, ceiling) for node_id, value in level.items()}


def _edge_class(rel: Any) -> str:
    return "edge contradiction" if rel == "contradiction" else "edge basis"


def render_network_svg(network: Mapping[str, Any] | None) -> str:
    """把网络渲染成内联 SVG 字符串（合法 XML，`xml.etree.fromstring` 可解析）。"""

    data = network or {}
    raw_nodes = [node for node in (data.get("nodes") or []) if isinstance(node, Mapping)]
    raw_edges = [edge for edge in (data.get("edges") or []) if isinstance(edge, Mapping)]

    node_ids = [_node_id(node, index) for index, node in enumerate(raw_nodes)]
    levels = _assign_levels(node_ids, raw_edges)

    # 按层级分桶；桶内按 (label, node_id) 稳定排序，保证重复渲染字节一致。
    rows: dict[int, list[tuple[str, Mapping[str, Any]]]] = {}
    for node_id, node in zip(node_ids, raw_nodes):
        rows.setdefault(levels.get(node_id, 0), []).append((node_id, node))
    for bucket in rows.values():
        bucket.sort(key=lambda item: (str(item[1].get("label", "")), item[0]))

    level_keys = sorted(rows)
    max_columns = max((len(bucket) for bucket in rows.values()), default=1)
    grid_w = max_columns * NODE_W + max(0, max_columns - 1) * COL_GAP
    width = MARGIN * 2 + grid_w
    height = MARGIN * 2 + max(1, len(level_keys)) * NODE_H + max(
        0, len(level_keys) - 1
    ) * ROW_GAP

    # 节点中心坐标（边用）；节点左上角（g translate 用）。
    centers: dict[str, tuple[float, float]] = {}
    transforms: dict[str, tuple[float, float]] = {}
    level_y: dict[int, float] = {}
    for row_index, level in enumerate(level_keys or [0]):
        top = MARGIN + row_index * (NODE_H + ROW_GAP)
        level_y[level] = top
        bucket = rows.get(level, [])
        row_w = len(bucket) * NODE_W + max(0, len(bucket) - 1) * COL_GAP
        start_x = MARGIN + (grid_w - row_w) / 2
        for column, (node_id, _node) in enumerate(bucket):
            left = start_x + column * (NODE_W + COL_GAP)
            transforms[node_id] = (left, top)
            centers[node_id] = (left + NODE_W / 2, top + NODE_H / 2)

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" class="network-svg" '
        f'width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
        f'aria-label="推理网络图">'
    )
    parts.append(
        "<defs>"
        '<marker id="basis-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M0,0 L10,5 L0,10 z" fill="#6b7280"></path>'
        "</marker>"
        "</defs>"
    )

    if not raw_nodes:
        parts.append(
            f'<text x="{width / 2:.0f}" y="{height / 2:.0f}" text-anchor="middle" '
            'class="network-empty" fill="#6b7280" font-size="14">（无网络节点）</text>'
        )
        parts.append("</svg>")
        return "".join(parts)

    # 先画边（在节点下方）。
    parts.append('<g class="edges">')
    for edge in raw_edges:
        source = edge.get("from")
        target = edge.get("to")
        if source not in centers or target not in centers:
            continue
        x1, y1 = centers[source]
        x2, y2 = centers[target]
        rel = edge.get("rel")
        class_name = _edge_class(rel)
        extra = ' stroke-dasharray="6 4"' if rel == "contradiction" else ""
        marker = ' marker-end="url(#basis-arrow)"' if rel == "basis" else ""
        stroke = "#6b7280" if rel == "contradiction" else "#94a3b8"
        parts.append(
            f'<line class="{class_name}" x1="{x1:.1f}" y1="{y1:.1f}" '
            f'x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" '
            f'stroke-width="1.5"{extra}{marker}></line>'
        )
    parts.append("</g>")

    # 再画节点。
    parts.append('<g class="nodes">')
    for node_id, node in zip(node_ids, raw_nodes):
        left, top = transforms[node_id]
        node_type = str(node.get("type", ""))
        fill, stroke = _TYPE_COLORS.get(node_type, _UNKNOWN_COLORS)
        label = _ESCAPE(node.get("label", ""))
        parts.append(
            f'<g class="node" data-node-id="{_ESCAPE(node_id)}" '
            f'data-node-type="{_ESCAPE(node_type)}" '
            f'transform="translate({left:.1f},{top:.1f})">'
            f'<rect width="{NODE_W}" height="{NODE_H}" rx="8" ry="8" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"></rect>'
            f'<text x="{NODE_W / 2:.0f}" y="{NODE_H / 2:.0f}" text-anchor="middle" '
            f'dominant-baseline="central" font-size="12.5" fill="#1f2937">{label}</text>'
            "</g>"
        )
    parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


__all__ = ["render_network_svg"]
