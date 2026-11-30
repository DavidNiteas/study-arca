"""叙事级查询门面（P2.5：实现在 :mod:`study_arca.entity.query`）。"""

from __future__ import annotations

from typing import Any

from ..entity.kinds import EntityKind
from ..entity.kinds import kind_for_name
from ..entity.query import list_entities as _list_entities
from ..entity.query import show_entity as _show_entity


def list_entities(project: Any, kind: str | EntityKind) -> dict[str, Any]:
    target = kind if isinstance(kind, EntityKind) else kind_for_name(kind)
    return _list_entities(project, target)


def show_entity(entity: Any) -> dict[str, Any]:
    return _show_entity(entity)


__all__ = ["list_entities", "show_entity"]
