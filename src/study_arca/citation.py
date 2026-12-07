"""cite：把「引用归档版本」改为「引用某 commit 的节点集合」（version-chain M3-B）。

引用记录是**文本、进 git**（目标实体页的 `__files__/citations.json`）：

```json
{"schema":"sa.citations/1","entries":[
  {"schema":"sa.citation/1",
   "source_project":"p-20261207-demo",
   "commit":"<40 hex>",
   "text_tree_hash":"<64 hex>",
   "node_ids":["n-..."],
   "blobs":[{"sha256":"...","state":"present|folded|missing"}],
   "created_at":"<UTC ISO8601>"}
]}
```

`verify` 三态（§8.3）：

- `ok`：commit 可达、`text_tree_hash` 重算一致、无 missing blob；
- `drifted`：commit 可达但记录与重算不一致（记录被改 / 清单变化）；
- `broken`：commit 不可达，或存在 missing blob（`folded` 只标 `history-only`，不算 broken）。

节点文本仍通过 `network_ops.import_nodes` 进入目标网络（cite 的产品行为不变），
但来源坐标改钉 `commit`（`forked_from.commit`）。
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import commit_reader, refs
from arca_wiki.adapters.filesystem.layout import FILES_DIR
from .entity import _substrate
from .network import model as network_model
from .network import ops as network_ops
from .network.errors import NetworkError

CITATIONS_SCHEMA = "sa.citations/1"
RECORD_SCHEMA = "sa.citation/1"
VERIFY_SCHEMA = "sa.citation-verify/1"
CITATIONS_FILENAME = "citations.json"
CITATION_MEDIA_TYPE = "application/json"


class CitationError(RuntimeError):
    """cite 记录不可用 / commit 不可达 / 节点集合非法。"""


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def citations_path(entity: Any) -> Path:
    return entity.root / FILES_DIR / CITATIONS_FILENAME


def _page_id_for(space: refs.SpaceRef, entity_root: Path) -> str:
    _model, page_paths = _substrate.load_model(space)
    rel = _substrate.rel_posix(space.root, entity_root)
    for page_id, page_rel in page_paths.items():
        if page_rel == rel:
            return page_id
    raise CitationError(f"实体根页不在 Page 树中（落点 {rel!r}）：{entity_root}")


def load_records(entity: Any) -> list[dict[str, Any]]:
    path = citations_path(entity)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CitationError(f"引用记录不可读：{path}（{exc}）") from exc
    if not isinstance(data, dict) or data.get("schema") != CITATIONS_SCHEMA:
        raise CitationError(
            f"引用记录 schema 必须是 {CITATIONS_SCHEMA}：{path}"
        )
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise CitationError(f"引用记录 entries 必须是数组：{path}")
    return [item for item in entries if isinstance(item, dict)]


def _save_records(entity: Any, records: Iterable[dict[str, Any]]) -> None:
    payload = {
        "schema": CITATIONS_SCHEMA,
        "entries": list(records),
    }
    body = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    space = entity.project_ref.space_ref
    page_id = _page_id_for(space, entity.root)
    _substrate.put_file(
        space,
        page_id=page_id,
        filename=CITATIONS_FILENAME,
        payload=body,
        media_type=CITATION_MEDIA_TYPE,
    )


def _network_nodes_at_commit(
    root: Path, commit: str
) -> dict[str, dict[str, Any]]:
    """node_id → `{page, network_id, session_id, network, node}`（node_id 全局索引）。"""

    index: dict[str, dict[str, Any]] = {}
    for page_rel, network in commit_reader.iter_network_files(root, commit):
        network_id = network.get("network_id")
        session_id = network.get("session_id") or Path(page_rel).name
        for node in network.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            node_id = node.get("node_id")
            if not isinstance(node_id, str):
                continue
            if node_id in index:
                raise CitationError(
                    f"来源 commit 内 node_id 重复：{node_id!r}"
                    f"（{index[node_id]['page']} 与 {page_rel}）"
                )
            index[node_id] = {
                "page": page_rel,
                "network_id": network_id,
                "session_id": session_id,
                "network": network,
                "node": node,
            }
    return index


def _duplicates_in_target(
    target: Any,
    *,
    source_project: str,
    commit: str,
    requested: Sequence[str],
    index: dict[str, dict[str, Any]],
) -> list[str]:
    network = network_model.load_network(target)
    seen = {
        (
            str(source.get("project_id")),
            str(source.get("network_id")),
            str(source.get("session_id")),
            str(source.get("node_id")),
            str(source.get("commit")),
        )
        for source in (
            node.get("forked_from")
            for node in network.get("nodes") or []
            if isinstance(node, dict)
        )
        if isinstance(source, dict)
    }
    duplicates: list[str] = []
    for node_id in requested:
        info = index[node_id]
        key = (
            source_project,
            str(info["network_id"]),
            str(info["session_id"]),
            node_id,
            commit,
        )
        if key in seen:
            duplicates.append(node_id)
    return duplicates


def cite_from_commit(
    target: Any,
    project_ref: refs.ProjectRef,
    commit_spec: str,
    node_ids: Sequence[str] | None = None,
    *,
    forked_at: str | None = None,
) -> dict[str, Any]:
    """引用 `project@commit` 的节点集合：导入节点文本 + 写 citation 记录。"""

    root = Path(project_ref.root)
    resolved = commit_reader.resolve_commit(root, commit_spec)
    if resolved is None:
        raise CitationError(
            f"commit 不可达：{project_ref.project_id}@{commit_spec}"
        )
    available = _network_nodes_at_commit(root, resolved)
    if node_ids is None:
        requested = [
            node_id
            for node_id, info in available.items()
            if not info["node"].get("retracted")
        ]
        excluded_retracted = [
            node_id
            for node_id, info in available.items()
            if info["node"].get("retracted")
        ]
    else:
        requested = []
        for node_id in node_ids:
            if node_id not in available:
                raise CitationError(
                    f"commit 内没有节点 {node_id!r}："
                    f"可用 {sorted(available)[:8]}… 共 {len(available)} 个"
                )
            if node_id not in requested:
                requested.append(node_id)
        retracted = [nid for nid in requested if available[nid]["node"].get("retracted")]
        if retracted:
            raise CitationError(
                f"commit 内的节点已撤回（retracted）：{retracted}"
                "（撤回内容不向外传播，与 network fork 同口径）"
            )
        excluded_retracted = []
    if not requested:
        raise CitationError(
            f"commit 内没有可引用的节点：{project_ref.project_id}@{resolved}"
        )

    duplicates = _duplicates_in_target(
        target,
        source_project=project_ref.project_id,
        commit=resolved,
        requested=requested,
        index=available,
    )
    if duplicates:
        raise CitationError(
            f"目标网络已引用过该 commit 的这些节点：{duplicates}"
            f"（{project_ref.project_id}@{resolved[:12]}；同一 commit 同一节点只引用一次）"
        )

    index = {node_id: position for position, node_id in enumerate(requested)}
    nodes_payload: list[dict[str, Any]] = []
    for node_id in requested:
        info = available[node_id]
        node = info["node"]
        nodes_payload.append(
            {
                "type": node["type"],
                "label": node["label"],
                "props": node.get("props") or {},
                "refs": node.get("refs") or [],
                "created_at": node.get("created_at"),
                "forked_from": {
                    "project_id": project_ref.project_id,
                    "network_id": str(info["network_id"]),
                    "session_id": str(info["session_id"]),
                    "node_id": node_id,
                    "commit": resolved,
                },
            }
        )
    edges_payload: list[dict[str, Any]] = []
    skipped_edges = 0
    network = available[requested[0]]["network"]
    for edge in network.get("edges") or []:
        if edge.get("from") not in index or edge.get("to") not in index:
            skipped_edges += 1
            continue
        edges_payload.append(
            {
                "rel": edge["rel"],
                "from_index": index[edge["from"]],
                "to_index": index[edge["to"]],
                "note": edge.get("note"),
                "created_at": edge.get("created_at"),
            }
        )
    try:
        imported = network_ops.import_nodes(
            target, nodes=nodes_payload, edges=edges_payload, forked_at=forked_at
        )
    except NetworkError as exc:
        raise CitationError(f"节点导入失败：{exc}") from exc

    record = {
        "schema": RECORD_SCHEMA,
        "source_project": project_ref.project_id,
        "commit": resolved,
        "text_tree_hash": commit_reader.text_tree_hash(root, resolved),
        "node_ids": requested,
        "blobs": commit_reader.blobs_at(root, resolved),
        "created_at": _now(),
    }
    records = [
        item
        for item in load_records(target)
        if (
            item.get("source_project"),
            item.get("commit"),
            tuple(item.get("node_ids") or ()),
        )
        != (record["source_project"], record["commit"], tuple(record["node_ids"]))
    ]
    records.append(record)
    _save_records(target, records)

    return {
        "kind": getattr(target, "kind", "session"),
        "target_entity_id": target.entity_id,
        "source_project": project_ref.project_id,
        "commit": resolved,
        "text_tree_hash": record["text_tree_hash"],
        "node_ids": requested,
        "source_node_ids": requested,
        "excluded_retracted": excluded_retracted,
        "edges": len(imported.get("edges") or []),
        "skipped_edges": skipped_edges,
        "blobs": record["blobs"],
        "counts": imported.get("counts"),
        "citations_path": str(citations_path(target)),
    }


def _resolve_source_project(entity: Any, project_id: str) -> refs.ProjectRef:
    space = getattr(getattr(entity, "project_ref", None), "space_ref", None)
    return commit_reader.resolve_project(project_id, space=space)


def _legacy_project_record(entity: Any, project_id: str) -> bool:
    """解析失败的源项目是否只是「旧布局项目」（磁盘有旧 `record.json`）。

    只做定位，不做读取：`<space>/<project_id>/record.json` 存在即说明该项目是 1.4.0
    前的布局——它的 commit 与本次布局切换无关，应判 `unreadable` 而不是 `broken`。
    """

    if not isinstance(project_id, str) or not refs.PROJECT_ID_RE.match(project_id):
        return False
    space = getattr(getattr(entity, "project_ref", None), "space_ref", None)
    if space is None:
        return False
    return (space.root / project_id / "record.json").is_file()


def verify_entity(entity: Any) -> dict[str, Any]:
    """校验本实体的 citation 记录：`ok | drifted | unreadable | broken` + `upstream_ahead`。

    `unreadable` = 源 commit 属 1.4.0 前旧布局（`reason=legacy_layout`）——历史不可读，
    不判 broken、不尝试修复。源项目本身解析不到但磁盘有旧 `record.json` 时同样归入此类。
    """

    entries = load_records(entity)
    results: list[dict[str, Any]] = []
    overall = "ok"
    for record in entries:
        result = {
            "source_project": record.get("source_project"),
            "commit": record.get("commit"),
            "status": "ok",
            "reason": "",
            "upstream_ahead": None,
            "missing": [],
            "folded": [],
        }
        try:
            project = _resolve_source_project(entity, str(record.get("source_project")))
        except commit_reader.CommitReaderError as exc:
            if _legacy_project_record(entity, str(record.get("source_project") or "")):
                result.update(status="unreadable", reason="legacy_layout")
                results.append(result)
                if overall != "broken":
                    overall = "unreadable"
            else:
                result.update(status="broken", reason=f"project_unresolved: {exc}")
                results.append(result)
                overall = "broken"
            continue
        root = Path(project.root)
        resolved = commit_reader.resolve_commit(root, str(record.get("commit")))
        if resolved is None:
            result.update(status="broken", reason="commit_unreachable")
            results.append(result)
            overall = "broken" if overall != "broken" else overall
            continue
        if commit_reader.is_legacy_layout(root, resolved):
            result.update(status="unreadable", reason="legacy_layout")
            results.append(result)
            if overall != "broken":
                overall = "unreadable"
            continue
        recomputed_hash = commit_reader.text_tree_hash(root, resolved)
        recomputed_blobs = commit_reader.blobs_at(root, resolved)
        missing = [item["sha256"] for item in recomputed_blobs if item["state"] == "missing"]
        folded = [item["sha256"] for item in recomputed_blobs if item["state"] == "folded"]
        result["missing"] = missing
        result["folded"] = folded
        result["upstream_ahead"] = commit_reader.upstream_ahead(root, resolved)
        recorded_blobs = {
            str(item.get("sha256"))
            for item in record.get("blobs") or []
            if isinstance(item, dict)
        }
        recomputed_set = {item["sha256"] for item in recomputed_blobs}
        if missing:
            result.update(status="broken", reason="missing_blob")
        elif recomputed_hash != record.get("text_tree_hash") or recorded_blobs != recomputed_set:
            result.update(status="drifted", reason="text_tree_or_blob_set_changed")
        elif folded:
            result["reason"] = "history-only"
        if result["status"] == "broken":
            overall = "broken"
        elif result["status"] == "drifted" and overall == "ok":
            overall = "drifted"
        results.append(result)
    return {
        "schema": VERIFY_SCHEMA,
        "kind": getattr(entity, "kind", "session"),
        "entity_id": entity.entity_id,
        "status": overall,
        "entries": results,
    }


__all__ = [
    "CITATIONS_FILENAME",
    "CITATIONS_SCHEMA",
    "CitationError",
    "RECORD_SCHEMA",
    "VERIFY_SCHEMA",
    "cite_from_commit",
    "citations_path",
    "load_records",
    "verify_entity",
]
