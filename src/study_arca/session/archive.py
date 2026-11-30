"""归档（`arca.archive/1`）：**发布切片**（不可变版本链）+ **引用**（cite → fork）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.1（归档语义）+
`02-施工路线图.md` P2.4。

三条不变量（本模块的存在理由）：

1. **切片是冻结副本，不是活引用**：`archive/vN.json` 记录发布时刻的结论状态
   （节点/边的深拷贝 + 子树快照 id）。引用者拿切片 fork —— **不追源网络后续变化**；
2. **发布者/引用者解耦**（§2.9.1）：发布者只负责发新版本（每次 `vN+1`，历史全留），
   引用者引用**具体版本**（:class:`study_arca.refs.ArchiveRef`），自行决定是否更新。
   源发 `vN+1` 对已 fork 的内容**没有**通知、没有同步、没有任何副作用；
3. **不可变**：同版本二次写被拒（P1.10 R2 条件写 `MATCH_ABSENT`）；切片也不会被
   全量物化删改（它不是受管 File，见 :func:`study_arca.session._substrate.write_immutable`）。

切片落点：`<session>/files/archive/vN.json`。为什么不在 Page 目录里再开一个可见的
`archive/` 子目录：承载层把每个可见子目录都当 Page 扫（缺 `page.json` 即
`missing_page_meta`，整棵 Space 不可用），而 `files/` 下的子目录被扫描显式跳过——
这是承载层给归档留的位置（`fsops.write_guarded` 的 `MATCH_ABSENT` 文档就写着
「归档切片的只创建一次语义」）。

口径（本批自定，施工报告 §2 逐条给理由）：

- **允许重复发布**：归档是「这些内容可以拿去用」的声明，不是生命周期终点；每次发布
  产生新版本（`vN+1`），卡 `archive.current` 前移、`versions` 全留；
- **网络缺失允许发布**：网络是可选的推理层（P2.3 显式 `init`），正文与子树快照本身
  就是交付面；切片如实记 `network.id = null`，`citation` 时自然没有可 cite 的节点；
- **lifecycle 置位**：整归档（`parts=None`）时写 `archived_at`（首次），部分归档
  **不动** lifecycle —— 「结论可以用了」不等于「整个 session 归档了」。
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from typing import Any, Mapping, Sequence

from .. import refs
from ..refs import ArchiveRef, SessionRef, network_id_for_session
from ..network import model as network_model
from ..network import ops as network_ops
from ..network.errors import NetworkError
from . import _substrate, card as card_mod, lifecycle
from .errors import ArchiveConflict, ArchiveError

#: 切片 schema（与 `refs.ARCHIVE_SCHEMA` 同一事实源）
SCHEMA = refs.ARCHIVE_SCHEMA

#: 切片顶层字段（白名单；全部必填）
SLICE_KEYS = frozenset(
    {
        "schema",
        "session_id",
        "version",
        "created_at",
        "note",
        "origin",
        "template",
        "parts",
        "selection",
        "network",
        "nodes",
        "edges",
        "snapshot_id",
        "snapshot_scope",
        "snapshot_semantic_hash",
    }
)
_ORIGIN_KEYS = frozenset({"project_id", "space_id"})
_TEMPLATE_KEYS = frozenset({"id", "version", "sha256"})
_PART_ENTRY_KEYS = frozenset({"part", "page_id", "section"})
_SELECTION_KEYS = frozenset({"parts", "node_count", "edge_count", "closure_node_ids"})
_NETWORK_KEYS = frozenset({"id", "present"})

#: 快照 id 形态（`snap_<document_digest 前 16>`，见 wiki `SnapshotDocument.snap_id`）
_SNAP_ID_RE = re.compile(r"^snap_[0-9a-f]{8,64}$")
#: 模板文件内容摘要形态（64 位小写 hex）
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_timestamp(value: Any) -> bool:
    from datetime import datetime

    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _require_session(value: Any, field_name: str = "session") -> SessionRef:
    if not isinstance(value, SessionRef):
        raise ArchiveError(f"{field_name} 必须是 SessionRef：{value!r}")
    return value


def _slice_bytes(payload: Mapping[str, Any]) -> bytes:
    """切片落盘字节（UTF-8、缩进 2、尾随换行、拒 NaN——与 network.json 同口径）。"""

    validate_slice(payload)
    try:
        text = json.dumps(dict(payload), ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as exc:  # pragma: no cover - 校验已拒非 JSON 值
        raise ArchiveError(f"切片无法序列化为 JSON：{exc}") from exc
    return (text + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# 切片校验
# ---------------------------------------------------------------------------


def _check_structure(data: Any) -> None:
    if not isinstance(data, Mapping):
        raise ArchiveError(f"归档切片必须是 JSON 对象：{data!r}")
    unknown = set(data) - SLICE_KEYS
    if unknown:
        raise ArchiveError(f"归档切片含未知字段：{sorted(unknown)}（白名单见 SLICE_KEYS）")
    missing = SLICE_KEYS - set(data)
    if missing:
        raise ArchiveError(f"归档切片缺字段：{sorted(missing)}")
    if data.get("schema") != SCHEMA:
        raise ArchiveError(f"切片 schema 必须是 {SCHEMA}：{data.get('schema')!r}")
    if not isinstance(data.get("session_id"), str) or not refs.SESSION_ID_RE.match(
        data["session_id"]
    ):
        raise ArchiveError(f"切片 session_id 形态非法：{data.get('session_id')!r}")
    if not isinstance(data.get("version"), str) or not refs.ARCHIVE_VERSION_RE.match(
        data["version"]
    ):
        raise ArchiveError(f"切片 version 形态非法：{data.get('version')!r}（应为 v1、v2…）")
    if not _is_timestamp(data.get("created_at")):
        raise ArchiveError(f"切片 created_at 必须是 ISO 时间戳：{data.get('created_at')!r}")
    note = data.get("note")
    if note is not None and not isinstance(note, str):
        raise ArchiveError(f"切片 note 必须是字符串或 null：{note!r}")

    origin = data.get("origin")
    if not isinstance(origin, Mapping) or set(origin) != _ORIGIN_KEYS:
        raise ArchiveError(f"切片 origin 必须是对象 {sorted(_ORIGIN_KEYS)}：{origin!r}")
    if not isinstance(origin["project_id"], str) or not refs.PROJECT_ID_RE.match(
        origin["project_id"]
    ):
        raise ArchiveError(f"切片 origin.project_id 形态非法：{origin['project_id']!r}")
    if not isinstance(origin["space_id"], str) or not origin["space_id"].strip():
        raise ArchiveError(f"切片 origin.space_id 必须是非空字符串：{origin['space_id']!r}")

    template = data.get("template")
    if not isinstance(template, Mapping) or set(template) != _TEMPLATE_KEYS:
        raise ArchiveError(f"切片 template 必须是对象 {sorted(_TEMPLATE_KEYS)}：{template!r}")
    if not isinstance(template["id"], str) or not refs.TEMPLATE_ID_RE.match(template["id"]):
        raise ArchiveError(f"切片 template.id 形态非法：{template['id']!r}")
    if not isinstance(template["version"], str) or not template["version"].strip():
        raise ArchiveError(f"切片 template.version 必须是非空字符串：{template['version']!r}")
    sha = template["sha256"]
    if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.match(sha)):
        raise ArchiveError(f"切片 template.sha256 必须是 64 位 hex 或 null：{sha!r}")

    parts = data.get("parts")
    if not isinstance(parts, list):
        raise ArchiveError(f"切片 parts 必须是数组：{parts!r}")
    for entry in parts:
        if not isinstance(entry, Mapping) or set(entry) != _PART_ENTRY_KEYS:
            raise ArchiveError(
                f"切片 parts 元素必须是对象 {sorted(_PART_ENTRY_KEYS)}：{entry!r}"
            )
        if not isinstance(entry["part"], str) or not card_mod.PART_RE.match(entry["part"]):
            raise ArchiveError(f"切片 parts.part 形态非法：{entry['part']!r}")
        if not isinstance(entry["page_id"], str) or not entry["page_id"].strip():
            raise ArchiveError(f"切片 parts.page_id 必须是非空字符串：{entry['page_id']!r}")
        if entry["section"] is not None and not isinstance(entry["section"], str):
            raise ArchiveError(f"切片 parts.section 必须是字符串或 null：{entry['section']!r}")

    selection = data.get("selection")
    if not isinstance(selection, Mapping) or set(selection) != _SELECTION_KEYS:
        raise ArchiveError(
            f"切片 selection 必须是对象 {sorted(_SELECTION_KEYS)}：{selection!r}"
        )
    selected = selection["parts"]
    if selected is not None:
        if not isinstance(selected, list):
            raise ArchiveError(f"切片 selection.parts 必须是 null 或数组：{selected!r}")
        for part in selected:
            if not isinstance(part, str) or not card_mod.PART_RE.match(part):
                raise ArchiveError(f"切片 selection.parts 含非法 part 名：{part!r}")
    for key in ("node_count", "edge_count"):
        count = selection[key]
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ArchiveError(f"切片 selection.{key} 必须是非负整数：{count!r}")
    closure = selection["closure_node_ids"]
    if not isinstance(closure, list) or any(not isinstance(item, str) for item in closure):
        raise ArchiveError(f"切片 selection.closure_node_ids 必须是字符串数组：{closure!r}")

    network = data.get("network")
    if not isinstance(network, Mapping) or set(network) != _NETWORK_KEYS:
        raise ArchiveError(f"切片 network 必须是对象 {sorted(_NETWORK_KEYS)}：{network!r}")
    if not isinstance(network["present"], bool):
        raise ArchiveError(f"切片 network.present 必须是布尔值：{network['present']!r}")
    net_id = network["id"]
    if net_id is not None and (
        not isinstance(net_id, str) or not refs.NETWORK_ID_RE.match(net_id)
    ):
        raise ArchiveError(f"切片 network.id 必须是 network_id 或 null：{net_id!r}")

    for key in ("snapshot_id", "snapshot_scope", "snapshot_semantic_hash"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ArchiveError(f"切片 {key} 必须是非空字符串：{data.get(key)!r}")
    if not _SNAP_ID_RE.match(data["snapshot_id"]):
        raise ArchiveError(f"切片 snapshot_id 形态非法：{data['snapshot_id']!r}")
    if not data["snapshot_scope"].startswith("subtree:"):
        raise ArchiveError(
            f"切片 snapshot_scope 必须是子树快照 scope（subtree:<page_id>）："
            f"{data['snapshot_scope']!r}"
        )


def validate_slice(data: Any) -> None:
    """校验一份归档切片（字段 + 网络快照的结构不变量）。

    网络部分复用 :func:`study_arca.network.model.collect_issues`——切片里的节点/边必须
    仍是**合法的推理网络**（无悬空端点、basis 无环、session 节点带引用），否则消费方
    fork 出来的东西会立刻坏掉。
    """

    _check_structure(data)
    session_id = data["session_id"]
    network = {
        "schema": network_model.SCHEMA,
        "network_id": data["network"]["id"] or network_id_for_session(session_id),
        "session_id": session_id,
        "nodes": data["nodes"],
        "edges": data["edges"],
        "created_at": data["created_at"],
    }
    issues = network_model.collect_issues(
        network,
        expected_session_id=session_id,
        expected_network_id=network_id_for_session(session_id),
    )
    errors = [issue for issue in issues if issue.severity == network_model.SEVERITY_ERROR]
    if errors:
        lines = [f"- [{issue.code}] {issue.path}: {issue.message}" for issue in errors]
        raise ArchiveError("归档切片的网络快照结构不合法：\n" + "\n".join(lines))
    if data["selection"]["node_count"] != len(data["nodes"]):
        raise ArchiveError(
            "切片 selection.node_count 与实际 nodes 数量不一致："
            f"{data['selection']['node_count']} != {len(data['nodes'])}"
        )
    if data["selection"]["edge_count"] != len(data["edges"]):
        raise ArchiveError(
            "切片 selection.edge_count 与实际 edges 数量不一致："
            f"{data['selection']['edge_count']} != {len(data['edges'])}"
        )


# ---------------------------------------------------------------------------
# 读切片
# ---------------------------------------------------------------------------


def read_slice(session: SessionRef, version: str) -> dict[str, Any]:
    """读并校验某版本的切片（只读；不存在即 :class:`ArchiveError`）。"""

    session = _require_session(session)
    path = session.archive_slice_path(version)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ArchiveError(
            f"归档切片不存在：{path}（先 `sa session archive` 发布，或用 `sa session versions` 看版本链）"
        ) from exc
    except OSError as exc:
        raise ArchiveError(f"归档切片不可读：{path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ArchiveError(f"归档切片不是合法 JSON：{path}（{exc}）") from exc
    validate_slice(data)
    if data["session_id"] != session.session_id:
        raise ArchiveError(
            f"切片声明的 session_id={data['session_id']!r} 与所在 session="
            f"{session.session_id!r} 不一致：{path}"
            "（切片只属它的发布者；搬动/复制切片会污染 forked_from 的来源坐标）"
        )
    return dict(data)


def list_slice_versions(session: SessionRef) -> list[str]:
    """磁盘上实际存在的切片版本（按版本号升序）。"""

    session = _require_session(session)
    directory = session.archive_dir
    if not directory.is_dir():
        return []
    found = [
        path.stem
        for path in directory.glob("v*.json")
        if refs.ARCHIVE_VERSION_RE.match(path.stem)
    ]
    return sorted(set(found), key=refs.archive_version_number)


# ---------------------------------------------------------------------------
# 发布（publish）
# ---------------------------------------------------------------------------


def _normalize_parts(card: Mapping[str, Any], parts: Sequence[str] | None) -> list[str] | None:
    """`--part` 归一：`None` = 整归档；否则去重保序并校验是卡里存在的 part。"""

    if parts is None:
        return None
    requested: list[str] = []
    for part in parts:
        if not isinstance(part, str) or not card_mod.PART_RE.match(part):
            raise ArchiveError(f"part 名形态非法：{part!r}")
        if part not in card["parts"]:
            raise ArchiveError(
                f"session {card['session_id']} 没有 part {part!r}"
                f"（卡的 parts：{sorted(card['parts'])}）"
            )
        if part not in requested:
            requested.append(part)
    if not requested:
        raise ArchiveError("部分归档至少要给一个 --part（整归档请省略 --part）")
    return requested


def _node_belongs(
    node: Mapping[str, Any], selected: Sequence[str], part_page_ids: set[str]
) -> bool:
    """节点归属判定（部分归档用）：`props.part` 显式优先，退回 `refs` 指向该 part 页面。"""

    props = node.get("props") or {}
    part = props.get("part") if isinstance(props, Mapping) else None
    if isinstance(part, str) and part in selected:
        return True
    for entry in node.get("refs") or []:
        if not isinstance(entry, Mapping):
            continue
        if entry.get("kind") == "page" and entry.get("value") in part_page_ids:
            return True
    return False


def _select(
    network: Mapping[str, Any] | None,
    card: Mapping[str, Any],
    selected_parts: Sequence[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """切片内容选择：整归档 = 全网络；部分归档 = 归属节点 + **依据闭包**（basis 下行）。

    依据闭包的作用：不补齐依据节点的话，`basis` 边会指向切片外的节点（悬空），
    消费方拿到的「结论」就没有可核查的依据链。闭包节点 id 单列在
    `selection.closure_node_ids` 里，如实说明哪些是「为了依据链带进来的」。
    """

    if network is None:
        return [], [], []
    if selected_parts is None:
        return (
            [copy.deepcopy(node) for node in network["nodes"]],
            [copy.deepcopy(edge) for edge in network["edges"]],
            [],
        )
    part_page_ids = {
        card["parts"][part]["page_id"] for part in selected_parts if part in card["parts"]
    }
    direct = {
        node["node_id"]
        for node in network["nodes"]
        if _node_belongs(node, selected_parts, part_page_ids)
    }
    keep = set(direct)
    stack = list(direct)
    while stack:
        current = stack.pop()
        for edge in network["edges"]:
            if edge["rel"] != "basis" or edge["from"] != current:
                continue
            if edge["to"] not in keep:
                keep.add(edge["to"])
                stack.append(edge["to"])
    nodes = [copy.deepcopy(node) for node in network["nodes"] if node["node_id"] in keep]
    edges = [
        copy.deepcopy(edge)
        for edge in network["edges"]
        if edge["from"] in keep and edge["to"] in keep
    ]
    closure = [node["node_id"] for node in nodes if node["node_id"] not in direct]
    return nodes, edges, closure


def _load_network_or_none(session: SessionRef) -> dict[str, Any] | None:
    if not session.network_path.exists():
        return None
    return network_model.load_network(session)


def publish(
    session: SessionRef,
    *,
    parts: Sequence[str] | None = None,
    note: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """发布一个归档版本：切片（不可变）+ 子树快照 + 卡索引更新。

    写入顺序（失败时的可见后果写在报告里）：① 打子树快照（账本追加）→ ② 写切片
    （`MATCH_ABSENT`，不可变）→ ③ 更新卡（受管写）。切片里必须含快照 id，所以快照只能
    先打；卡索引最后写，保证「卡说有的版本，切片一定已在盘上」。
    """

    session = _require_session(session)
    if session.project_ref is None:
        raise ArchiveError(
            f"session 缺少所属项目，归档无落点可写：{session.session_id}（需 project_ref）"
        )
    space = session.project_ref.space_ref
    card = card_mod.load_card(session)
    selected_parts = _normalize_parts(card, parts)
    version = card_mod.next_archive_version(card)
    slice_path = session.archive_slice_path(version)
    if slice_path.exists():
        raise ArchiveConflict(
            f"切片文件已存在但卡索引没有 {version}：{slice_path}"
            "（切片不可变；这是卡/磁盘不一致，请人工核对后处理，不要覆盖历史版本）"
        )

    network = _load_network_or_none(session)
    nodes, edges, closure = _select(network, card, selected_parts)
    if selected_parts is not None and network is not None and not nodes:
        # P3-3：与「网络缺失的合法空切片」区分——这是「网络在、但选中 part 没有节点」，
        # 切片仍会发布（正文快照是交付面），但没有节点可被 cite，必须如实提示。
        print(
            f"[WARN] 部分归档 {list(selected_parts)} 选中 0 个节点"
            f"（网络 {network['network_id']} 存在，但没有节点以 props.part 或 refs 归属这些 part）；"
            "切片只含正文子树快照，引用方将无可 cite 的节点",
            file=sys.stderr,
        )
    stamp = created_at or card_mod.now_iso()

    _model, page_paths = _substrate.load_model(space)
    root_page_id = _substrate.owner_page_id(space, page_paths, session.root)
    if root_page_id is None:
        raise ArchiveError(
            f"session 根页不在 Page 树中（落点 {session.root}）：{session.session_id}"
        )
    snapshot = _substrate.snapshot_subtree(
        space,
        page_id=root_page_id,
        label=f"archive:{session.session_id}:{version}",
        trigger="archive",
    )

    if selected_parts is None:
        covered = [
            {"part": part, "page_id": descriptor["page_id"], "section": descriptor["section"]}
            for part, descriptor in card["parts"].items()
        ]
    else:
        covered = [
            {
                "part": part,
                "page_id": card["parts"][part]["page_id"],
                "section": card["parts"][part]["section"],
            }
            for part in selected_parts
        ]

    payload = {
        "schema": SCHEMA,
        "session_id": session.session_id,
        "version": version,
        "created_at": stamp,
        "note": note,
        "origin": {
            "project_id": session.project_ref.project_id,
            "space_id": space.space_id or refs.space_id_at(space.root) or "",
        },
        "template": {
            "id": card["template_id"],
            "version": card["template_version"],
            "sha256": card.get("template_sha256"),
        },
        "parts": covered,
        "selection": {
            "parts": list(selected_parts) if selected_parts is not None else None,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "closure_node_ids": closure,
        },
        "network": {
            "id": network["network_id"] if network is not None else None,
            "present": network is not None,
        },
        "nodes": nodes,
        "edges": edges,
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_scope": snapshot["scope"],
        "snapshot_semantic_hash": snapshot["semantic_hash"],
    }

    relative = _substrate.rel_posix(space.root, slice_path)
    _substrate.write_immutable(space, relative, _slice_bytes(payload))

    updated = card_mod.with_archive_version(card, version, parts=selected_parts)
    if selected_parts is None:
        updated = lifecycle.with_archived(updated, at=stamp)
    card_mod.write_card(session, updated)

    return {
        "session_id": session.session_id,
        "version": version,
        "slice_path": str(slice_path),
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_scope": snapshot["scope"],
        "snapshot_seq": snapshot["seq"],
        "full": selected_parts is None,
        "parts": [entry["part"] for entry in covered],
        "nodes": len(nodes),
        "edges": len(edges),
        "closure_nodes": len(closure),
        "network_present": network is not None,
        "note": note,
        "template_sha256": card.get("template_sha256"),
        "lifecycle": lifecycle.derive(updated),
        "card_path": str(session.card_path),
    }


def versions(session: SessionRef) -> dict[str, Any]:
    """归档版本链（只读）：卡索引 + 每版覆盖范围 + 切片是否在盘上。

    **坏切片降级**（终修 P3-1）：单个版本切片损坏/被篡改**不中断**整份报告——该版本进
    `invalid` 列表（带错误信息）并 stderr `[WARN]`，其余版本照常列出。完整性报告最该
    降级：一个坏切片不该让整个版本链看不见（对齐 `session list` 的坏卡惯例）。
    """

    session = _require_session(session)
    card = card_mod.load_card(session)
    archive = card["archive"]
    declared = list(archive.get("versions") or [])
    coverage = dict(archive.get("parts") or {})
    on_disk = list_slice_versions(session)

    rows: list[dict[str, Any]] = []
    invalid: list[dict[str, str]] = []
    for version in declared:
        path = session.archive_slice_path(version)
        row: dict[str, Any] = {
            "version": version,
            "current": version == archive.get("current"),
            "coverage": coverage.get(version),
            "slice_path": str(path),
            "present": path.is_file(),
        }
        if path.is_file():
            try:
                data = read_slice(session, version)
            except ArchiveError as exc:
                print(
                    f"[WARN] 归档切片不可用，版本 {version} 只列索引不列摘要：{path}（{exc}）",
                    file=sys.stderr,
                )
                invalid.append({"version": version, "path": str(path), "error": str(exc)})
                row["invalid"] = str(exc)
            else:
                row.update(
                    {
                        "created_at": data["created_at"],
                        "note": data["note"],
                        "nodes": len(data["nodes"]),
                        "edges": len(data["edges"]),
                        "snapshot_id": data["snapshot_id"],
                        "template_sha256": data["template"]["sha256"],
                    }
                )
        rows.append(row)

    missing = [version for version in declared if version not in on_disk]
    orphan = [version for version in on_disk if version not in declared]
    return {
        "session_id": session.session_id,
        "current": archive.get("current"),
        "versions": declared,
        "parts": coverage,
        "rows": rows,
        "missing_slices": missing,
        "orphan_slices": orphan,
        "invalid": invalid,
        "consistent": not missing and not orphan and not invalid,
    }


# ---------------------------------------------------------------------------
# 引用（cite → fork）
# ---------------------------------------------------------------------------


def _forked_from_index(network: Mapping[str, Any]) -> set[tuple[str, str, str, str, str]]:
    seen: set[tuple[str, str, str, str, str]] = set()
    for node in network.get("nodes") or []:
        source = node.get("forked_from")
        if not isinstance(source, Mapping):
            continue
        seen.add(
            (
                str(source.get("project_id")),
                str(source.get("network_id")),
                str(source.get("session_id")),
                str(source.get("node_id")),
                str(source.get("archive_version")),
            )
        )
    return seen


def _drift_report(
    source_session: SessionRef,
    cited: Mapping[str, Mapping[str, Any]],
) -> dict[str, str]:
    """引用之后如实报告「源 session 现在的样子」（**不阻断**，不追源）。

    `unavailable` = 源网络已不存在/不可读（例如源 session 已删网络）；此时切片仍是唯一
    的权威，引用照样有效。漂移只影响「要不要去发新版本」的人为判断，不影响已 fork 内容。
    """

    try:
        current = _load_network_or_none(source_session)
    except NetworkError:
        return {node_id: "unavailable" for node_id in cited}
    if current is None:
        return {node_id: "unavailable" for node_id in cited}
    nodes = {node["node_id"]: node for node in current["nodes"]}
    report: dict[str, str] = {}
    for node_id, frozen in cited.items():
        live = nodes.get(node_id)
        if live is None:
            report[node_id] = "missing"
        elif live.get("retracted"):
            report[node_id] = "retracted"
        elif live.get("label") != frozen.get("label") or live.get("props") != frozen.get(
            "props"
        ):
            report[node_id] = "changed"
        else:
            report[node_id] = "unchanged"
    return report


def _resolved_root(session: SessionRef) -> str:
    """session 的物理根（归一化比较用；解析失败退化为字符串路径）。

    与 `network.ops` 的 fork 判重同法：**同根**才是同一个 session，session_id 字符串
    不足以判定（不同项目可以有同名 session）。
    """

    try:
        return os.path.normcase(os.path.realpath(str(session.root)))
    except OSError:  # pragma: no cover - 极端路径错误
        return os.path.normcase(str(session.root))


def _is_self_citation(target: SessionRef, source: SessionRef) -> bool:
    """target 与源是不是同一个 session：物理同根，或（项目 + session_id）同身份。"""

    if _resolved_root(target) == _resolved_root(source):
        return True
    if target.session_id != source.session_id:
        return False
    if target.project_ref is None or source.project_ref is None:
        return False
    return target.project_ref.project_id == source.project_ref.project_id


def cite(
    target: SessionRef,
    source: ArchiveRef,
    node_ids: Sequence[str] | None = None,
    *,
    forked_at: str | None = None,
) -> dict[str, Any]:
    """把源切片的节点（或指定子集）fork 进目标网络——**引用的是具体版本**。

    实现路径（施工报告 §3）：**直接由切片数据构造 forked 节点**，不回读源网络当前状态。
    理由：回读会把「cite v1」变成「cite 源的最新内容」，与 01 §2.9.1 的版本解耦直接冲突
    （源发 v2 之后 cite v1 必须还是 v1 的内容）。因此：

    - 内容 = 切片里的冻结副本；
    - 来源坐标 = `forked_from` 四字段（project_id/network_id/session_id/node_id）+ 可选
      `archive_version`（P2.4 为「引了哪个版本」增补的可选键，老网络缺它照常合法）；
    - 源节点后来被修改/撤回/删除 → 只进 `drift` 报告，不阻断、不回退已 fork 的内容；
    - **源与目标必须是两个不同 session**（引用 = 读他人的切片；自引硬拒，见 P2-1）。
    """

    target = _require_session(target, "target")
    if not isinstance(source, ArchiveRef):
        raise ArchiveError(f"source 必须是 ArchiveRef：{source!r}")
    # P2-1（终修）：引用 = 读**他人**归档切片（01 §2.9.1 发布者/引用者解耦的直接推论）。
    # 自引没有合法用例（比对自己前后变化应打新快照/发新版本），且 network 无删节点原语 →
    # 复制进自己的网络不可逆，故硬拒而不是告警（对齐「重复引用/切片属他 session/撤回外传」）。
    if _is_self_citation(target, source.session_ref):
        raise ArchiveError(
            f"cite 的源与目标是同一个 session（{source.session_ref.session_id}）："
            "引用语义是「读他人的归档切片」——自己引自己只会把同一批节点复制进自己的网络"
            "（forked_from 指向自身，network 无删节点原语，污染不可逆）；"
            "比对自己版本前后变化请用 `sa session versions` 或再发一个新版本"
        )
    data = read_slice(source.session_ref, source.version)
    source_session = source.session_ref
    source_session_id = data["session_id"]
    network_id = data["network"]["id"] or network_id_for_session(source_session_id)
    origin_project = data["origin"]["project_id"]

    available = {node["node_id"]: node for node in data["nodes"]}
    if node_ids is None:
        requested = [node["node_id"] for node in data["nodes"] if not node.get("retracted")]
        excluded_retracted = [
            node["node_id"] for node in data["nodes"] if node.get("retracted")
        ]
    else:
        requested = []
        for node_id in node_ids:
            if node_id not in available:
                raise ArchiveError(
                    f"切片里没有节点 {node_id!r}：{source.slice_path}"
                    f"（可用：{sorted(available)[:8]}… 共 {len(available)} 个）"
                )
            if node_id not in requested:
                requested.append(node_id)
        retracted = [node_id for node_id in requested if available[node_id].get("retracted")]
        if retracted:
            raise ArchiveError(
                f"切片里的节点已撤回（retracted）：{retracted}"
                "（撤回内容不向外传播，与 network fork 同口径）"
            )
        excluded_retracted = []
    if not requested:
        raise ArchiveError(
            f"切片 {source.version} 中没有可引用的节点：{source.slice_path}"
            "（空归档或全部已撤回；源网络缺失时归档没有节点）"
        )

    target_network = network_model.load_network(target)
    already = _forked_from_index(target_network)
    duplicates = [
        node_id
        for node_id in requested
        if (
            origin_project,
            network_id,
            source_session_id,
            node_id,
            source.version,
        )
        in already
    ]
    if duplicates:
        raise ArchiveError(
            f"目标网络已引用过该版本的这些节点：{duplicates}"
            f"（{source_session_id} {source.version}；同一版本同一节点只 fork 一次，避免重复副本）"
        )

    index = {node_id: position for position, node_id in enumerate(requested)}
    nodes_payload: list[dict[str, Any]] = []
    for node_id in requested:
        node = available[node_id]
        nodes_payload.append(
            {
                "type": node["type"],
                "label": node["label"],
                "props": copy.deepcopy(dict(node.get("props") or {})),
                "refs": copy.deepcopy([dict(item) for item in node.get("refs") or []]),
                "created_at": node["created_at"],
                "forked_from": {
                    "project_id": origin_project,
                    "network_id": network_id,
                    "session_id": source_session_id,
                    "node_id": node_id,
                    "archive_version": source.version,
                },
            }
        )
    edges_payload: list[dict[str, Any]] = []
    skipped_edges = 0
    for edge in data["edges"]:
        if edge["from"] not in index or edge["to"] not in index:
            skipped_edges += 1
            continue
        edges_payload.append(
            {
                "rel": edge["rel"],
                "from_index": index[edge["from"]],
                "to_index": index[edge["to"]],
                "note": edge.get("note"),
                "created_at": edge["created_at"],
            }
        )

    payload = network_ops.import_nodes(
        target, nodes=nodes_payload, edges=edges_payload, forked_at=forked_at
    )
    cited = {node_id: available[node_id] for node_id in requested}
    return {
        "target_session_id": target.session_id,
        "source_session_id": source_session_id,
        "source_project_id": origin_project,
        "source_version": source.version,
        "source_snapshot_id": data["snapshot_id"],
        "slice_path": str(source.slice_path),
        "node_ids": [node["node_id"] for node in payload["nodes"]],
        "source_node_ids": requested,
        "edges": len(payload["edges"]),
        "skipped_edges": skipped_edges,
        "excluded_retracted": excluded_retracted,
        "drift": _drift_report(source_session, cited),
        "counts": payload["counts"],
    }
