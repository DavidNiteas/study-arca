"""四级实体（session/section/chapter/book）的共用机器（P2.5）。

一个通用实现 + 四个类型常量（:mod:`.kinds`）：卡（:mod:`.card`）、生命周期
（:mod:`.lifecycle`）、实例化（:mod:`.instantiate`）、归档（:mod:`.archive`）、
查询（:mod:`.query`）、跨级引用（:mod:`.cites`）只写一份；Page 级操作原语在
:mod:`.page`（File 挂载 / 正文受管写）。

P2.2/P2.3/P2.4 的 session 公开面保留在 :mod:`study_arca.session.*`（门面，逐名再导出），
叙事级门面在 :mod:`study_arca.narrative.*`。

**组件判定（P3.3 W9）**：第三方脚本判断「这是不是组件」请用
:func:`is_component_card`（有卡）或 :func:`is_component_ref`（有实体引用），
**不要扫目录**——组件与业务 session 同层，目录遍历看得见它。
"""

from __future__ import annotations

from .component import is_component_card, is_component_ref
from .kinds import (
    ABSTRACT_PART,
    ARCHIVE_PART,
    BODY_PART,
    BOOK,
    CHAPTER,
    KINDS,
    NARRATIVE_KINDS,
    NARRATIVE_SKELETON_PARTS,
    SECTION,
    SESSION,
    SESSION_SKELETON_PARTS,
    EntityKind,
    kind_for_entity_id,
    kind_for_name,
    kind_for_schema,
)
from .page import attach_file, write_body, write_page_text

__all__ = [
    "ABSTRACT_PART",
    "ARCHIVE_PART",
    "BODY_PART",
    "BOOK",
    "CHAPTER",
    "KINDS",
    "NARRATIVE_KINDS",
    "NARRATIVE_SKELETON_PARTS",
    "SECTION",
    "SESSION",
    "SESSION_SKELETON_PARTS",
    "EntityKind",
    "attach_file",
    "is_component_card",
    "is_component_ref",
    "kind_for_entity_id",
    "kind_for_name",
    "kind_for_schema",
    "write_body",
    "write_page_text",
]
