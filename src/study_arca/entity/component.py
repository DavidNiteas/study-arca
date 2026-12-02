"""组件 session（P3.1R · A19 §2.10.4）：身份、透明性、双向 lifecycle 铁律。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.10.4；全稿
`research/p3-lineage-redesign.md` §四。

**组件 session = 组件模板铺出的 session-like：无自身业务身份（继承宿主），有内部自治。**
与 Rust 所有权同构：归属宿主、随宿主同步、禁止手动操作。

- **身份即模板**：组件模板声明 `component: true`（模板 JSON 字段）→ 铺出的实体自动为
  组件；不加实体类型。离线身份判定用 `cmp-` 前缀（注册规则把该前缀钉死为组件角色，
  模板被移走/改名也不会让组件获得生命周期操作能力）。
- **透明性**：业务视图/查询/覆盖矩阵对组件**感知不到**（不是「排除」，是继承父身份）
  ——装配点：`entity.query` / `views` 的实体清点跳过组件卡。
- **双向 lifecycle 铁律**（派生式）：
  1. 任何时刻不得直接修改组件生命周期（无例外通道）；
  2. 组件卡**不存** `lifecycle_inputs`，状态 = 沿 `parent` 链取宿主（同步靠结构不靠纪律）；
  3. lifecycle 命令对组件报错并引导「对宿主操作」（无操作对象，不是 deny 名单）；
  4. check 加 fail 级：组件卡出现 `lifecycle_inputs` 即违规。
"""

from __future__ import annotations

from typing import Any, Mapping

from . import card as card_mod
from .errors import CardError, LifecycleError

#: 组件模板 id 前缀（注册规则：cmp- ⇒ role=component）
COMPONENT_TEMPLATE_PREFIX = "cmp-"
#: parent 链最大深度（防坏数据成环把派生拖死）
MAX_PARENT_DEPTH = 32


def is_component_template_id(template_id: object) -> bool:
    return isinstance(template_id, str) and template_id.startswith(
        COMPONENT_TEMPLATE_PREFIX
    )


def is_component_card(card: Mapping[str, Any]) -> bool:
    """卡是否属于组件 session（身份即模板：`cmp-` 前缀 ↔ component 角色，注册期互锁）。"""

    if not isinstance(card, Mapping):
        return False
    return is_component_template_id(card.get("template_id"))


def is_component_entity(entity: Any) -> bool:
    try:
        card = card_mod.load_card(entity)
    except CardError:
        return False
    return is_component_card(card)


def is_component_ref(entity: Any) -> bool:
    """实体引用是否指向组件 session（P3.3 W9 公开助手）。

    **第三方脚本判断组件请用本助手（或 :func:`is_component_card`），不要扫目录猜**：
    组件与业务 session 同层（`<宿主>/ses-…`），目录遍历看得见它，只有卡（`template_id`
    的 `cmp-` 前缀）能判定身份。卡不可读时返回 ``False``（保守：不把坏数据当组件）。
    """

    return is_component_entity(entity)


def host_of(card: Mapping[str, Any]) -> str:
    """组件卡的宿主 session id（`parent.session_id`）；不是组件/没有 parent 即抛错。"""

    parent = card.get("parent")
    if not isinstance(parent, Mapping) or not isinstance(parent.get("session_id"), str):
        raise CardError(
            f"组件卡没有 parent 宿主：template={card.get('template_id')!r}"
            "（组件只能随宿主存在）"
        )
    return parent["session_id"]


def _resolve_host_card(entity: Any, card: Mapping[str, Any]) -> dict[str, Any]:
    from .. import refs

    project = getattr(entity, "project_ref", None)
    if project is None:
        raise CardError(
            f"组件 {entity.entity_id} 缺少所属项目，无法沿 parent 链取宿主状态"
        )
    host = refs.resolve_entity(host_of(card), project=project)
    return card_mod.load_card(host)


def derive_lifecycle(entity: Any) -> str:
    """实体生命周期：普通实体读自身卡；组件沿 parent 链取宿主（可多级组件）。

    组件卡不存 lifecycle 输入，所以「同步」是结构事实——宿主一改，组件派生值随之改变。
    """

    from .lifecycle import derive as derive_card

    card = card_mod.load_card(entity)
    depth = 0
    seen: set[str] = set()
    while is_component_card(card):
        host_id = host_of(card)
        if host_id in seen or depth >= MAX_PARENT_DEPTH:
            raise LifecycleError(
                f"组件 parent 链异常（成环或过深）：{entity.entity_id} → {host_id}"
            )
        seen.add(host_id)
        depth += 1
        card = _resolve_host_card(entity, card)
    return derive_card(card)


def require_business_entity(entity: Any, *, action: str, error_cls: type[Exception] | None = None) -> None:
    """lifecycle/归档/cite 的组件闸门：组件无业务身份，操作对象是宿主。

    文案沿 §2.10.4 铁律 3：不是 deny（被禁止），是**无操作对象**——语义对象是业务身份。
    """

    try:
        card = card_mod.load_card(entity)
    except CardError:
        return
    if not is_component_card(card):
        return
    host = host_of(card)
    exc_type = error_cls or LifecycleError
    raise exc_type(
        f"{entity.entity_id} 是组件 session（继承宿主身份），没有自己的生命周期/归档对象："
        f"请对宿主 {host} 执行 {action}（组件随宿主同步，状态派生自宿主）"
    )


__all__ = [
    "COMPONENT_TEMPLATE_PREFIX",
    "MAX_PARENT_DEPTH",
    "derive_lifecycle",
    "host_of",
    "is_component_card",
    "is_component_entity",
    "is_component_ref",
    "is_component_template_id",
    "require_business_entity",
]
