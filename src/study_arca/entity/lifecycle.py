"""生命周期：**派生**（只读） + **操作**。

版本链（1.3.0）后生命周期只剩 `active/suspended`：归档/发布语义已由 git commit 取代，
不再有归档输入、归档切片或「整归档自动 archived」。四级实体同规。

规则（顺序即优先级）：

1. `suspended_at` 有值且未恢复 → `suspended`；
2. 否则 → `active`。

派生值**不落卡**（卡里只有 `lifecycle_inputs`），因此「状态只经 CLI 改」的红线翻译成
「只改输入」。本模块有两组入口：

- **纯函数**：:func:`with_suspended` / :func:`with_resumed` —— 只算新卡，不碰磁盘；
- **操作**：:func:`suspend` / :func:`resume` —— 读卡 → 校验状态迁移 →
  :func:`card.write_card`（受管写，卡的字节进 `__files__/manifest.json`，绕过承载层直写会被判
  `file_hash_mismatch`）。

`suspend(note=...)` 可选原因：落卡为 `lifecycle_inputs.suspended_note`（可选键，
0.x 不 bump schema；缺键老卡照常合法），`resume` 一并清除。
"""

from __future__ import annotations

from typing import Any, Mapping

from . import card as card_mod
from .card import now_iso, validate_card
from .component import derive_lifecycle, require_business_entity
from .errors import CardError, LifecycleError
from .kinds import SESSION, EntityKind


LIFECYCLE_VALUES = ("active", "suspended")


_INPUT_FIELDS = ("suspended_at", "suspended_note")


def lifecycle_inputs(card: Mapping[str, Any]) -> dict[str, str | None]:
    """取卡的输入域并归一为 `{suspended_at, suspended_note}`。

    缺失/`null` 域按空处理——老卡（含历史未知 lifecycle 字段）只忽略这些字段。
    """

    raw = card.get("lifecycle_inputs")
    if raw is None:
        return {"suspended_at": None, "suspended_note": None}
    if not isinstance(raw, Mapping):
        raise CardError(f"lifecycle_inputs 必须是对象或 null：{raw!r}")
    return {field: raw.get(field) for field in _INPUT_FIELDS}


def derive(card: Mapping[str, Any]) -> str:
    """`active` / `suspended`（纯函数，不改卡）。"""

    if lifecycle_inputs(card)["suspended_at"]:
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


def suspended_note(card: Mapping[str, Any]) -> str | None:
    """挂起原因（无则 `None`；恢复后不保留历史原因——卡不是事件日志）。"""

    return lifecycle_inputs(card)["suspended_note"]


def _with_inputs(
    card: Mapping[str, Any], kind: EntityKind, **changes: str | None
) -> dict[str, Any]:
    """把输入域改动写进卡并整体校验（不改磁盘）。

    空值口径：`suspended_at` 恒在（`null` 表示「未挂起」，新卡形状不变）；
    `suspended_note` 只在有值时出现，清空即**删键**（避免 `suspended_note: null`
    这种无信息噪音写进新卡的默认字节）。
    """

    raw = card.get("lifecycle_inputs")
    inputs: dict[str, Any] = (
        {key: raw[key] for key in _INPUT_FIELDS if key in raw}
        if isinstance(raw, Mapping)
        else {"suspended_at": None}
    )
    inputs.setdefault("suspended_at", None)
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
    """恢复：清除 `suspended_at` 与挂起原因。"""

    if not is_suspended(card):
        return dict(card)
    return _with_inputs(card, kind, suspended_at=None, suspended_note=None)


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
        "card_path": str(entity.card_path),
    }
    if kind.name == "session":
        payload["session_id"] = entity.entity_id
    return payload


def _apply(entity: Any, transform: Any) -> dict[str, Any]:
    """公共流程：读卡 → 算新卡 → 有变化才受管写。"""

    kind = _entity_kind(entity)
    card = card_mod.load_card(entity)
    previous = derive(card)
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
        entity, lambda card: with_suspended(card, at, kind=kind, note=text)
    )


def resume(entity: Any) -> dict[str, Any]:
    """恢复挂起（未挂起时幂等返回 `changed=False`）。"""

    require_business_entity(entity, action="resume")
    kind = _entity_kind(entity)
    return _apply(entity, lambda card: with_resumed(card, kind=kind))


__all__ = [
    "LIFECYCLE_VALUES",
    "derive",
    "derive_entity",
    "is_suspended",
    "lifecycle_inputs",
    "resume",
    "suspend",
    "suspended_note",
    "with_resumed",
    "with_suspended",
]
