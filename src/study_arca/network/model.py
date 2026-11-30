"""推理网络（`arca.network/1`）：schema 常量、载入校验、节点/边构造。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.2（推理网络定形）。

**网络不是完备知识图谱**——只承载工作与推理中实际用到的节点和关系：

- 节点两类：基础（`source` / `material` / `structured`）+ 逻辑（`session` / `dispute` / `gap`）；
- 边两类：`basis`（依据，A 支撑 B）+ `contradiction`（矛盾）——**不设更多语义**；
- 结构：**反向 DAG**（边从结论指向依据，`from` = 结论、`to` = 依据）——仅 `basis`
  子图要求无环；`contradiction` 是对称冲突的显式登记（双方互指是冗余而非环），
  只禁 self-loop；
- 存储：单文件 `files/network.json` 在 session 根页组内（File 权威，受管写）；
- `session` 节点持**对 session 的引用**（`refs` 里 `kind=session`），不持 session 内容；
- `props` 是弹性区（业务自由写入的 JSON 对象），schema 不解释其语义。

**坏结构拒载**（环 / 悬空端点 / 非法 type/rel / 重复 id / 缺 session 引用等）一律抛
:class:`NetworkValidationError`，消息带 JSON 路径与全部问题清单——不是 traceback。
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from secrets import token_hex
from typing import Any, Mapping, Sequence

from .. import refs as refs_mod
from ..refs import (
    ENTITY_ID_RE,
    NETWORK_ID_RE,
    SESSION_ID_RE,
    entity_kind_for_id,
    is_entity_ref,
    network_id_for_entity,
)
from .errors import NetworkError, NetworkMissingError, NetworkValidationError

#: schema 标量（与 `refs.NETWORK_SCHEMA` 同一事实源）
SCHEMA = refs_mod.NETWORK_SCHEMA
#: 网络文件名（落在 session 根页的 `files/` 下，与 session.json 同目录）
FILENAME = "network.json"

#: 基础节点：来源 / 素材 / 结构化对象
BASE_NODE_TYPES = ("source", "material", "structured")
#: 逻辑节点：session / 争议 / 缺口
LOGIC_NODE_TYPES = ("session", "dispute", "gap")
NODE_TYPES = BASE_NODE_TYPES + LOGIC_NODE_TYPES

#: 边语义：依据（A 支撑 B）/ 矛盾。只有这两种。
EDGE_RELS = ("basis", "contradiction")

#: 网络顶层键（白名单；全部必填）
NETWORK_KEYS = frozenset({"schema", "network_id", "session_id", "nodes", "edges", "created_at"})

#: 节点必填键 + 可选键（可选键只在语义成立时出现）
NODE_REQUIRED_KEYS = frozenset({"node_id", "type", "label", "props", "refs", "created_at"})
NODE_OPTIONAL_KEYS = frozenset({"retracted", "retracted_at", "forked_from", "forked_at"})
NODE_KEYS = NODE_REQUIRED_KEYS | NODE_OPTIONAL_KEYS

#: 边必填键 + 可选键
EDGE_REQUIRED_KEYS = frozenset({"edge_id", "rel", "from", "to", "created_at"})
EDGE_OPTIONAL_KEYS = frozenset({"note"})
EDGE_KEYS = EDGE_REQUIRED_KEYS | EDGE_OPTIONAL_KEYS

#: `forked_from` 的键：来源项目 + 来源网络 + 来源 session + 来源节点。
#: 四字段缺一不可（P2.3 终修 P2-1）：session_id 只在项目内唯一（同一 Space 的两个项目
#: 可以有同名 session），故跨项目定位来源必须有 `project_id`；不做 schema 版本 bump，
#: 0.x 阶段直接改形状（偏离登记见施工报告）。
FORKED_FROM_KEYS = frozenset({"project_id", "network_id", "session_id", "node_id"})
#: P2.4 增补的**可选**来源坐标：`archive_version`（`vN`）——从**归档切片** fork 时记录
#: 「引用了哪个版本」。四字段仍必填；老网络（P2.3 产出、无此键）照常合法。
FORKED_FROM_OPTIONAL_KEYS = frozenset({"archive_version"})

#: 节点 id：`n-<slug>`；缺省由 :func:`new_node_id` 生成 `n-<16 位 hex>`
NODE_ID_RE = re.compile(r"^n-[a-z0-9][a-z0-9-]{0,63}$")
#: 边 id：`e-<slug>`；缺省由 :func:`new_edge_id` 生成 `e-<16 位 hex>`
EDGE_ID_RE = re.compile(r"^e-[a-z0-9][a-z0-9-]{0,63}$")

#: 引用种类（`refs[]` 的 `kind`）与值的形态。
#: P2.5 增补 `section` / `chapter` / `book`：叙事级迷你网络节点用 refs 指向**下级实体**
#: （P2.3 的 `page/session/file/url` 是闭合集，这里只做**加法**，老网络照常合法）。
REF_KINDS = ("page", "session", "section", "chapter", "book", "file", "url")
REF_KEYS = frozenset({"kind", "value", "note"})
_PAGE_ID_RE = re.compile(r"^page_[A-Za-z0-9_-]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
#: 实体引用种类 → 值域（id 形态）
_ENTITY_REF_RES = {
    "session": refs_mod.entity_id_re("session"),
    "section": refs_mod.entity_id_re("section"),
    "chapter": refs_mod.entity_id_re("chapter"),
    "book": refs_mod.entity_id_re("book"),
}

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"


@dataclass(frozen=True)
class Issue:
    """一条结构诊断（error 拒载；warning/info 供 lint 报告）。"""

    severity: str
    code: str
    message: str
    path: str

    def to_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }


def now_iso() -> str:
    """UTC ISO 时间戳（`+00:00`；与 federation pin / session 卡同一时区口径）。"""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 元素级校验
# ---------------------------------------------------------------------------


def _is_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _ref_issues(value: Any, path: str, push) -> None:
    if not isinstance(value, list):
        push(SEVERITY_ERROR, "refs_not_list", f"refs 必须是数组：{value!r}", path)
        return
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(item, Mapping):
            push(SEVERITY_ERROR, "ref_not_object", f"refs 元素必须是对象：{item!r}", item_path)
            continue
        unknown = set(item) - REF_KEYS
        if unknown:
            push(
                SEVERITY_ERROR,
                "ref_unknown_field",
                f"refs 元素含未知字段：{sorted(unknown)}",
                item_path,
            )
        kind = item.get("kind")
        if kind not in REF_KINDS:
            push(
                SEVERITY_ERROR,
                "ref_kind_invalid",
                f"refs.kind 必须是 {'/'.join(REF_KINDS)} 之一：{kind!r}",
                item_path,
            )
            continue
        ref_value = item.get("value")
        if not isinstance(ref_value, str) or not ref_value.strip():
            push(SEVERITY_ERROR, "ref_value_empty", f"refs.value 必须是非空字符串：{ref_value!r}", item_path)
            continue
        if kind == "page" and not _PAGE_ID_RE.match(ref_value):
            push(
                SEVERITY_ERROR,
                "ref_page_invalid",
                f"page 引用必须是 PageId（page_ 前缀）：{ref_value!r}",
                item_path,
            )
        elif kind in _ENTITY_REF_RES and not _ENTITY_REF_RES[kind].match(ref_value):
            push(
                SEVERITY_ERROR,
                "ref_session_invalid" if kind == "session" else f"ref_{kind}_invalid",
                f"{kind} 引用必须是 {refs_mod.ENTITY_ID_PREFIXES[kind]}-YYYYMMDD-<slug>："
                f"{ref_value!r}",
                item_path,
            )
        elif kind == "file" and not _SHA256_RE.match(ref_value):
            push(
                SEVERITY_ERROR,
                "ref_file_invalid",
                f"file 引用必须是 64 位小写 sha256：{ref_value!r}",
                item_path,
            )
        elif kind == "url" and not ref_value.lower().startswith(("http://", "https://")):
            push(
                SEVERITY_ERROR,
                "ref_url_invalid",
                f"url 引用必须以 http(s):// 开头：{ref_value!r}",
                item_path,
            )
        note = item.get("note")
        if note is not None and not isinstance(note, str):
            push(SEVERITY_ERROR, "ref_note_invalid", f"refs.note 必须是字符串或 null：{note!r}", item_path)


def node_issues(node: Any, path: str = "node") -> list[Issue]:
    """单个节点的结构诊断（error 级；供构造器与整体校验共用）。"""

    issues: list[Issue] = []

    def push(severity: str, code: str, message: str, issue_path: str) -> None:
        issues.append(Issue(severity, code, message, issue_path))

    if not isinstance(node, Mapping):
        push(SEVERITY_ERROR, "node_not_object", f"节点必须是对象：{node!r}", path)
        return issues
    unknown = set(node) - NODE_KEYS
    if unknown:
        push(
            SEVERITY_ERROR,
            "node_unknown_field",
            f"节点含非法字段：{sorted(unknown)}（白名单见 NODE_KEYS）",
            path,
        )
    missing = NODE_REQUIRED_KEYS - set(node)
    if missing:
        push(SEVERITY_ERROR, "node_missing_field", f"节点缺字段：{sorted(missing)}", path)
        return issues

    node_id = node.get("node_id")
    if not isinstance(node_id, str) or not NODE_ID_RE.match(node_id):
        push(
            SEVERITY_ERROR,
            "node_id_invalid",
            f"node_id 形态非法：{node_id!r}（应为 n-<slug>）",
            f"{path}.node_id",
        )
    node_type = node.get("type")
    if node_type not in NODE_TYPES:
        push(
            SEVERITY_ERROR,
            "node_type_invalid",
            f"type 必须是 {'/'.join(NODE_TYPES)} 之一：{node_type!r}（基础 + 逻辑两类，01 §2.9.2）",
            f"{path}.type",
        )
    label = node.get("label")
    if not isinstance(label, str) or not label.strip():
        push(SEVERITY_ERROR, "node_label_empty", f"label 必须是非空字符串：{label!r}", f"{path}.label")
    props = node.get("props")
    if not isinstance(props, Mapping):
        push(SEVERITY_ERROR, "node_props_invalid", f"props 必须是 JSON 对象：{props!r}", f"{path}.props")
    _ref_issues(node.get("refs"), f"{path}.refs", push)
    if node_type == "session":
        entries = node.get("refs") if isinstance(node.get("refs"), list) else []
        has_session_ref = any(
            isinstance(item, Mapping) and item.get("kind") == "session" for item in entries
        )
        if not has_session_ref:
            push(
                SEVERITY_ERROR,
                "session_node_without_ref",
                "session 节点必须带指向 session 的 refs（kind=session；只持引用不持内容，01 §2.9.2）",
                f"{path}.refs",
            )
    if not _is_timestamp(node.get("created_at")):
        push(
            SEVERITY_ERROR,
            "node_created_at_invalid",
            f"created_at 必须是 ISO 时间戳：{node.get('created_at')!r}",
            f"{path}.created_at",
        )

    retracted = node.get("retracted")
    if retracted is not None and not isinstance(retracted, bool):
        push(SEVERITY_ERROR, "retracted_invalid", f"retracted 必须是布尔值：{retracted!r}", f"{path}.retracted")
    retracted_at = node.get("retracted_at")
    if retracted_at is not None:
        if retracted is not True:
            push(
                SEVERITY_ERROR,
                "retracted_at_without_flag",
                "retracted_at 只在 retracted=true 时允许出现",
                f"{path}.retracted_at",
            )
        elif not _is_timestamp(retracted_at):
            push(
                SEVERITY_ERROR,
                "retracted_at_invalid",
                f"retracted_at 必须是 ISO 时间戳：{retracted_at!r}",
                f"{path}.retracted_at",
            )

    forked_from = node.get("forked_from")
    forked_at = node.get("forked_at")
    if (forked_from is None) != (forked_at is None):
        push(
            SEVERITY_ERROR,
            "forked_pair_incomplete",
            "forked_from 与 forked_at 必须同时出现（fork 来源追溯凭证，缺一不可）",
            path,
        )
    if forked_from is not None:
        if not isinstance(forked_from, Mapping):
            push(SEVERITY_ERROR, "forked_from_invalid", f"forked_from 必须是对象：{forked_from!r}", f"{path}.forked_from")
        else:
            unknown = set(forked_from) - (FORKED_FROM_KEYS | FORKED_FROM_OPTIONAL_KEYS)
            if unknown:
                push(
                    SEVERITY_ERROR,
                    "forked_from_unknown_field",
                    f"forked_from 含未知字段：{sorted(unknown)}",
                    f"{path}.forked_from",
                )
            missing = FORKED_FROM_KEYS - set(forked_from)
            if missing:
                push(
                    SEVERITY_ERROR,
                    "forked_from_missing_field",
                    f"forked_from 缺字段：{sorted(missing)}",
                    f"{path}.forked_from",
                )
            source_project = forked_from.get("project_id")
            if not isinstance(source_project, str) or not refs_mod.PROJECT_ID_RE.match(source_project):
                push(
                    SEVERITY_ERROR,
                    "forked_from_project_invalid",
                    f"forked_from.project_id 形态非法：{source_project!r}"
                    "（跨项目定位来源必需，session_id 只在项目内唯一）",
                    f"{path}.forked_from.project_id",
                )
            source_network = forked_from.get("network_id")
            if not isinstance(source_network, str) or not NETWORK_ID_RE.match(source_network):
                push(
                    SEVERITY_ERROR,
                    "forked_from_network_invalid",
                    f"forked_from.network_id 形态非法：{source_network!r}",
                    f"{path}.forked_from.network_id",
                )
            source_session = forked_from.get("session_id")
            if not isinstance(source_session, str) or not ENTITY_ID_RE.match(source_session):
                push(
                    SEVERITY_ERROR,
                    "forked_from_session_invalid",
                    f"forked_from.session_id 形态非法：{source_session!r}"
                    "（宿主实体 id：ses-/sec-/ch-/bk-YYYYMMDD-<slug>）",
                    f"{path}.forked_from.session_id",
                )
            source_node = forked_from.get("node_id")
            if not isinstance(source_node, str) or not NODE_ID_RE.match(source_node):
                push(
                    SEVERITY_ERROR,
                    "forked_from_node_invalid",
                    f"forked_from.node_id 形态非法：{source_node!r}",
                    f"{path}.forked_from.node_id",
                )
            archive_version = forked_from.get("archive_version")
            if archive_version is not None and (
                not isinstance(archive_version, str)
                or not refs_mod.ARCHIVE_VERSION_RE.match(archive_version)
            ):
                push(
                    SEVERITY_ERROR,
                    "forked_from_archive_version_invalid",
                    f"forked_from.archive_version 形态非法：{archive_version!r}（应为 v1、v2…）",
                    f"{path}.forked_from.archive_version",
                )
        if forked_at is not None and not _is_timestamp(forked_at):
            push(
                SEVERITY_ERROR,
                "forked_at_invalid",
                f"forked_at 必须是 ISO 时间戳：{forked_at!r}",
                f"{path}.forked_at",
            )
    return issues


def edge_issues(edge: Any, path: str = "edge") -> list[Issue]:
    """单条边的结构诊断（error 级；端点存在性由整体校验负责）。"""

    issues: list[Issue] = []

    def push(severity: str, code: str, message: str, issue_path: str) -> None:
        issues.append(Issue(severity, code, message, issue_path))

    if not isinstance(edge, Mapping):
        push(SEVERITY_ERROR, "edge_not_object", f"边必须是对象：{edge!r}", path)
        return issues
    unknown = set(edge) - EDGE_KEYS
    if unknown:
        push(SEVERITY_ERROR, "edge_unknown_field", f"边含非法字段：{sorted(unknown)}", path)
    missing = EDGE_REQUIRED_KEYS - set(edge)
    if missing:
        push(SEVERITY_ERROR, "edge_missing_field", f"边缺字段：{sorted(missing)}", path)
        return issues

    edge_id = edge.get("edge_id")
    if not isinstance(edge_id, str) or not EDGE_ID_RE.match(edge_id):
        push(SEVERITY_ERROR, "edge_id_invalid", f"edge_id 形态非法：{edge_id!r}（应为 e-<slug>）", f"{path}.edge_id")
    rel = edge.get("rel")
    if rel not in EDGE_RELS:
        push(
            SEVERITY_ERROR,
            "edge_rel_invalid",
            f"rel 必须是 {'/'.join(EDGE_RELS)} 之一：{rel!r}（只有 basis/contradiction 两种语义）",
            f"{path}.rel",
        )
    for field_name in ("from", "to"):
        endpoint = edge.get(field_name)
        if not isinstance(endpoint, str) or not NODE_ID_RE.match(endpoint):
            push(
                SEVERITY_ERROR,
                "edge_endpoint_invalid",
                f"边端点必须是 node_id（n-<slug>）：{field_name}={endpoint!r}",
                f"{path}.{field_name}",
            )
    note = edge.get("note")
    if note is not None and not isinstance(note, str):
        push(SEVERITY_ERROR, "edge_note_invalid", f"note 必须是字符串或 null：{note!r}", f"{path}.note")
    if not _is_timestamp(edge.get("created_at")):
        push(
            SEVERITY_ERROR,
            "edge_created_at_invalid",
            f"created_at 必须是 ISO 时间戳：{edge.get('created_at')!r}",
            f"{path}.created_at",
        )
    return issues


# ---------------------------------------------------------------------------
# 整体校验
# ---------------------------------------------------------------------------


def basis_cycle(edges: Sequence[Any]) -> list[str] | None:
    """在 `basis` 子图上找环；返回环路径（首尾同节点），无环返回 None。

    只沿 `basis` 边（`from` → `to`，结论指向依据）；`contradiction` 是对称冲突登记，
    不参与反向 DAG 不变量（双方互指不构成推理环）。
    """

    graph: dict[str, list[str]] = {}
    for edge in edges:
        if not isinstance(edge, Mapping) or edge.get("rel") != "basis":
            continue
        source, target = edge.get("from"), edge.get("to")
        if isinstance(source, str) and isinstance(target, str):
            graph.setdefault(source, []).append(target)

    color: dict[str, int] = {}
    for start in sorted(graph):
        if color.get(start):
            continue
        color[start] = 1
        path = [start]
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node, index = stack[-1]
            neighbours = graph.get(node, [])
            if index < len(neighbours):
                stack[-1] = (node, index + 1)
                nxt = neighbours[index]
                state = color.get(nxt, 0)
                if state == 0:
                    color[nxt] = 1
                    path.append(nxt)
                    stack.append((nxt, 0))
                elif state == 1:
                    return path[path.index(nxt):] + [nxt]
            else:
                color[node] = 2
                path.pop()
                stack.pop()
    return None


def basis_path(edges: Sequence[Any], start: str, goal: str) -> list[str] | None:
    """`basis` 子图上 `start` 到 `goal` 的路径（含首尾）；不可达返回 None。

    用于连边前预检：新增 `basis` 边 `from → to` 会成环，当且仅当从 `to` 已能沿
    `basis` 走到 `from`。
    """

    graph: dict[str, list[str]] = {}
    for edge in edges:
        if not isinstance(edge, Mapping) or edge.get("rel") != "basis":
            continue
        source, target = edge.get("from"), edge.get("to")
        if isinstance(source, str) and isinstance(target, str):
            graph.setdefault(source, []).append(target)
    stack: list[tuple[str, list[str]]] = [(start, [start])]
    seen: set[str] = set()
    while stack:
        node, path = stack.pop()
        if node == goal:
            return path
        if node in seen:
            continue
        seen.add(node)
        for nxt in graph.get(node, []):
            stack.append((nxt, path + [nxt]))
    return None


def collect_issues(
    data: Any,
    *,
    expected_session_id: str | None = None,
    expected_network_id: str | None = None,
) -> list[Issue]:
    """整份网络的结构诊断（不抛异常；lint 与 validate 共用同一事实源）。"""

    issues: list[Issue] = []

    def push(severity: str, code: str, message: str, path: str) -> None:
        issues.append(Issue(severity, code, message, path))

    if not isinstance(data, Mapping):
        push(SEVERITY_ERROR, "network_not_object", f"network.json 必须是 JSON 对象：{data!r}", "")
        return issues
    unknown = set(data) - NETWORK_KEYS
    if unknown:
        push(SEVERITY_ERROR, "network_unknown_field", f"网络顶层含非法字段：{sorted(unknown)}", "")
    missing = NETWORK_KEYS - set(data)
    if missing:
        push(SEVERITY_ERROR, "network_missing_field", f"网络缺字段：{sorted(missing)}", "")
        return issues
    if data.get("schema") != SCHEMA:
        push(SEVERITY_ERROR, "network_schema_invalid", f"schema 必须是 {SCHEMA}：{data.get('schema')!r}", "schema")

    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not ENTITY_ID_RE.match(session_id):
        push(
            SEVERITY_ERROR,
            "network_session_id_invalid",
            f"session_id（宿主实体 id）形态非法：{session_id!r}"
            "（网络属实体：session/section/chapter/book，01 §2.9.2/§2.9.3）",
            "session_id",
        )
    elif expected_session_id is not None and session_id != expected_session_id:
        push(
            SEVERITY_ERROR,
            "network_session_mismatch",
            f"网络声明的 session_id={session_id!r} 与所在实体={expected_session_id!r} 不一致",
            "session_id",
        )

    network_id = data.get("network_id")
    if not isinstance(network_id, str) or not NETWORK_ID_RE.match(network_id):
        push(SEVERITY_ERROR, "network_id_invalid", f"network_id 形态非法：{network_id!r}", "network_id")
    elif isinstance(session_id, str) and ENTITY_ID_RE.match(session_id):
        derived = network_id_for_entity(session_id)
        if network_id != derived:
            push(
                SEVERITY_ERROR,
                "network_id_mismatch",
                f"network_id 必须是宿主实体的派生值 {derived!r}：{network_id!r}",
                "network_id",
            )
    if expected_network_id is not None and network_id != expected_network_id:
        push(
            SEVERITY_ERROR,
            "network_ref_mismatch",
            f"network_id={network_id!r} 与引用 {expected_network_id!r} 不一致",
            "network_id",
        )

    if not _is_timestamp(data.get("created_at")):
        push(
            SEVERITY_ERROR,
            "network_created_at_invalid",
            f"created_at 必须是 ISO 时间戳：{data.get('created_at')!r}",
            "created_at",
        )

    nodes = data.get("nodes")
    edges = data.get("edges")
    if not isinstance(nodes, list):
        push(SEVERITY_ERROR, "nodes_not_list", f"nodes 必须是数组：{nodes!r}", "nodes")
        nodes = []
    if not isinstance(edges, list):
        push(SEVERITY_ERROR, "edges_not_list", f"edges 必须是数组：{edges!r}", "edges")
        edges = []

    node_ids: list[str] = []
    for index, node in enumerate(nodes):
        issues.extend(node_issues(node, f"nodes[{index}]"))
        if isinstance(node, Mapping) and isinstance(node.get("node_id"), str):
            node_ids.append(node["node_id"])
    duplicates = sorted({node_id for node_id in node_ids if node_ids.count(node_id) > 1})
    if duplicates:
        push(SEVERITY_ERROR, "node_id_duplicate", f"节点 id 重复：{duplicates}", "nodes")

    edge_ids: list[str] = []
    for index, edge in enumerate(edges):
        issues.extend(edge_issues(edge, f"edges[{index}]"))
        if isinstance(edge, Mapping) and isinstance(edge.get("edge_id"), str):
            edge_ids.append(edge["edge_id"])
    duplicates = sorted({edge_id for edge_id in edge_ids if edge_ids.count(edge_id) > 1})
    if duplicates:
        push(SEVERITY_ERROR, "edge_id_duplicate", f"边 id 重复：{duplicates}", "edges")

    known = set(node_ids)
    for index, edge in enumerate(edges):
        if not isinstance(edge, Mapping):
            continue
        for field_name in ("from", "to"):
            endpoint = edge.get(field_name)
            if isinstance(endpoint, str) and endpoint not in known:
                push(
                    SEVERITY_ERROR,
                    "edge_endpoint_missing",
                    f"边 {edge.get('edge_id')!r} 的 {field_name} 端点不存在：{endpoint!r}（悬空引用）",
                    f"edges[{index}].{field_name}",
                )
        if edge.get("from") == edge.get("to") and isinstance(edge.get("from"), str):
            push(
                SEVERITY_ERROR,
                "edge_self_loop",
                f"边 {edge.get('edge_id')!r} 是 self-loop（{edge.get('from')!r} → 自身）",
                f"edges[{index}]",
            )

    cycle = basis_cycle(edges)
    if cycle is not None:
        push(
            SEVERITY_ERROR,
            "basis_cycle",
            f"basis 子图成环（反向 DAG 被破坏）：{' → '.join(cycle)}",
            "edges",
        )
    return issues


def validate_network(
    data: Any,
    *,
    expected_session_id: str | None = None,
    expected_network_id: str | None = None,
) -> None:
    """校验整份网络；有任一 error 即抛 :class:`NetworkValidationError`（附全部问题）。"""

    issues = collect_issues(
        data, expected_session_id=expected_session_id, expected_network_id=expected_network_id
    )
    errors = [issue for issue in issues if issue.severity == SEVERITY_ERROR]
    if errors:
        lines = [f"- [{issue.code}] {issue.path}: {issue.message}" for issue in errors]
        raise NetworkValidationError("network.json 结构不合法：\n" + "\n".join(lines))


# ---------------------------------------------------------------------------
# 构造与落盘
# ---------------------------------------------------------------------------


def new_node_id(used: Sequence[str] = ()) -> str:
    """生成未被占用的节点 id（`n-<16 位 hex>`）。"""

    taken = set(used)
    while True:
        candidate = f"n-{token_hex(8)}"
        if candidate not in taken:
            return candidate


def new_edge_id(used: Sequence[str] = ()) -> str:
    """生成未被占用的边 id（`e-<16 位 hex>`）。"""

    taken = set(used)
    while True:
        candidate = f"e-{token_hex(8)}"
        if candidate not in taken:
            return candidate


def new_node(
    *,
    type: str,
    label: str,
    props: Mapping[str, Any] | None = None,
    refs: Sequence[Mapping[str, Any]] | None = None,
    node_id: str | None = None,
    created_at: str | None = None,
    forked_from: Mapping[str, str] | None = None,
    forked_at: str | None = None,
) -> dict[str, Any]:
    """构造并校验一个节点（非法即 :class:`NetworkValidationError`）。"""

    node: dict[str, Any] = {
        "node_id": node_id or new_node_id(),
        "type": type,
        "label": label,
        # P3-3：与 fork 对齐——props/refs 深拷贝，调用方后续改原对象不污染已入网节点
        "props": copy.deepcopy(dict(props or {})),
        "refs": copy.deepcopy([dict(item) for item in (refs or [])]),
        "created_at": created_at or now_iso(),
    }
    if forked_from is not None:
        node["forked_from"] = copy.deepcopy(dict(forked_from))
        node["forked_at"] = forked_at or now_iso()
    issues = node_issues(node, "node")
    if issues:
        raise NetworkValidationError(
            "节点不合法：\n" + "\n".join(f"- [{i.code}] {i.path}: {i.message}" for i in issues)
        )
    return node


def new_edge(
    *,
    rel: str,
    from_node: str,
    to_node: str,
    note: str | None = None,
    edge_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """构造并校验一条边（端点存在性由调用方/整体校验负责）。"""

    edge: dict[str, Any] = {
        "edge_id": edge_id or new_edge_id(),
        "rel": rel,
        "from": from_node,
        "to": to_node,
        "note": note,
        "created_at": created_at or now_iso(),
    }
    issues = edge_issues(edge, "edge")
    if issues:
        raise NetworkValidationError(
            "边不合法：\n" + "\n".join(f"- [{i.code}] {i.path}: {i.message}" for i in issues)
        )
    return edge


def new_network(session_id: str, *, created_at: str | None = None) -> dict[str, Any]:
    """构造一份空网络（`nodes`/`edges` 均为空数组；id 由宿主实体 id 派生）。"""

    network = {
        "schema": SCHEMA,
        "network_id": network_id_for_entity(session_id),
        "session_id": session_id,
        "nodes": [],
        "edges": [],
        "created_at": created_at or now_iso(),
    }
    validate_network(network, expected_session_id=session_id)
    return network


def network_bytes(data: Mapping[str, Any]) -> bytes:
    """落盘字节（UTF-8、缩进 2、尾随换行；sha256 由写入方算）。

    P3-1 序列化护栏：`props` 只接受 JSON 值——`datetime` 等对象、NaN/Infinity 都在这里
    转成结构化 :class:`NetworkValidationError`（而不是裸 TypeError / 写出 `NaN` 非法 JSON）。
    """

    validate_network(data)
    try:
        text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise NetworkValidationError(
            "network.json 无法序列化为 JSON："
            f"{exc}（props 只接受 JSON 值；datetime 等对象请先转字符串，NaN/Infinity 不接受）"
        ) from exc
    return (text + "\n").encode("utf-8")


def read_network_text(entity: Any) -> str:
    """读某个实体的 `files/network.json` 原文（只读；未初始化即报错）。"""

    if not is_entity_ref(entity):
        raise NetworkError(f"entity 必须是实体引用（SessionRef/EntityRef）：{entity!r}")
    path = entity.network_path
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise NetworkMissingError(
            f"网络不存在：{path}（先在 {entity.kind} {entity.entity_id} 上执行 "
            "`sa network init` 显式创建）"
        ) from exc
    except OSError as exc:
        raise NetworkError(f"网络文件不可读：{path}（{exc}）") from exc


def load_network(entity: Any) -> dict[str, Any]:
    """读并校验某个实体的网络（坏结构拒载，非 traceback）。"""

    text = read_network_text(entity)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise NetworkValidationError(f"network.json 不是合法 JSON：{entity.network_path}（{exc}）") from exc
    validate_network(
        data,
        expected_session_id=entity.entity_id,
        expected_network_id=network_id_for_entity(entity.entity_id),
    )
    return dict(data)


def node_summary(node: Mapping[str, Any]) -> dict[str, Any]:
    """节点摘要（视图与 lint 报告共用；不复制 props/refs 大块内容）。"""

    return {
        "node_id": node.get("node_id"),
        "type": node.get("type"),
        "label": node.get("label"),
        "retracted": bool(node.get("retracted", False)),
    }
