"""生命周期派生：**只存输入，不存派生值**（无闭合判据）。

设计权威：01 §2.9「归档替代闭合」——v0/v4 的「闭合」（结构判据：事件全处置 + 冻结快照）
退役，生命周期简化为 `active/suspended/archived` + 归档版本链。四级实体同规（P2.5）。

规则（顺序即优先级）：

1. `archived_at` 有值 → `archived`（归档是「这些内容可以拿去用」的切片声明，不是终点）；
2. `suspended_at` 有值且未恢复 → `suspended`；
3. 否则 → `active`。

派生值**不落卡**（卡里只有 `lifecycle_inputs`），因此「状态只经 CLI 改」的红线翻译成
「只改输入」——:func:`with_suspended` / :func:`with_resumed` / :func:`with_archived`
是唯一合法的输入变更，且都做完整卡校验。
"""

from __future__ import annotations

from typing import Any, Mapping

from .card import now_iso, validate_card
from .errors import CardError
from .kinds import SESSION, EntityKind

#: 三个生命周期取值（派生结果，不落盘）
LIFECYCLE_VALUES = ("active", "suspended", "archived")


def lifecycle_inputs(card: Mapping[str, Any]) -> dict[str, str | None]:
    """取卡的输入域并归一为 `{suspended_at, archived_at}`（缺失/`null` 域按空处理）。"""

    raw = card.get("lifecycle_inputs")
    if raw is None:
        return {"suspended_at": None, "archived_at": None}
    if not isinstance(raw, Mapping):
        raise CardError(f"lifecycle_inputs 必须是对象或 null：{raw!r}")
    return {
        "suspended_at": raw.get("suspended_at"),
        "archived_at": raw.get("archived_at"),
    }


def derive(card: Mapping[str, Any]) -> str:
    """`active` / `suspended` / `archived`（纯函数，不改卡）。"""

    inputs = lifecycle_inputs(card)
    if inputs["archived_at"]:
        return "archived"
    if inputs["suspended_at"]:
        return "suspended"
    return "active"


def is_suspended(card: Mapping[str, Any]) -> bool:
    return lifecycle_inputs(card)["suspended_at"] is not None


def is_archived(card: Mapping[str, Any]) -> bool:
    return lifecycle_inputs(card)["archived_at"] is not None


def _with_inputs(
    card: Mapping[str, Any], kind: EntityKind, **changes: str | None
) -> dict[str, Any]:
    updated = dict(card)
    inputs = lifecycle_inputs(card)
    inputs.update(changes)
    updated["lifecycle_inputs"] = inputs
    validate_card(updated, kind)
    return updated


def with_suspended(
    card: Mapping[str, Any], at: str | None = None, *, kind: EntityKind = SESSION
) -> dict[str, Any]:
    """挂起：写 `suspended_at`（幂等——已挂起时保留首次挂起时间）。"""

    if is_suspended(card):
        return dict(card)
    return _with_inputs(card, kind, suspended_at=at or now_iso())


def with_resumed(
    card: Mapping[str, Any], *, kind: EntityKind = SESSION
) -> dict[str, Any]:
    """恢复：清除 `suspended_at`（挂起输入的唯一合法撤销；归档输入不受影响）。"""

    if not is_suspended(card):
        return dict(card)
    return _with_inputs(card, kind, suspended_at=None)


def with_archived(
    card: Mapping[str, Any], at: str | None = None, *, kind: EntityKind = SESSION
) -> dict[str, Any]:
    """归档：写 `archived_at`（幂等——保留首次归档时间）。"""

    if is_archived(card):
        return dict(card)
    return _with_inputs(card, kind, archived_at=at or now_iso())
