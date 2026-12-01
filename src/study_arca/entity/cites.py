"""跨级引用（`cites[]`）的方向/存在性检查与构造辅助（P2.5 任务③）。

设计权威：01 §2.9.3 四级同构 + 02 P2.5 ③（book→chapter→section→session **单向**）。

**两层不变量**：

1. **方向（严格向下链）**：section→{session}、chapter→{section,session}、
   book→{chapter,section,session}——允许目标取自宿主常量 `allowed_cite_kinds`，
   同级/向上/被引（book）一律拒绝。结构校验在
   :func:`study_arca.entity.card.validate_cites`（纯函数）。
2. **单向性**：引用只写在本级卡上（叙事级卡的 `cites[]`），下级卡白名单里根本没有
   反向字段（写 `cited_by` 之类会被卡校验拒绝），不需要下级配合。
3. **存在性**：本模块负责（卡校验不能读文件系统）。

跨项目引用：条目可带 `project_id`（A18 允许叙事实体引用跨项目 session）。缺省 = 本项目；
带别的 `project_id` 时在**同一 Space** 下按 `project_id/entity_id` 定位。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .. import refs
from ..refs import ProjectRef
from . import card as card_mod
from .card import kind_spec_for_schema, validate_cites
from .errors import NarrativeError
from .kinds import KINDS, SESSION, EntityKind


def _host_kind(card: Mapping[str, Any], host_kind: EntityKind | str | None) -> EntityKind:
    if isinstance(host_kind, EntityKind):
        return host_kind
    if isinstance(host_kind, str):
        return KINDS[host_kind]
    return kind_spec_for_schema(card.get("schema"))


def _exists(
    kind: str, entity_id: str, project_ref: ProjectRef | None, project_id: str | None
) -> bool:
    if project_ref is None:
        return False
    if project_id is None or project_id == project_ref.project_id:
        root = project_ref.root
        if not root.is_dir():
            return False
        if any(path.name == entity_id for path in refs.iter_entity_dirs(root, kind)):
            return True
        return (root / entity_id / "files" / refs.ENTITY_CARD_FILES[kind]).is_file()
    other = project_ref.space_ref.root / project_id
    return (other / entity_id / "files" / refs.ENTITY_CARD_FILES[kind]).is_file()


def check(
    card: Mapping[str, Any],
    project_ref: ProjectRef | None,
    host_kind: EntityKind | str | None = None,
) -> list[str]:
    """返回 `cites` 的方向/存在性问题清单（空 = 全部成立）。只诊断，不抛异常。"""

    entries = card.get("cites")
    if not entries:
        return []
    if project_ref is None:
        return ["[refs_unchecked] 实体无所属项目，跳过 cites 存在性检查（无法定位 Space/项目）"]
    kind = _host_kind(card, host_kind)
    issues: list[str] = []
    for index, entry in enumerate(entries):
        target_kind = entry.get("kind")
        entity_id = entry.get("id")
        project_id = entry.get("project_id")
        if target_kind not in kind.allowed_cite_kinds:
            issues.append(
                f"cites[{index}] 不能指向 {target_kind!r}："
                f"{kind.name} 只允许 {'/'.join(kind.allowed_cite_kinds)}（严格向下链）"
            )
            continue
        if not _exists(target_kind, entity_id, project_ref, project_id):
            where = project_id or project_ref.project_id
            issues.append(
                f"cites[{index}] 指向的 {target_kind} 不存在：{entity_id}（项目 {where}）"
                "——跨级引用只能指向真实存在的下级实体，且不持有反向引用"
            )
    return issues


def normalize(
    project: ProjectRef,
    cites: Sequence[Mapping[str, Any]] | None,
    host_kind: EntityKind | str = SESSION,
) -> list[dict[str, Any]]:
    """校验并归一 `--cite` 条目（方向 + 结构 + 存在性；不成立即拒）。"""

    if not cites:
        return []
    kind = _host_kind({}, host_kind)
    entries = [dict(entry) for entry in cites]
    validate_cites(entries, kind)
    issues = check({"cites": entries, "schema": kind.card_schema}, project, kind)
    blocking = [item for item in issues if not item.startswith("[refs_unchecked]")]
    if blocking:
        raise NarrativeError(
            "跨级引用不成立（方向/存在性校验失败）：\n- " + "\n- ".join(blocking)
        )
    return entries


def parse_specs(specs: Sequence[str] | None) -> list[dict[str, Any]]:
    """把 CLI 的 `kind:id[:project_id]` 文本解析成 cites 条目（未做方向/存在性检查）。"""

    entries: list[dict[str, Any]] = []
    for raw in specs or ():
        if not isinstance(raw, str) or ":" not in raw:
            raise NarrativeError(
                f"--cite 写法应为 <kind>:<id>[:<project_id>]：{raw!r}"
                "（kind ∈ session/section/chapter）"
            )
        pieces = raw.split(":")
        if len(pieces) not in (2, 3):
            raise NarrativeError(
                f"--cite 写法应为 <kind>:<id>[:<project_id>]：{raw!r}"
            )
        kind, entity_id = pieces[0].strip(), pieces[1].strip()
        project_id = pieces[2].strip() if len(pieces) == 3 else None
        entry = {"kind": kind, "id": entity_id, "note": None}
        if project_id:
            entry["project_id"] = project_id
        entries.append(entry)
    return entries


# ---------------------------------------------------------------------------
# 修订原语（P3.2 承接 P2.5 P3-3：cites 不再「创建期冻结」）
# ---------------------------------------------------------------------------


def _identity(entry: Mapping[str, Any]) -> tuple[str, str, str | None]:
    """引用的身份三元组（`kind + id + project_id`）；`note` 不是身份。"""

    return (
        entry.get("kind"),
        entry.get("id"),
        entry.get("project_id"),
    )


def _require_narrative(entity: Any) -> tuple[Any, Any]:
    kind = card_mod.kind_spec_for(entity)
    if not kind.supports_cites:
        raise NarrativeError(
            f"{kind.name} 卡没有 cites 字段：跨级引用只在叙事级（section/chapter/book）"
            "；session 的对外引用走归档切片（cite/fork）"
        )
    return kind, card_mod.load_card(entity)


def add(
    entity: Any,
    specs: Sequence[str] | None,
    *,
    note: str | None = None,
) -> dict[str, Any]:
    """**追加式**修改卡的 `cites[]`：本条命令只加不删（删除用 :func:`remove`）。

    校验与创建期同一套（结构 + 方向 + 目标存在性），所以「加进来的引用一定成立」；
    已存在的同一引用（kind+id+project_id）拒绝并提示——重复条目没有语义，只会让
    下游按条数统计时虚高。
    """

    kind, card = _require_narrative(entity)
    project = getattr(entity, "project_ref", None)
    entries = normalize(project, parse_specs(specs), host_kind=kind)
    if not entries:
        raise NarrativeError(
            f"{kind.name} cite-add 至少给一个 --cite <kind>:<id>[:<project_id>]"
        )
    existing = {_identity(entry) for entry in card.get("cites") or []}
    added: list[dict[str, Any]] = []
    for entry in entries:
        identity = _identity(entry)
        if identity in existing:
            raise NarrativeError(
                f"cite 已存在：{entry['kind']}:{entry['id']}"
                f"{':' + entry['project_id'] if entry.get('project_id') else ''}"
                "（同一引用只登记一次；要改说明请先 cite-remove 再加）"
            )
        if note is not None:
            entry["note"] = note
        existing.add(identity)
        added.append(entry)
    updated = dict(card)
    updated["cites"] = list(card.get("cites") or []) + added
    card_mod.write_card(entity, updated)
    return {
        "kind": kind.name,
        "entity_id": entity.entity_id,
        "cites": updated["cites"],
        "count": len(updated["cites"]),
        "added": added,
        "removed": [],
        "card_path": str(entity.card_path),
    }


def remove(entity: Any, specs: Sequence[str] | None) -> dict[str, Any]:
    """删除卡的 `cites[]` 条目（**不做存在性检查**——目标没了也必须能删掉坏引用）。

    方向结构仍校验（防手写 `cited_by` 之类塞进来）；匹配键 = `kind+id+project_id`。
    """

    kind, card = _require_narrative(entity)
    entries = parse_specs(specs)
    if not entries:
        raise NarrativeError(
            f"{kind.name} cite-remove 至少给一个 --cite <kind>:<id>[:<project_id>]"
        )
    removable = {_identity(entry) for entry in entries}
    validate_cites(entries, kind)
    current = list(card.get("cites") or [])
    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for entry in current:
        if _identity(entry) in removable:
            removed.append(entry)
        else:
            kept.append(entry)
    missing = removable - {_identity(entry) for entry in removed}
    if missing:
        listing = ", ".join(
            f"{item[0]}:{item[1]}{':' + item[2] if item[2] else ''}" for item in sorted(missing)
        )
        raise NarrativeError(
            f"卡里没有这些 cites 条目，无法删除：{listing}（现有："
            + (
                ", ".join(
                    f"{entry['kind']}:{entry['id']}" for entry in current
                )
                or "（空）"
            )
            + "）"
        )
    if not removed:
        raise NarrativeError(f"{kind.name} 的 cites 没有变化（没有匹配到要删除的条目）")
    updated = dict(card)
    updated["cites"] = kept
    card_mod.write_card(entity, updated)
    return {
        "kind": kind.name,
        "entity_id": entity.entity_id,
        "cites": kept,
        "count": len(kept),
        "added": [],
        "removed": removed,
        "card_path": str(entity.card_path),
    }
