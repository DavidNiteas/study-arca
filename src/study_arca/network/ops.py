"""网络操作原语：init / add_node / link / retract / **fork**。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.2。

**一次推理操作 = 加一个节点或连一条边**（事件词表已消解）。本模块只做领域语义，
落盘一律走 :mod:`._substrate` 的受管写（PutFile + 全量物化），防 `file_hash_mismatch`。

口径（本批裁定，详见施工报告）：

- **显式创建**：`session new` 不自动建网络；`init_network` 显式创建空网络，其余原语
  在未初始化时以 :class:`NetworkMissingError` 拒绝（避免空文件漂移）；
- **撤回不删除**：`retract` 只置 `retracted=true` + `retracted_at`，节点与既有边保留
  （历史可追溯）；撤回节点**不可再作新连边端点**，既有入射/出射边由 lint 报 warning；
- **fork 复制单节点**：跨 session 只读对方 `files/network.json`，复制内容与 props，
  强制写 `forked_from`（源网络/源 session/源节点）+ `forked_at`，并保留原 `created_at`。
"""

from __future__ import annotations

import copy
import os
from typing import Any, Mapping, Sequence

from ..refs import SessionRef, network_id_for_session
from . import _substrate, model
from .errors import NetworkOpError


def _require_session(session: Any, field_name: str = "session") -> SessionRef:
    if not isinstance(session, SessionRef):
        raise NetworkOpError(f"{field_name} 必须是 SessionRef：{session!r}")
    return session


def _require_space(session: SessionRef):
    if session.project_ref is None:
        raise NetworkOpError(
            f"session 缺少所属项目，网络无落点可写：{session.session_id}（需 project_ref）"
        )
    return session.project_ref.space_ref


def _counts(network: Mapping[str, Any]) -> dict[str, int]:
    return {
        "nodes": len(network.get("nodes") or []),
        "edges": len(network.get("edges") or []),
    }


def _payload(session: SessionRef, network: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "network_id": network["network_id"],
        "path": str(session.network_path),
        "counts": _counts(network),
        **extra,
    }


def _save(session: SessionRef, network: Mapping[str, Any]) -> None:
    model.validate_network(
        network,
        expected_session_id=session.session_id,
        expected_network_id=network_id_for_session(session.session_id),
    )
    space = _require_space(session)
    _substrate.write_file(space, session.root, model.FILENAME, model.network_bytes(network))


def init_network(session: SessionRef, *, created_at: str | None = None) -> dict[str, Any]:
    """显式创建空网络（`files/network.json`）；已存在即拒绝（不静默覆盖）。"""

    session = _require_session(session)
    if session.network_path.exists():
        raise NetworkOpError(
            f"网络已存在：{session.network_path}（显式创建口径：不覆盖既有网络；"
            "要改内容请用 add_node/link/retract）"
        )
    network = model.new_network(session.session_id, created_at=created_at)
    _save(session, network)
    return _payload(session, network, created_at=network["created_at"])


