"""叙事级 instantiate 门面（P2.5：实现在 :mod:`study_arca.entity.instantiate`）。

`kind` 取 `section` / `chapter` / `book`（或 :class:`study_arca.entity.kinds.EntityKind`）。
落点：项目根页下的一级实体（`<project>/<sec-…>/`，与 session 同层）。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..entity import instantiate as _impl
from ..entity.kinds import EntityKind
from ..entity.kinds import kind_for_name


def instantiate(
    project: Any,
    *,
    kind: str | EntityKind,
    template_id: str | None = None,
    title: str,
    slug: str | None = None,
    template_version: str | None = None,
    cites: Sequence[Mapping[str, Any]] | None = None,
    date: Any = None,
) -> dict[str, Any]:
    """按已注册叙事级模板实例化 section/chapter/book（模板 → Page 子树 + 卡）。

    `template_id=None`（P3.3 W3）：按元类骨架直接实例化（不查模板注册表）——
    chapter/book「不发模板（永缓）」、section 性质由持有拓扑决定（A19 §2.10.5）。
    """

    target = kind if isinstance(kind, EntityKind) else kind_for_name(kind)
    return _impl.instantiate(
        project,
        template_id=template_id,
        title=title,
        slug=slug,
        template_version=template_version,
        cites=cites,
        date=date,
        kind=target,
    )


__all__ = ["instantiate"]
