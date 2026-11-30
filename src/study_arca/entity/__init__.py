"""四级实体（session/section/chapter/book）的共用机器（P2.5）。

一个通用实现 + 四个类型常量（:mod:`.kinds`）：卡（:mod:`.card`）、生命周期
（:mod:`.lifecycle`）、实例化（:mod:`.instantiate`）、归档（:mod:`.archive`）、
查询（:mod:`.query`）、跨级引用（:mod:`.cites`）只写一份。

P2.2/P2.3/P2.4 的 session 公开面保留在 :mod:`study_arca.session.*`（门面，逐名再导出），
叙事级门面在 :mod:`study_arca.narrative.*`。
"""

from __future__ import annotations

from .kinds import (
    ABSTRACT_PART,
    ARCHIVE_PART,
    BODY_PART,
    BOOK,
    CHAPTER,
    CITE_TARGET_KINDS,
    KINDS,
    NARRATIVE_KINDS,
    NARRATIVE_SKELETON_PARTS,
    SECTION,
    SESSION,
    SESSION_BODY_PARTS,
    SESSION_SKELETON_PARTS,
    EntityKind,
    kind_for_entity_id,
    kind_for_name,
    kind_for_schema,
)

__all__ = [
    "ABSTRACT_PART",
    "ARCHIVE_PART",
    "BODY_PART",
    "BOOK",
    "CHAPTER",
    "CITE_TARGET_KINDS",
    "KINDS",
    "NARRATIVE_KINDS",
    "NARRATIVE_SKELETON_PARTS",
    "SECTION",
    "SESSION",
    "SESSION_BODY_PARTS",
    "SESSION_SKELETON_PARTS",
    "EntityKind",
    "kind_for_entity_id",
    "kind_for_name",
    "kind_for_schema",
]
