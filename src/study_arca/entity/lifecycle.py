"""生命周期：**派生**（只读） + **操作**（P3.2 补齐，受管写卡）。

设计权威：01 §2.9「归档替代闭合」——v0/v4 的「闭合」（结构判据：事件全处置 + 冻结快照）
退役，生命周期简化为 `active/suspended/archived` + 归档版本链。四级实体同规（P2.5）。

规则（顺序即优先级）：

1. `archived_at` 有值 → `archived`（归档是「这些内容可以拿去用」的切片声明，不是终点）；
2. `suspended_at` 有值且未恢复 → `suspended`；
3. 否则 → `active`。

派生值**不落卡**（卡里只有 `lifecycle_inputs`），因此「状态只经 CLI 改」的红线翻译成
「只改输入」。本模块有两组入口：

- **纯函数**（P2.2 起的公开面）：:func:`with_suspended` / :func:`with_resumed` /
  :func:`with_archived` —— 只算新卡，不碰磁盘；
- **操作**（P3.2）：:func:`suspend` / :func:`resume` / :func:`archive_inputs` /
  :func:`clear_archive_inputs` —— 读卡 → 校验状态迁移 → :func:`card.write_card`
  （受管写，卡的字节进 `files/manifest.json`，绕过承载层直写会被判 `file_hash_mismatch`）。

状态迁移口径（P3.2 裁定）：

| 操作 | active | suspended | archived |
|---|---|---|---|
| suspend | ✓ | 幂等（保留首次时间与原因） | **拒**（归档态优先，沿 P2.2 口径） |
| resume | 幂等 | ✓ | **拒**（归档态优先） |
| archive_inputs | ✓ | ✓（archived 压过 suspended，不丢弃挂起输入） | 幂等（保留首次归档时间） |
| clear_archive_inputs | 幂等 | 清归档输入（仍 suspended） | ✓（同时把 `archive.current` 置空） |

`suspend(note=...)` 可选原因：落卡为 `lifecycle_inputs.suspended_note`（**可选键**，
0.x 不 bump schema；缺键老卡照常合法），`resume`/`clear_archive_inputs` 一并清除。
为什么不复用 `note` 一个总名：归档原因已经落在切片 `note` 里（P2.4），两处语义不同，
分开命名才不会让「挂起原因」被归档切片覆盖。
"""

from __future__ import annotations

from typing import Any, Mapping

from . import card as card_mod
from .card import now_iso, validate_card
from .component import derive_lifecycle, require_business_entity
from .errors import CardError, LifecycleError
from .kinds import SESSION, EntityKind

#: 三个生命周期取值（派生结果，不落盘）
LIFECYCLE_VALUES = ("active", "suspended", "archived")

#: 三个输入域（`suspended_note` 是可选的业务注记，缺键 = 无）
_INPUT_FIELDS = ("suspended_at", "archived_at", "suspended_note")


def lifecycle_inputs(card: Mapping[str, Any]) -> dict[str, str | None]:
    """取卡的输入域并归一为 `{suspended_at, archived_at, suspended_note}`。

    缺失/`null` 域按空处理——老卡（无 `suspended_note` 键）读出来是 `None`。
    """

    raw = card.get("lifecycle_inputs")
    if raw is None:
        return {"suspended_at": None, "archived_at": None, "suspended_note": None}
    if not isinstance(raw, Mapping):
        raise CardError(f"lifecycle_inputs 必须是对象或 null：{raw!r}")
    return {field: raw.get(field) for field in _INPUT_FIELDS}


def derive(card: Mapping[str, Any]) -> str:
    """`active` / `suspended` / `archived`（纯函数，不改卡）。"""

    inputs = lifecycle_inputs(card)
    if inputs["archived_at"]:
        return "archived"
    if inputs["suspended_at"]:
        return "suspended"
    return "active"


def derive_entity(entity: Any) -> str:
    """实体生命周期（组件沿 parent 链派生自宿主；普通实体读自身卡）。

    与 :func:`derive` 的分工：`derive(card)` 是纯卡函数；本函数需要实体上下文
    （组件卡不存 lifecycle_inputs，得沿 parent 找宿主）。
    """

    return derive_lifecycle(entity)


