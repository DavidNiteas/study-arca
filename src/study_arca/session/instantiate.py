"""instantiate 门面（P2.5：实现已上提 :mod:`study_arca.entity.instantiate`）。

保留 P2.2 公开面：`instantiate(project, ...)` 默认建 session；`add_child_session` 不变；
`_part_dirname` / `_substrate` 等内部名仍按原路径可访问（测试与历史调用方依赖）。
"""

from __future__ import annotations

from typing import Any

from ..entity import instantiate as _impl
from ..entity.instantiate import (
    CARD_MEDIA_TYPE,
    _part_dirname,
    _slug_from,
    _substrate,
    add_child_session,
    add_component,
)
from ..entity.kinds import SESSION


def instantiate(project: Any, **kwargs: Any) -> dict[str, Any]:
    """按已注册模板实例化一个 session（P2.2 公开面；kind 固定 session）。"""

    kwargs["kind"] = SESSION
    return _impl.instantiate(project, **kwargs)


__all__ = [
    "CARD_MEDIA_TYPE",
    "add_child_session",
    "add_component",
    "instantiate",
    "_part_dirname",
    "_slug_from",
    "_substrate",
]
