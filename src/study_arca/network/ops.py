"""网络操作原语：init / add_node / link / retract / **fork**。

**一次推理操作 = 加一个节点或连一条边**（事件词表已消解）。本模块只做领域语义，
落盘一律走 :mod:`._substrate` 的受管写（PutFile + 全量物化），防 `file_hash_mismatch`。

口径（本批裁定，详见施工报告）：

- **显式创建**：`session new` 不自动建网络；`init_network` 显式创建空网络，其余原语
  在未初始化时以 :class:`NetworkMissingError` 拒绝（避免空文件漂移）；
- **撤回不删除**：`retract` 只置 `retracted=true` + `retracted_at`，节点与既有边保留
  （历史可追溯）；撤回节点**不可再作新连边端点**，既有入射/出射边由 lint 报 warning；
- **fork 复制单节点**：跨 session 只读对方 `__files__/network.json`，复制内容与 props，
  强制写 `forked_from`（源网络/源 session/源节点）+ `forked_at`，并保留原 `created_at`。
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import commit_reader
from ..entity import _substrate as entity_substrate
from ..refs import is_entity_ref, network_id_for_entity
from ..refs import FILES_DIR, OBJECTS_DIR_NAME
from . import _substrate, model
from .errors import NetworkOpError


def _require_entity(entity: Any, field_name: str = "entity") -> Any:
    if not is_entity_ref(entity):
        raise NetworkOpError(f"{field_name} 必须是实体引用（SessionRef/EntityRef）：{entity!r}")
    return entity


_require_session = _require_entity


def _require_space(entity: Any):
    if entity.project_ref is None:
        raise NetworkOpError(
            f"{entity.kind} 缺少所属项目，网络无落点可写：{entity.entity_id}（需 project_ref）"
        )
    return entity.project_ref.space_ref


def _counts(network: Mapping[str, Any]) -> dict[str, int]:
    return {
        "nodes": len(network.get("nodes") or []),
        "edges": len(network.get("edges") or []),
    }


def _payload(entity: Any, network: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "kind": getattr(entity, "kind", "session"),
        "session_id": entity.entity_id,
        "entity_id": entity.entity_id,
        "network_id": network["network_id"],
        "path": str(entity.network_path),
        "counts": _counts(network),
        **extra,
    }


def _save(entity: Any, network: Mapping[str, Any]) -> None:
    model.validate_network(
        network,
        expected_session_id=entity.entity_id,
        expected_network_id=network_id_for_entity(entity.entity_id),
    )
    space = _require_space(entity)
    _substrate.write_file(space, entity.root, model.FILENAME, model.network_bytes(network))


def init_network(entity: Any, *, created_at: str | None = None) -> dict[str, Any]:
    """显式创建空网络（`__files__/network.json`）；已存在即拒绝（不静默覆盖）。"""

    entity = _require_entity(entity)
    if entity.network_path.exists():
        raise NetworkOpError(
            f"网络已存在：{entity.network_path}（显式创建口径：不覆盖既有网络；"
            "要改内容请用 add_node/link/retract）"
        )
    network = model.new_network(entity.entity_id, created_at=created_at)
    _save(entity, network)
    return _payload(entity, network, created_at=network["created_at"])


def add_node(
    entity: Any,
    *,
    type: str,
    label: str,
    props: Mapping[str, Any] | None = None,
    refs: Sequence[Mapping[str, Any]] | None = None,
    node_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """往网络加一个节点（`type` ∈ 基础/逻辑两类；`props` 弹性区自由写入）。"""

    entity = _require_entity(entity)
    network = model.load_network(entity)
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
    _save(entity, network)
    return _payload(entity, network, node=node)


def link(
    entity: Any,
    *,
    rel: str,
    from_node: str,
    to_node: str,
    note: str | None = None,
    edge_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """连一条边（`from` = 结论、`to` = 依据；校验端点存在、非 self-loop、不成环）。"""

    entity = _require_entity(entity)
    if rel not in model.EDGE_RELS:
        raise NetworkOpError(f"rel 必须是 {'/'.join(model.EDGE_RELS)} 之一：{rel!r}")
    network = model.load_network(entity)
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
    _save(entity, network)
    return _payload(entity, network, edge=edge)


def retract(
    entity: Any,
    node_id: str,
    *,
    retracted_at: str | None = None,
) -> dict[str, Any]:
    """撤回节点（不物理删除）：`retracted=true` + `retracted_at`，保留历史。"""

    entity = _require_entity(entity)
    network = model.load_network(entity)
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
    _save(entity, network)
    return _payload(
        entity,
        network,
        node=node,
        touching_edges=touching,
    )


def _resolved_root(entity: Any) -> str:
    """实体的物理根（归一化比较用；解析失败退化为字符串路径）。"""

    try:
        return os.path.normcase(os.path.realpath(str(entity.root)))
    except OSError:
        return os.path.normcase(str(entity.root))


def _light_model(entity: Any):
    model, page_paths, errors, _notices = _substrate.load_model_lenient(
        _require_space(entity), verify_files=False
    )
    if model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:3])
        raise NetworkOpError(f"Space 物理树不可用：{detail}")
    return model, page_paths


def _target_page_id(entity: Any) -> str:
    space = _require_space(entity)
    _model, page_paths = _light_model(entity)
    rel = _substrate.rel_posix(space.root, entity.root)
    for page_id, page_rel in page_paths.items():
        if page_rel == rel:
            return page_id
    raise NetworkOpError(f"目标实体根页不在 Page 树中（落点 {rel!r}）")


def _source_entries(
    source_root: Path, commit: str
) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for item in commit_reader.object_entries(source_root, commit):
        entries.setdefault(str(item["sha256"]), item)
    return entries


def _unique_filename(entity: Any, filename: str, sha256: str) -> str:
    """目标页已有同名但不同内容的 File 时，加短摘要后缀避免覆盖。"""

    space = _require_space(entity)
    page_id = _target_page_id(entity)
    _model, _page_paths = _light_model(entity)
    records = [
        record
        for record in _model.files.values()
        if record.owner_page_id == page_id and record.filename == filename
    ]
    if not records or all(record.sha256 == sha256 for record in records):
        return filename
    path = Path(filename)
    return f"{path.stem}-{sha256[:8]}{path.suffix}"


def _create_node_ref_files(
    target: Any,
    source: Any,
    source_node: Mapping[str, Any],
    *,
    commit: str | None,
    deepcopy: bool,
) -> list[dict[str, Any]]:
    """把节点携带的 file refs 落成目标 Page 的 FileRecord（ref 或 deepcopy 字节）。"""

    refs = [
        item
        for item in source_node.get("refs") or []
        if isinstance(item, Mapping) and item.get("kind") == "file"
    ]
    if not refs:
        return []
    source_root = Path(source.project_ref.root) if source.project_ref else None
    if source_root is None:
        raise NetworkOpError(
            f"源 {source.kind} 缺少所属项目，无法定位上游对象：{source.entity_id}"
        )
    resolved = commit or commit_reader.head_commit(source_root)
    if resolved is None:
        raise NetworkOpError(
            f"源项目没有可达 commit，无法登记引用坐标：{source_root}"
        )
    entries = _source_entries(source_root, resolved)
    space = _require_space(target)
    page_id = _target_page_id(target)
    created: list[dict[str, Any]] = []
    for item in refs:
        sha256 = str(item.get("value") or "")
        entry = entries.get(sha256)
        if entry is None:
            raise NetworkOpError(
                f"源节点 {source_node['node_id']!r} 的 file ref 在源项目 @{resolved[:12]} "
                f"的 manifest 中找不到：{sha256[:12]}…"
            )
        filename = _unique_filename(target, Path(str(entry.get("path") or "file")).name, sha256)
        size = int(entry.get("size") or 0)
        media_type = str(entry.get("media_type") or "application/octet-stream")
        if deepcopy:
            object_path = (
                source_root
                / str(entry.get("page") or "")
                / FILES_DIR
                / OBJECTS_DIR_NAME
                / sha256[:2]
                / sha256[2:4]
                / sha256
            )
            try:
                payload = object_path.read_bytes()
            except OSError as exc:
                raise NetworkOpError(
                    f"--deepcopy 读取上游对象失败：{object_path}（{exc}）"
                ) from exc
            result = entity_substrate.put_file(
                space,
                page_id=page_id,
                filename=filename,
                payload=payload,
                media_type=media_type,
                clear_ref=True,
            )
            created.append(
                {
                    "sha256": sha256,
                    "file_id": result["file_id"],
                    "filename": filename,
                    "mode": "deepcopy",
                }
            )
        else:
            result = entity_substrate.put_ref_file(
                space,
                page_id=page_id,
                filename=filename,
                sha256=sha256,
                size=size,
                media_type=media_type,
                ref={
                    "project": source.project_ref.project_id,
                    "page": str(entry.get("page") or ""),
                    "sha256": sha256,
                    "commit": resolved,
                },
            )
            created.append(
                {
                    "sha256": sha256,
                    "file_id": result["file_id"],
                    "filename": filename,
                    "mode": "ref",
                }
            )
    return created


def fork(
    target: Any,
    source: Any,
    node_id: str,
    *,
    forked_at: str | None = None,
    deepcopy: bool = False,
    commit: str | None = None,
) -> dict[str, Any]:
    """把源网络里的一个节点复制进目标网络（**只读源网络**）。

        - 复制 `type` / `label` / `props` / `refs`，保留原 `created_at`；
        - 强制写 `forked_from`（**source_project_id** + source_network_id + source_session_id
          + source_node_id）与 `forked_at`——跨实体引用的唯一合法通道是 fork；
          `session_id`（宿主实体 id）只在项目内唯一（同一 Space 的两个项目可有同名实体），
          故来源坐标必须带 `project_id` 才能唯一定位；
        - 目标网络里生成全新 `node_id`（本地命名空间独立，来源靠 `forked_from`）；
        - 同实体判重按**解析出的物理 root**（同根才拒），不按 id 字符串；
        - 已撤回的源节点拒绝复制（撤回内容不再向外传播）。
    """

    target = _require_entity(target, "target")
    source = _require_entity(source, "source")
    if _resolved_root(target) == _resolved_root(source):
        same_label = "session" if getattr(source, "kind", "session") == "session" else source.kind
        raise NetworkOpError(
            f"fork 的源与目标是同一个 {same_label}（同根 {source.root}）："
            f"{source.entity_id}（同网络内请直接 add_node）"
        )
    if source.project_ref is None:
        raise NetworkOpError(
            f"源 {source.kind} 缺少所属项目，无法确定 fork 来源项目坐标：{source.entity_id}"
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

    source_root = Path(source.project_ref.root) if source.project_ref else None
    resolved_commit = commit or (
        commit_reader.head_commit(source_root) if source_root is not None else None
    )
    ref_files = _create_node_ref_files(
        target,
        source,
        source_node,
        commit=resolved_commit,
        deepcopy=deepcopy,
    )

    network = model.load_network(target)
    existing = [node["node_id"] for node in network["nodes"]]
    forked_from = {
        "project_id": source_project_id,
        "network_id": source_network["network_id"],
        "session_id": source_network["session_id"],
        "node_id": source_node["node_id"],
    }
    if resolved_commit and (ref_files or commit):
        forked_from["commit"] = resolved_commit
    node = model.new_node(
        type=source_node["type"],
        label=source_node["label"],
        props=copy.deepcopy(dict(source_node["props"])),
        refs=copy.deepcopy([dict(item) for item in source_node["refs"]]),
        node_id=model.new_node_id(existing),
        created_at=source_node["created_at"],
        forked_from=forked_from,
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
            "kind": source.kind,
            "session_id": source.entity_id,
            "entity_id": source.entity_id,
            "network_id": source_network["network_id"],
            "node_id": source_node["node_id"],
            "commit": resolved_commit,
            "path": str(source.network_path),
        },
        blobs=ref_files,
        deepcopy=deepcopy,
    )


def import_nodes(
    target: Any,
    *,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]] = (),
    forked_at: str | None = None,
) -> dict[str, Any]:
    """把**外部冻结副本**（归档切片）一次性导入目标网络。

        与 :func:`fork` 的分工：

        - `fork` 读的是**源 session 的当前网络**（活引用：源已撤回则拒绝）；
        - `import_nodes` 读的是调用方给的**冻结节点数据**（commit 引用）：内容与来源坐标
          都由调用方给（`forked_from` 四字段 + 可选 `commit`），网络层只做结构合法性与一次
          落盘——「引哪个 commit、要不要跟源」属引用层语义，不属网络层。

        `nodes[i]` 形如 `{type, label, props, refs, created_at, forked_from}`；
        `edges[j]` 形如 `{rel, from_index, to_index, note?}`，索引指向本次 `nodes`。
        整批**一次物化**。
    """

    target = _require_entity(target, "target")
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