def is_suspended(card: Mapping[str, Any]) -> bool:
    return lifecycle_inputs(card)["suspended_at"] is not None


def is_archived(card: Mapping[str, Any]) -> bool:
    return lifecycle_inputs(card)["archived_at"] is not None


def suspended_note(card: Mapping[str, Any]) -> str | None:
    """挂起原因（无则 `None`；恢复后不保留历史原因——卡不是事件日志）。"""

    return lifecycle_inputs(card)["suspended_note"]


def _with_inputs(
    card: Mapping[str, Any], kind: EntityKind, **changes: str | None
) -> dict[str, Any]:
    """把输入域改动写进卡并整体校验（不改磁盘）。

    空值口径：`suspended_at` / `archived_at` 恒在（`null` 表示「未挂起/未归档」，
    P2.2 起的卡形状不变）；`suspended_note` 只在有值时出现，清空即**删键**
    （避免 `suspended_note: null` 这种无信息噪音写进新卡的默认字节）。
    """

    raw = card.get("lifecycle_inputs")
    inputs: dict[str, Any] = (
        dict(raw) if isinstance(raw, Mapping) else {"suspended_at": None, "archived_at": None}
    )
    inputs.setdefault("suspended_at", None)
    inputs.setdefault("archived_at", None)
    for field, value in changes.items():
        if field == "suspended_note" and value is None:
            inputs.pop(field, None)
        else:
            inputs[field] = value
    updated = dict(card)
    updated["lifecycle_inputs"] = inputs
    validate_card(updated, kind)
    return updated


def with_suspended(
    card: Mapping[str, Any],
    at: str | None = None,
    *,
    kind: EntityKind = SESSION,
    note: str | None = None,
) -> dict[str, Any]:
    """挂起：写 `suspended_at`（幂等——已挂起时保留首次挂起时间与原因）。"""

    if is_suspended(card):
        return dict(card)
    return _with_inputs(
        card, kind, suspended_at=at or now_iso(), suspended_note=note
    )


def with_resumed(card: Mapping[str, Any], *, kind: EntityKind = SESSION) -> dict[str, Any]:
    """恢复：清除 `suspended_at` 与挂起原因（归档输入不受影响）。"""

    if not is_suspended(card):
        return dict(card)
    return _with_inputs(card, kind, suspended_at=None, suspended_note=None)


def with_archived(
    card: Mapping[str, Any], at: str | None = None, *, kind: EntityKind = SESSION
) -> dict[str, Any]:
    """归档：写 `archived_at`（幂等——保留首次归档时间；不丢弃既有的挂起输入）。"""

    if is_archived(card):
        return dict(card)
    return _with_inputs(card, kind, archived_at=at or now_iso())


def with_unarchived(
    card: Mapping[str, Any], *, kind: EntityKind = SESSION
) -> dict[str, Any]:
    """撤销归档输入：清 `archived_at` + 归档指针（`archive.versions` 与切片一律保留）。

    为什么连 `archive.current` 一起置空：`current` 的语义是「当前可用结论切片」，
    撤销归档却留着指针会让卡自相矛盾（派生 active + 「当前可用切片 v2」）。置空是
    **指针**级撤销，不是历史重写：`versions` 列表与 `files/archive/vN.json` 一律不动。
    """

    if not is_archived(card) and not (card.get("archive") or {}).get("current"):
        return dict(card)
    updated = _with_inputs(card, kind, archived_at=None)
    archive = card.get("archive")
    if isinstance(archive, Mapping) and archive.get("current") is not None:
        cleared = dict(archive)
        cleared["current"] = None
        updated["archive"] = cleared
        validate_card(updated, kind)
    return updated


# ---------------------------------------------------------------------------
# 操作面（P3.2）：读卡 → 校验迁移 → 受管写卡
# ---------------------------------------------------------------------------


def _entity_kind(entity: Any) -> EntityKind:
    return card_mod.kind_spec_for(entity)


