"""叙事元类（section / chapter / book）的最小框架。

**四级同构**：section/chapter/book 与 session 同构——摘要页 + 正文 + 迷你网络。
Section 是**一等实体**（有自己的 Page 组与摘要页），不是「锚定串」；
跨级引用由 `cites[]`（本级卡）覆盖，**单向**（book→chapter→section→session）。

实现只写一份：卡/生命周期/实例化/查询/网络都在 :mod:`study_arca.entity`，本包是
叙事级的**绑定门面**（把 kind 固定为 section/chapter/book），外加跨级引用检查
（:mod:`.cites`）。

不做：编排规则 / 渲染规则 / 统一模板层。
"""

from __future__ import annotations

from ..entity.errors import NarrativeError
from ..entity.kinds import (
    ABSTRACT_PART,
    ARCHIVE_PART,
    BODY_PART,
    BOOK,
    CHAPTER,
    NARRATIVE_KINDS,
    NARRATIVE_SKELETON_PARTS,
    SECTION,
    EntityKind,
)
from .card import (
    card_bytes,
    load_card,
    new_card,
    validate_card,
    write_card,
)
from .cites import add as cite_add
from .cites import check as check_cites
from .cites import normalize as normalize_cites
from .cites import parse_specs as parse_cite_specs
from .cites import remove as cite_remove
from .instantiate import instantiate as instantiate_entity
from .lifecycle import (
    derive as derive_lifecycle,
    resume,
    suspend,
)
from .query import list_entities, show_entity


KIND_BY_NAME = {kind.name: kind for kind in NARRATIVE_KINDS}

__all__ = [
    "ABSTRACT_PART",
    "ARCHIVE_PART",
    "BODY_PART",
    "BOOK",
    "CHAPTER",
    "KIND_BY_NAME",
    "NARRATIVE_KINDS",
    "NARRATIVE_SKELETON_PARTS",
    "SECTION",
    "EntityKind",
    "NarrativeError",
    "card_bytes",
    "check_cites",
    "cite_add",
    "cite_remove",
    "derive_lifecycle",
    "instantiate_entity",
    "list_entities",
    "load_card",
    "new_card",
    "normalize_cites",
    "parse_cite_specs",
    "resume",
    "show_entity",
    "suspend",
    "validate_card",
    "write_card",
]
