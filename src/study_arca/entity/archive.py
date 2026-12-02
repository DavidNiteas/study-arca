"""归档（`arca.archive/1`）：**发布切片**（不可变版本链）+ **引用**（cite → fork）。四级共用。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.1（归档语义）+
`02-施工路线图.md` P2.4 / P2.5（四级同构，归档对称存在但**可选**）。

三条不变量（本模块的存在理由）：

1. **切片是冻结副本，不是活引用**：`archive/vN.json` 记录发布时刻的结论状态
   （节点/边的深拷贝 + 子树快照 id）。引用者拿切片 fork —— **不追源网络后续变化**；
2. **发布者/引用者解耦**（§2.9.1）：发布者只负责发新版本（每次 `vN+1`，历史全留），
   引用者引用**具体版本**（:class:`study_arca.refs.ArchiveRef`），自行决定是否更新。
   源发 `vN+1` 对已 fork 的内容**没有**通知、没有同步、没有任何副作用；
3. **不可变**：同版本二次写被拒（P1.10 R2 条件写 `MATCH_ABSENT`）。

切片落点：`<entity>/files/archive/vN.json`（四级一致）。为什么不在 Page 目录里再开一个
可见的 `archive/` 子目录：承载层把每个可见子目录都当 Page 扫（缺 `page.json` 即
`missing_page_meta`），而 `files/` 下的子目录被扫描显式跳过。

P2.5 泛化口径（施工报告 §3）：切片 schema 仍是 `arca.archive/1`，宿主字段沿用
`session_id`（值域放宽到四级实体 id），新增**可选** `entity_kind`（缺省 = session，
老切片照常可读）；网络/归档的宿主 id 统一经 :func:`study_arca.refs.network_id_for_entity`
派生。
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from typing import Any, Mapping, Sequence

from .. import refs
from ..network import model as network_model
from ..network import ops as network_ops
from ..network.errors import NetworkError
from ..refs import ArchiveRef, is_entity_ref, network_id_for_entity
from . import _substrate, card as card_mod, lifecycle
from .errors import ArchiveConflict, ArchiveError
from .kinds import KINDS, EntityKind

#: 切片 schema（与 `refs.ARCHIVE_SCHEMA` 同一事实源）
SCHEMA = refs.ARCHIVE_SCHEMA

#: 切片顶层字段（白名单）
SLICE_KEYS = frozenset(
    {
        "schema",
        "session_id",
        "entity_kind",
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
        #: P3.2：回拨声明——本切片是「重新声明 vN 可用」的追加式新版本
        "reverted_from",
    }
)
#: `entity_kind` 是 P2.5 可选键（老切片缺它 = session 切片）；`reverted_from` 是 P3.2 可选键
SLICE_OPTIONAL_KEYS = frozenset({"entity_kind", "reverted_from"})
SLICE_REQUIRED_KEYS = SLICE_KEYS - SLICE_OPTIONAL_KEYS
_ORIGIN_KEYS = frozenset({"project_id", "space_id"})
_TEMPLATE_KEYS = frozenset({"id", "version", "sha256"})
_PART_ENTRY_KEYS = frozenset({"part", "page_id", "section"})
#: `selection.node_ids`（P3.3 W8）：显式归档节点集（null = 按 props.part 或整归档）
_SELECTION_OPTIONAL_KEYS = frozenset({"node_ids"})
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


def _require_entity(value: Any, field_name: str = "entity") -> Any:
    if not is_entity_ref(value):
        raise ArchiveError(f"{field_name} 必须是实体引用（SessionRef/EntityRef）：{value!r}")
    return value


def _kind_of(entity: Any) -> EntityKind:
    return card_mod.kind_spec_for(entity)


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


def _slice_kind(data: Mapping[str, Any]) -> EntityKind:
    """切片声明的宿主种类：显式 `entity_kind` 优先，缺省按 id 前缀（老切片 = session）。"""

    declared = data.get("entity_kind")
    if declared is None:
        kind = refs.entity_kind_for_id(data.get("session_id"))
        if kind != "session":
            raise ArchiveError(
                f"切片缺 entity_kind 且宿主 id 不是 session：{data.get('session_id')!r}"
            )
        return KINDS["session"]
    if declared not in KINDS:
        raise ArchiveError(
            f"切片 entity_kind 非法：{declared!r}（应为 {'/'.join(refs.ENTITY_KINDS)}）"
        )
    return KINDS[declared]


def _check_structure(data: Any) -> None:
    if not isinstance(data, Mapping):
        raise ArchiveError(f"归档切片必须是 JSON 对象：{data!r}")
    unknown = set(data) - SLICE_KEYS
    if unknown:
        raise ArchiveError(f"归档切片含未知字段：{sorted(unknown)}（白名单见 SLICE_KEYS）")
    missing = SLICE_REQUIRED_KEYS - set(data)
    if missing:
        raise ArchiveError(f"归档切片缺字段：{sorted(missing)}")
    if data.get("schema") != SCHEMA:
        raise ArchiveError(f"切片 schema 必须是 {SCHEMA}：{data.get('schema')!r}")

    kind = _slice_kind(data)
    host_id = data.get("session_id")
    if not isinstance(host_id, str) or not refs.entity_id_re(kind.name).match(host_id):
        raise ArchiveError(
            f"切片 session_id（宿主实体 id）形态非法：{host_id!r}"
            f"（{kind.name} 应为 {kind.id_prefix}-YYYYMMDD-<小写 slug>）"
        )
    if not isinstance(data.get("version"), str) or not refs.ARCHIVE_VERSION_RE.match(
        data["version"]
    ):
        raise ArchiveError(f"切片 version 形态非法：{data.get('version')!r}（应为 v1、v2…）")
    reverted = data.get("reverted_from")
    if reverted is not None:
        if not isinstance(reverted, str) or not refs.ARCHIVE_VERSION_RE.match(reverted):
            raise ArchiveError(
                f"切片 reverted_from 形态非法：{reverted!r}（应为本链上的 vN）"
            )
        if reverted == data["version"]:
            raise ArchiveError(
                f"切片 reverted_from 不能指向自身版本：{reverted}"
                "（回拨是追加式新版本，不是原地改版本号）"
            )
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
    template_id = template["id"]
    if template_id is None:
        # P3.3 W3：叙事级裸骨架实例没有模板——session 切片仍必须钉模板
        if kind.name == "session":
            raise ArchiveError(
                f"session 切片的 template.id 不能为 null（session 由模板铺出）：{template!r}"
            )
    elif not isinstance(template_id, str) or not refs.TEMPLATE_ID_RE.match(template_id):
        raise ArchiveError(f"切片 template.id 形态非法：{template_id!r}")
    template_version = template["version"]
    if template_version is None:
        if template_id is not None:
            raise ArchiveError(
                f"切片 template.version 不能为 null（template.id 已给）：{template!r}"
            )
    elif not isinstance(template_version, str) or not template_version.strip():
        raise ArchiveError(f"切片 template.version 必须是非空字符串：{template_version!r}")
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
    if not isinstance(selection, Mapping) or not _SELECTION_KEYS <= set(selection):
        raise ArchiveError(
            f"切片 selection 必须是对象（含 {sorted(_SELECTION_KEYS)}）：{selection!r}"
        )
    unknown_selection = set(selection) - _SELECTION_KEYS - _SELECTION_OPTIONAL_KEYS
    if unknown_selection:
        raise ArchiveError(f"切片 selection 含未知字段：{sorted(unknown_selection)}")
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
    explicit = selection.get("node_ids")
    if explicit is not None:
        if not isinstance(explicit, list) or any(not isinstance(item, str) for item in explicit):
            raise ArchiveError(f"切片 selection.node_ids 必须是 null 或字符串数组：{explicit!r}")
        known = {node.get("node_id") for node in data.get("nodes") or ()}
        missing = [item for item in explicit if item not in known]
        if missing:
            raise ArchiveError(
                f"切片 selection.node_ids 声明了切片里没有的节点：{missing}"
            )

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
    """校验一份归档切片（字段 + 网络快照的结构不变量）。"""

    _check_structure(data)
    host_id = data["session_id"]
    network = {
        "schema": network_model.SCHEMA,
        "network_id": data["network"]["id"] or network_id_for_entity(host_id),
        "session_id": host_id,
        "nodes": data["nodes"],
        "edges": data["edges"],
        "created_at": data["created_at"],
    }
    issues = network_model.collect_issues(
        network,
        expected_session_id=host_id,
        expected_network_id=network_id_for_entity(host_id),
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


def read_slice(entity: Any, version: str) -> dict[str, Any]:
    """读并校验某版本的切片（只读；不存在即 :class:`ArchiveError`）。"""

    entity = _require_entity(entity)
    kind = _kind_of(entity)
    path = entity.archive_slice_path(version)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ArchiveError(
            f"归档切片不存在：{path}（先 `sa {kind.name} archive` 发布，"
            f"或用 `sa {kind.name} versions` 看版本链）"
        ) from exc
    except OSError as exc:
        raise ArchiveError(f"归档切片不可读：{path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ArchiveError(f"归档切片不是合法 JSON：{path}（{exc}）") from exc
    validate_slice(data)
    if data["session_id"] != entity.entity_id:
        raise ArchiveError(
            f"切片声明的宿主 id={data['session_id']!r} 与所在 {kind.name}="
            f"{entity.entity_id!r} 不一致：{path}"
            "（切片只属它的发布者；搬动/复制切片会污染 forked_from 的来源坐标）"
        )
    return dict(data)


def list_slice_versions(entity: Any) -> list[str]:
    """磁盘上实际存在的切片版本（按版本号升序）。"""

    entity = _require_entity(entity)
    directory = entity.archive_dir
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


def _normalize_parts(
    card: Mapping[str, Any], parts: Sequence[str] | None, kind: EntityKind
) -> list[str] | None:
    """`--part` 归一：`None` = 整归档；否则去重保序并校验是卡里存在的 part。"""

    if parts is None:
        return None
    requested: list[str] = []
    for part in parts:
        if not isinstance(part, str) or not card_mod.PART_RE.match(part):
            raise ArchiveError(f"part 名形态非法：{part!r}")
        if part not in card["parts"]:
            raise ArchiveError(
                f"{kind.name} {card[kind.id_field]} 没有 part {part!r}"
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


def _normalize_nodes(network: Mapping[str, Any] | None, nodes: Sequence[str] | None) -> list[str] | None:
    """`--nodes` 归一（P3.3 W8）：去重保序，并按网络实际节点校验（未知即拒）。"""

    if nodes is None:
        return None
    requested: list[str] = []
    known = {node["node_id"] for node in (network or {}).get("nodes") or ()}
    for node_id in nodes:
        if not isinstance(node_id, str) or not node_id.strip():
            raise ArchiveError(f"节点 id 形态非法：{node_id!r}")
        if node_id not in known:
            raise ArchiveError(
                f"网络里没有节点 {node_id!r}"
                f"（可用：{sorted(known)[:8]}… 共 {len(known)} 个）"
            )
        if node_id not in requested:
            requested.append(node_id)
    if not requested:
        raise ArchiveError("--nodes 至少要给一个节点 id（整归档请省略 --nodes）")
    return requested


def _select(
    network: Mapping[str, Any] | None,
    card: Mapping[str, Any],
    selected_parts: Sequence[str] | None,
    selected_nodes: Sequence[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """切片内容选择：整归档 = 全网络；`--nodes` 显式集；`--part` = 归属节点 + 依据闭包。

    显式 `--nodes` 优先于 `props.part` 自动收集（W8），但**依据闭包照旧下行**：切片里
    有结论没证据不是合法交付（basis 沿边向下取，与部分归档同口径）。
    """

    if network is None:
        return [], [], []
    if selected_nodes is not None:
        direct = set(selected_nodes)
    elif selected_parts is None:
        return (
            [copy.deepcopy(node) for node in network["nodes"]],
            [copy.deepcopy(edge) for edge in network["edges"]],
            [],
        )
    else:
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


def _load_network_or_none(entity: Any) -> dict[str, Any] | None:
    if not entity.network_path.exists():
        return None
    return network_model.load_network(entity)


def _archive_summary(
    version: str, full: bool, covered: Sequence[Mapping[str, Any]], state: str
) -> str:
    """归档摘要的一句话（P3.3 W12）：把「已发布切片」与「生命周期」分开说。

    旧文案 `archive v1 / active` 让读者误以为「归档了却还 active」是矛盾；实际部分归档
    只声明「这一片可以拿去用」，不改 lifecycle。摘要因此写成两个维度：
    `已发布 v1（部分：conclusions）｜lifecycle: active`。
    """

    if full:
        scope = "全部"
    else:
        parts = [str(entry["part"]) for entry in covered]
        scope = f"部分：{', '.join(parts)}" if parts else "部分：显式节点"
    return f"已发布 {version}（{scope}）｜lifecycle: {state}"


def publish(
    entity: Any,
    *,
    parts: Sequence[str] | None = None,
    nodes: Sequence[str] | None = None,
    note: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """发布一个归档版本：切片（不可变）+ 子树快照 + 卡索引更新。

    写入顺序（失败时的可见后果写在报告里）：① 打子树快照（账本追加）→ ② 写切片
    （`MATCH_ABSENT`，不可变）→ ③ 更新卡（受管写）。切片里必须含快照 id，所以快照只能
    先打；卡索引最后写，保证「卡说有的版本，切片一定已在盘上」。

    `nodes`（P3.3 W8）：显式归档节点集，优先于 `props.part` 自动收集；`parts` 可与
    `nodes` 并存（只用于记录覆盖范围），两者都给时以 `nodes` 定内容、`parts` 定 coverage。
    只有「整归档」（既无 parts 又无 nodes）才推进 lifecycle（`archived_at`）。
    """

    entity = _require_entity(entity)
    kind = _kind_of(entity)
    from .component import require_business_entity

    require_business_entity(entity, action="archive/publish", error_cls=ArchiveError)
    if entity.project_ref is None:
        raise ArchiveError(
            f"{kind.name} 缺少所属项目，归档无落点可写：{entity.entity_id}（需 project_ref）"
        )
    space = entity.project_ref.space_ref
    card = card_mod.load_card(entity)
    selected_parts = _normalize_parts(card, parts, kind)
    network = _load_network_or_none(entity)
    selected_nodes = _normalize_nodes(network, nodes)
    full_archive = selected_parts is None and selected_nodes is None
    version = card_mod.next_archive_version(card)
    slice_path = entity.archive_slice_path(version)
    if slice_path.exists():
        raise ArchiveConflict(
            f"切片文件已存在但卡索引没有 {version}：{slice_path}"
            "（切片不可变；这是卡/磁盘不一致，请人工核对后处理，不要覆盖历史版本）"
        )

    nodes_selected, edges, closure = _select(
        network, card, selected_parts, selected_nodes
    )
    if not full_archive and network is not None and not nodes_selected:
        print(
            f"[WARN] 部分归档 {list(selected_parts or ()) or list(selected_nodes or ())} "
            f"选中 0 个节点（网络 {network['network_id']} 存在，但没有节点以 props.part 或 "
            "refs 归属这些 part / 显式 --nodes 命中）；切片只含正文子树快照，"
            "引用方将无可 cite 的节点",
            file=sys.stderr,
        )
    stamp = created_at or card_mod.now_iso()

    _model, page_paths = _substrate.load_model(space)
    root_page_id = _substrate.owner_page_id(space, page_paths, entity.root)
    if root_page_id is None:
        raise ArchiveError(
            f"{kind.name} 根页不在 Page 树中（落点 {entity.root}）：{entity.entity_id}"
        )
    snapshot = _substrate.snapshot_subtree(
        space,
        page_id=root_page_id,
        label=f"archive:{entity.entity_id}:{version}",
        trigger="archive",
    )

    if full_archive:
        covered = [
            {"part": part, "page_id": descriptor["page_id"], "section": descriptor["section"]}
            for part, descriptor in card["parts"].items()
        ]
    elif selected_parts is not None:
        covered = [
            {
                "part": part,
                "page_id": card["parts"][part]["page_id"],
                "section": card["parts"][part]["section"],
            }
            for part in selected_parts
        ]
    else:
        # 只给了 --nodes：coverage 记空列表（没有按 part 归属的选择）
        covered = []

    payload = {
        "schema": SCHEMA,
        "session_id": entity.entity_id,
        "entity_kind": kind.name,
        "version": version,
        "created_at": stamp,
        "note": note,
        "origin": {
            "project_id": entity.project_ref.project_id,
            "space_id": space.space_id or refs.space_id_at(space.root) or "",
        },
        "template": {
            "id": card.get("template_id"),
            "version": card.get("template_version"),
            "sha256": card.get("template_sha256"),
        },
        "parts": covered,
        "selection": {
            "parts": list(selected_parts) if selected_parts is not None else None,
            "node_count": len(nodes_selected),
            "edge_count": len(edges),
            "closure_node_ids": closure,
            "node_ids": list(selected_nodes) if selected_nodes is not None else None,
        },
        "network": {
            "id": network["network_id"] if network is not None else None,
            "present": network is not None,
        },
        "nodes": nodes_selected,
        "edges": edges,
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_scope": snapshot["scope"],
        "snapshot_semantic_hash": snapshot["semantic_hash"],
    }

    relative = _substrate.rel_posix(space.root, slice_path)
    _substrate.write_immutable(space, relative, _slice_bytes(payload))

    updated = card_mod.with_archive_version(card, version, parts=selected_parts, kind=kind)
    if full_archive:
        updated = lifecycle.with_archived(updated, at=stamp, kind=kind)
    card_mod.write_card(entity, updated)

    return {
        "kind": kind.name,
        "session_id": entity.entity_id,
        "entity_id": entity.entity_id,
        "version": version,
        "slice_path": str(slice_path),
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_scope": snapshot["scope"],
        "snapshot_seq": snapshot["seq"],
        "full": full_archive,
        "selection": ("full" if full_archive else ("nodes" if selected_nodes else "parts")),
        "explicit_nodes": list(selected_nodes or ()),
        "parts": [entry["part"] for entry in covered],
        "nodes": len(nodes_selected),
        "edges": len(edges),
        "closure_nodes": len(closure),
        "network_present": network is not None,
        "note": note,
        "template_sha256": card.get("template_sha256"),
        "lifecycle": lifecycle.derive(updated),
        "summary": _archive_summary(version, full_archive, covered, lifecycle.derive(updated)),
        "card_path": str(entity.card_path),
    }


def versions(entity: Any) -> dict[str, Any]:
    """归档版本链（只读）：卡索引 + 每版覆盖范围 + 切片是否在盘上。"""

    entity = _require_entity(entity)
    kind = _kind_of(entity)
    card = card_mod.load_card(entity)
    archive = card["archive"]
    declared = list(archive.get("versions") or [])
    coverage = dict(archive.get("parts") or {})
    on_disk = list_slice_versions(entity)

    rows: list[dict[str, Any]] = []
    invalid: list[dict[str, str]] = []
    for version in declared:
        path = entity.archive_slice_path(version)
        row: dict[str, Any] = {
            "version": version,
            "current": version == archive.get("current"),
            "coverage": coverage.get(version),
            "slice_path": str(path),
            "present": path.is_file(),
        }
        if path.is_file():
            try:
                data = read_slice(entity, version)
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
        "kind": kind.name,
        "session_id": entity.entity_id,
        "entity_id": entity.entity_id,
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
# 回拨（revert，P3.2）
# ---------------------------------------------------------------------------


def revert(
    entity: Any,
    version: str,
    *,
    note: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """把 current 指针回拨到旧版本——**追加式**：不删切片、不改历史版本。

    裁定（P3.2 施工报告 §2）：回拨写成新版本 `vN+1`，内容 = 目标版本的冻结副本
    （`reverted_from = vN`），`current` 前移到这个新版本。

    为什么不直接改 `archive.current` 指针：
    1. 卡里的 `current` 是唯一可写的「当前声明」；原地改指针会让「v3 是当前」与
       「v3 什么时候被声明为当前」脱节——账本精神是追加式（A5 单线快照链）；
    2. 直接改指针 = 历史重写嫌疑（同一版本号在不同时刻指向不同语义，对只读快照不可接受）；
    3. 追加式让「谁在何时回拨了哪一版」在链上自证，无需另立事件日志。

    快照**复用目标版本的 `snapshot_id`**：回拨声明的就是「vN 那份内容」，重新打快照会
    拍下**当前**子树（与回拨语义相反），复用旧凭证才是如实（同一份底层凭证仍可在账本解析）。

    引用方不联动：`cite` 的 `forked_from` 记的是**具体版本**，回拨/前移只动源卡的
    `current`，目标网络一个字节都不改（发布者/引用者解耦，01 §2.9.1）。
    """

    entity = _require_entity(entity)
    kind = _kind_of(entity)
    card = card_mod.load_card(entity)
    archive = card.get("archive") or {}
    declared = list(archive.get("versions") or [])
    if version not in declared:
        raise ArchiveError(
            f"{kind.name} {entity.entity_id} 的版本链里没有 {version}"
            f"（既有：{declared or '（空）'}）；用 `sa {kind.name} versions` 看链"
        )
    current = archive.get("current")
    if version == current:
        raise ArchiveError(
            f"{version} 已经是当前版本（current={current}）；回拨只对更早的版本有意义"
        )
    source = read_slice(entity, version)

    new_version = card_mod.next_archive_version(card)
    stamp = created_at or card_mod.now_iso()
    payload = copy.deepcopy(source)
    payload["version"] = new_version
    payload["created_at"] = stamp
    payload["reverted_from"] = version
    payload["note"] = (
        note if note is not None else f"回拨：重新声明 {version} 为当前可用切片"
    )
    slice_path = entity.archive_slice_path(new_version)
    if slice_path.exists():
        raise ArchiveConflict(
            f"切片文件已存在但卡索引没有 {new_version}：{slice_path}"
            "（切片不可变；这是卡/磁盘不一致，请人工核对后处理，不要覆盖历史版本）"
        )

    space = entity.project_ref.space_ref if entity.project_ref is not None else None
    if space is None:
        raise ArchiveError(
            f"{kind.name} 缺少所属项目，回拨声明无落点可写：{entity.entity_id}"
        )
    relative = _substrate.rel_posix(space.root, slice_path)
    _substrate.write_immutable(space, relative, _slice_bytes(payload))

    selection_parts = source["selection"]["parts"]
    full_source = selection_parts is None and not source["selection"].get("node_ids")
    updated = card_mod.with_archive_version(
        card, new_version, parts=selection_parts, kind=kind
    )
    if full_source:
        updated = lifecycle.with_archived(updated, at=stamp, kind=kind)
    card_mod.write_card(entity, updated)

    return {
        "kind": kind.name,
        "session_id": entity.entity_id,
        "entity_id": entity.entity_id,
        "reverted_from": version,
        "version": new_version,
        "previous_current": current,
        "current": new_version,
        "slice_path": str(slice_path),
        "snapshot_id": source["snapshot_id"],
        "snapshot_scope": source["snapshot_scope"],
        "full": full_source,
        "parts": [entry["part"] for entry in source["parts"]],
        "nodes": len(source["nodes"]),
        "edges": len(source["edges"]),
        "note": payload["note"],
        "template_sha256": source["template"]["sha256"],
        "versions": list((updated.get("archive") or {}).get("versions") or []),
        "lifecycle": lifecycle.derive(updated),
        "summary": _archive_summary(
            new_version,
            full_source,
            source["parts"],
            lifecycle.derive(updated),
        ),
        "card_path": str(entity.card_path),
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
    source_entity: Any,
    cited: Mapping[str, Mapping[str, Any]],
) -> dict[str, str]:
    """引用之后如实报告「源实体现在的样子」（**不阻断**，不追源）。"""

    try:
        current = _load_network_or_none(source_entity)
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


def _resolved_root(entity: Any) -> str:
    """实体的物理根（归一化比较用；解析失败退化为字符串路径）。"""

    try:
        return os.path.normcase(os.path.realpath(str(entity.root)))
    except OSError:  # pragma: no cover - 极端路径错误
        return os.path.normcase(str(entity.root))


def _is_self_citation(target: Any, source: Any) -> bool:
    """target 与源是不是同一个实体：物理同根，或（项目 + entity_id）同身份。"""

    if _resolved_root(target) == _resolved_root(source):
        return True
    if target.entity_id != source.entity_id:
        return False
    if target.project_ref is None or source.project_ref is None:
        return False
    return target.project_ref.project_id == source.project_ref.project_id


def cite(
    target: Any,
    source: ArchiveRef,
    node_ids: Sequence[str] | None = None,
    *,
    forked_at: str | None = None,
) -> dict[str, Any]:
    """把源切片的节点（或指定子集）fork 进目标网络——**引用的是具体版本**。"""

    target = _require_entity(target, "target")
    if not isinstance(source, ArchiveRef):
        raise ArchiveError(f"source 必须是 ArchiveRef：{source!r}")
    from .component import require_business_entity

    require_business_entity(target, action="cite", error_cls=ArchiveError)
    if _is_self_citation(target, source.session_ref):
        same_label = (
            "session"
            if getattr(source.session_ref, "kind", "session") == "session"
            else source.session_ref.kind
        )
        raise ArchiveError(
            f"cite 的源与目标是同一个 {same_label}（{source.session_ref.entity_id}）："
            "引用语义是「读他人的归档切片」——自己引自己只会把同一批节点复制进自己的网络"
            "（forked_from 指向自身，network 无删节点原语，污染不可逆）；"
            "比对自己版本前后变化请用 `sa <entity> versions` 或再发一个新版本"
        )
    data = read_slice(source.session_ref, source.version)
    source_entity = source.session_ref
    source_entity_id = data["session_id"]
    network_id = data["network"]["id"] or network_id_for_entity(source_entity_id)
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
            source_entity_id,
            node_id,
            source.version,
        )
        in already
    ]
    if duplicates:
        raise ArchiveError(
            f"目标网络已引用过该版本的这些节点：{duplicates}"
            f"（{source_entity_id} {source.version}；同一版本同一节点只 fork 一次，避免重复副本）"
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
                    "session_id": source_entity_id,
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
        "kind": getattr(target, "kind", "session"),
        "target_entity_id": target.entity_id,
        "target_session_id": target.entity_id,
        "source_entity_id": source_entity_id,
        "source_session_id": source_entity_id,
        "source_project_id": origin_project,
        "source_version": source.version,
        "source_snapshot_id": data["snapshot_id"],
        "slice_path": str(source.slice_path),
        "node_ids": [node["node_id"] for node in payload["nodes"]],
        "source_node_ids": requested,
        "edges": len(payload["edges"]),
        "skipped_edges": skipped_edges,
        "excluded_retracted": excluded_retracted,
        "drift": _drift_report(source_entity, cited),
        "counts": payload["counts"],
    }