def _receipt(
    entity: Any,
    kind: EntityKind,
    *,
    previous: str,
    card: Mapping[str, Any],
    changed: bool,
) -> dict[str, Any]:
    inputs = lifecycle_inputs(card)
    payload: dict[str, Any] = {
        "kind": kind.name,
        "entity_id": entity.entity_id,
        "lifecycle": derive(card),
        "previous_lifecycle": previous,
        "changed": changed,
        "suspended_at": inputs["suspended_at"],
        "suspended_note": inputs["suspended_note"],
        "archived_at": inputs["archived_at"],
        "archive_current": (card.get("archive") or {}).get("current"),
        "card_path": str(entity.card_path),
    }
    if kind.name == "session":
        payload["session_id"] = entity.entity_id
    return payload


def _apply(
    entity: Any, transform: Any, *, action: str, forbidden_when_archived: bool
) -> dict[str, Any]:
    """公共流程：读卡 → （归档态拒绝）→ 算新卡 → 有变化才受管写。"""

    kind = _entity_kind(entity)
    card = card_mod.load_card(entity)
    previous = derive(card)
    if forbidden_when_archived and is_archived(card):
        raise LifecycleError(
            f"{kind.label} {entity.entity_id} 已归档（archived_at="
            f"{lifecycle_inputs(card)['archived_at']}）：归档态优先，拒绝 {action}。"
            f"归档是「这些内容可以拿去用」的切片声明；要重新纳入演进，先用 "
            f"clear_archive_inputs（库 API）撤销归档输入（切片与版本链保留）"
        )
    updated = transform(card)
    changed = updated != dict(card)
    if changed:
        card_mod.write_card(entity, updated)
    return _receipt(entity, kind, previous=previous, card=updated, changed=changed)


def suspend(
    entity: Any, *, note: str | None = None, at: str | None = None
) -> dict[str, Any]:
    """挂起实体（已挂起时幂等返回 `changed=False`，保留首次时间与原因）。"""

    require_business_entity(entity, action="suspend")
    kind = _entity_kind(entity)
    if note is not None and not str(note).strip():
        raise LifecycleError("suspend 的 --note 不能是空白字符串（不要给就省略）")
    text = str(note).strip() if note is not None else None
    return _apply(
        entity,
        lambda card: with_suspended(card, at, kind=kind, note=text),
        action="suspend",
        forbidden_when_archived=True,
    )


def resume(entity: Any) -> dict[str, Any]:
    """恢复挂起（未挂起时幂等返回 `changed=False`；归档实体拒绝）。"""

    require_business_entity(entity, action="resume")
    kind = _entity_kind(entity)
    return _apply(
        entity,
        lambda card: with_resumed(card, kind=kind),
        action="resume",
        forbidden_when_archived=True,
    )


def archive_inputs(entity: Any, *, at: str | None = None) -> dict[str, Any]:
    """置归档输入（`archived_at`）——底层生命周期输入操作，不发切片。

    消费方要的是「切片」请走 `archive.publish`（P2.4）；本操作只改派生输入，
    用于「先声明归档状态、稍后补切片」或迁移期对齐。
    """

    kind = _entity_kind(entity)
    require_business_entity(entity, action="archive_inputs")
    return _apply(
        entity,
        lambda card: with_archived(card, at, kind=kind),
        action="archive_inputs",
        forbidden_when_archived=False,
    )


def clear_archive_inputs(entity: Any) -> dict[str, Any]:
    """撤销归档输入：清 `archived_at` 与 `archive.current`（版本链与切片一律保留）。

    这是「不再声明当前可用切片」的显式动作，不是历史重写：`archive.versions` 不动，
    `files/archive/vN.json` 一个字节都不删（不可变链）。
    """

    kind = _entity_kind(entity)
    require_business_entity(entity, action="clear_archive_inputs")
    return _apply(
        entity,
        lambda card: with_unarchived(card, kind=kind),
        action="clear_archive_inputs",
        forbidden_when_archived=False,
    )


__all__ = [
    "LIFECYCLE_VALUES",
    "archive_inputs",
    "clear_archive_inputs",
    "derive",
    "derive_entity",
    "is_archived",
    "is_suspended",
    "lifecycle_inputs",
    "resume",
    "suspend",
    "suspended_note",
    "with_archived",
    "with_resumed",
    "with_suspended",
    "with_unarchived",
]