def add_node(
    session: SessionRef,
    *,
    type: str,
    label: str,
    props: Mapping[str, Any] | None = None,
    refs: Sequence[Mapping[str, Any]] | None = None,
    node_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """往网络加一个节点（`type` ∈ 基础/逻辑两类；`props` 弹性区自由写入）。"""

    session = _require_session(session)
    network = model.load_network(session)
    existing = [node["node_id"] for node in network["nodes"]]
    if node_id is not None and node_id in existing:
        raise NetworkOpError(f"node_id 已存在：{node_id}")
    node = model.new_node(
        type=type,
        label=label,
        props=props,
        refs=refs,
        node_id=node_id or model.new_node_id(existing),
        created_at=created_at,
    )
    network["nodes"].append(node)
    _save(session, network)
    return _payload(session, network, node=node)


def link(
    session: SessionRef,
    *,
    rel: str,
    from_node: str,
    to_node: str,
    note: str | None = None,
    edge_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """连一条边（`from` = 结论、`to` = 依据；校验端点存在、非 self-loop、不成环）。"""

    session = _require_session(session)
    if rel not in model.EDGE_RELS:
        raise NetworkOpError(f"rel 必须是 {'/'.join(model.EDGE_RELS)} 之一：{rel!r}")
    network = model.load_network(session)
    nodes = {node["node_id"]: node for node in network["nodes"]}
    for field_name, endpoint in (("from", from_node), ("to", to_node)):
        if endpoint not in nodes:
            raise NetworkOpError(f"边端点不存在：{field_name}={endpoint!r}（先 add_node 或 fork）")
        if nodes[endpoint].get("retracted"):
            raise NetworkOpError(
                f"边端点 {endpoint!r} 已撤回（retracted）：撤回节点不接受新连边"
                "（历史边保留，由 lint 提示）"
            )
    if from_node == to_node:
        raise NetworkOpError(f"拒绝 self-loop：{from_node} → 自身")
    for edge in network["edges"]:
        if edge["rel"] == rel and edge["from"] == from_node and edge["to"] == to_node:
            raise NetworkOpError(
                f"同类边已存在：{edge['edge_id']}（{rel}: {from_node} → {to_node}）"
            )
    if rel == "basis":
        cycle = model.basis_path(network["edges"], to_node, from_node)
        if cycle is not None:
            raise NetworkOpError(
                "拒绝成环（反向 DAG 被破坏）：新增 "
                f"{from_node} → {to_node} 会闭合环 {' → '.join(cycle + [to_node])}"
            )
    existing = [edge["edge_id"] for edge in network["edges"]]
    if edge_id is not None and edge_id in existing:
        raise NetworkOpError(f"edge_id 已存在：{edge_id}")
    edge = model.new_edge(
        rel=rel,
        from_node=from_node,
        to_node=to_node,
        note=note,
        edge_id=edge_id or model.new_edge_id(existing),
        created_at=created_at,
    )
    network["edges"].append(edge)
    _save(session, network)
    return _payload(session, network, edge=edge)


def retract(
    session: SessionRef,
    node_id: str,
    *,
    retracted_at: str | None = None,
) -> dict[str, Any]:
    """撤回节点（不物理删除）：`retracted=true` + `retracted_at`，保留历史。"""

    session = _require_session(session)
    network = model.load_network(session)
    node = next((item for item in network["nodes"] if item["node_id"] == node_id), None)
    if node is None:
        raise NetworkOpError(f"节点不存在：{node_id}")
    if node.get("retracted"):
        raise NetworkOpError(
            f"节点已撤回：{node_id}（retracted_at={node.get('retracted_at')}）"
        )
    node["retracted"] = True
    node["retracted_at"] = retracted_at or model.now_iso()
    touching = [
        edge["edge_id"]
        for edge in network["edges"]
        if node_id in (edge["from"], edge["to"])
    ]
    _save(session, network)
    return _payload(
        session,
        network,
        node=node,
        touching_edges=touching,
    )


def _resolved_root(session: SessionRef) -> str:
    """session 的物理根（归一化比较用；解析失败退化为字符串路径）。"""

    try:
        return os.path.normcase(os.path.realpath(str(session.root)))
    except OSError:  # pragma: no cover - 极端路径错误
        return os.path.normcase(str(session.root))


def fork(
    target: SessionRef,
    source: SessionRef,
    node_id: str,
    *,
    forked_at: str | None = None,
) -> dict[str, Any]:
    """把源 session 网络里的一个节点复制进目标 session 网络（**只读源网络**）。

    - 复制 `type` / `label` / `props` / `refs`，保留原 `created_at`；
    - 强制写 `forked_from`（**source_project_id** + source_network_id + source_session_id
      + source_node_id）与 `forked_at`——跨 session 引用的唯一合法通道是 fork；
      `session_id` 只在项目内唯一（同一 Space 的两个项目可有同名 session），故来源
      坐标必须带 `project_id` 才能唯一定位（P2.3 终修 P2-1）；
    - 目标网络里生成全新 `node_id`（本地命名空间独立，来源靠 `forked_from`）；
    - 同 session 判重按**解析出的物理 root**（同根才拒），不按 session_id 字符串；
    - 已撤回的源节点拒绝复制（撤回内容不再向外传播）。
    """

    target = _require_session(target, "target")
    source = _require_session(source, "source")
    if _resolved_root(target) == _resolved_root(source):
        raise NetworkOpError(
            f"fork 的源与目标是同一个 session（同根 {source.root}）："
            f"{source.session_id}（同网络内请直接 add_node）"
        )
    if source.project_ref is None:
        raise NetworkOpError(
            f"源 session 缺少所属项目，无法确定 fork 来源项目坐标：{source.session_id}"
            "（forked_from.project_id 必需，跨项目引用要能唯一定位来源）"
        )
    source_project_id = source.project_ref.project_id
    source_network = model.load_network(source)
    source_node = next(
        (item for item in source_network["nodes"] if item["node_id"] == node_id), None
    )
    if source_node is None:
        raise NetworkOpError(
            f"源网络里没有节点 {node_id!r}：{source.network_path}"
        )
    if source_node.get("retracted"):
        raise NetworkOpError(
            f"源节点 {node_id!r} 已撤回（retracted）：撤回内容不向外传播（fork 拒绝）"
        )

    network = model.load_network(target)
    existing = [node["node_id"] for node in network["nodes"]]
    node = model.new_node(
        type=source_node["type"],
        label=source_node["label"],
        props=copy.deepcopy(dict(source_node["props"])),
        refs=copy.deepcopy([dict(item) for item in source_node["refs"]]),
        node_id=model.new_node_id(existing),
        created_at=source_node["created_at"],
        forked_from={
            "project_id": source_project_id,
            "network_id": source_network["network_id"],
            "session_id": source_network["session_id"],
            "node_id": source_node["node_id"],
        },
        forked_at=forked_at or model.now_iso(),
    )
    network["nodes"].append(node)
    _save(target, network)
    return _payload(
        target,
        network,
        node=node,
        source={
            "project_id": source_project_id,
            "session_id": source.session_id,
            "network_id": source_network["network_id"],
            "node_id": source_node["node_id"],
            "path": str(source.network_path),
        },
    )


def import_nodes(
    target: SessionRef,
    *,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]] = (),
    forked_at: str | None = None,
) -> dict[str, Any]:
    """把**外部冻结副本**（归档切片）一次性导入目标网络（P2.4 归档引用通道）。

    与 :func:`fork` 的分工：

    - `fork` 读的是**源 session 的当前网络**（活引用：源已撤回则拒绝）；
    - `import_nodes` 读的是调用方给的**冻结节点数据**（切片）：内容与来源坐标都由调用方
      给（`forked_from` 四字段 + 可选 `archive_version`），网络层只做结构合法性与一次
      落盘——「引哪个版本、要不要跟源」属归档层语义，不属网络层。

    `nodes[i]` 形如 `{type, label, props, refs, created_at, forked_from}`；
    `edges[j]` 形如 `{rel, from_index, to_index, note?}`，索引指向本次 `nodes`。
    整批**一次物化**（避免 N 次全量写，P2.3 初审 P3-6 写放大口径）。
    """

    target = _require_session(target, "target")
    network = model.load_network(target)
    existing = [node["node_id"] for node in network["nodes"]]
    created: list[dict[str, Any]] = []
    for payload in nodes:
        node = model.new_node(
            type=payload["type"],
            label=payload["label"],
            props=payload.get("props"),
            refs=payload.get("refs"),
            node_id=model.new_node_id(existing),
            created_at=payload.get("created_at"),
            forked_from=payload["forked_from"],
            forked_at=forked_at or model.now_iso(),
        )
        existing.append(node["node_id"])
        created.append(node)
    new_edges: list[dict[str, Any]] = []
    edge_ids = [edge["edge_id"] for edge in network["edges"]]
    for payload in edges:
        rel = payload["rel"]
        if rel not in model.EDGE_RELS:
            raise NetworkOpError(f"rel 必须是 {'/'.join(model.EDGE_RELS)} 之一：{rel!r}")
        try:
            from_node = created[int(payload["from_index"])]["node_id"]
            to_node = created[int(payload["to_index"])]["node_id"]
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise NetworkOpError(
                f"导入边的端点索引非法：{payload.get('from_index')!r} → "
                f"{payload.get('to_index')!r}（本次导入 {len(created)} 个节点）"
            ) from exc
        edge = model.new_edge(
            rel=rel,
            from_node=from_node,
            to_node=to_node,
            note=payload.get("note"),
            edge_id=model.new_edge_id(edge_ids),
            created_at=payload.get("created_at"),
        )
        edge_ids.append(edge["edge_id"])
        new_edges.append(edge)
    network["nodes"].extend(created)
    network["edges"].extend(new_edges)
    _save(target, network)
    return _payload(target, network, nodes=created, edges=new_edges)

