"""叙事元类（section / chapter / book）的最小框架（P2.5）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.3（2026-11-30 用户裁定四级同构）
+ `02-施工路线图.md` P2.5。

**四级同构**：section/chapter/book 与 session 同构——摘要页 + 正文 + **归档（可选）** +
迷你网络。Section 是**一等实体**（有自己的 Page 组与摘要页），不是「锚定串」；
跨级引用由 `cites[]`（本级卡）+ cite/fork 覆盖，**单向**（book→chapter→section→session）。

实现只写一份：卡/生命周期/实例化/归档/查询/网络都在 :mod:`study_arca.entity`，本包是
叙事级的**绑定门面**（把 kind 固定为 section/chapter/book），外加跨级引用检查
（:mod:`.cites`）。

不做（A18 归业务，P3.0 再做）：编排规则 / 渲染规则 / 统一模板层。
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
from .archive import cite, publish, read_slice, revert, validate_slice, versions
from .card import (
    card_bytes,
    load_card,
    new_card,
    next_archive_version,
    validate_card,
    with_archive_version,
    write_card,
)
from .cites import add as cite_add
from .cites import check as check_cites
from .cites import normalize as normalize_cites
from .cites import parse_specs as parse_cite_specs
from .cites import remove as cite_remove
from .instantiate import instantiate as instantiate_entity
from .lifecycle import (
    archive_inputs,
    clear_archive_inputs,
    derive as derive_lifecycle,
    resume,
    suspend,
)
from .query import list_entities, show_entity

#: 级别名 → 常量（CLI 与调用方按名字取）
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
    "archive_inputs",
    "card_bytes",
    "check_cites",
    "cite",
    "cite_add",
    "cite_remove",
    "clear_archive_inputs",
    "derive_lifecycle",
    "instantiate_entity",
    "list_entities",
    "load_card",
    "new_card",
    "next_archive_version",
    "normalize_cites",
    "parse_cite_specs",
    "publish",
    "read_slice",
    "resume",
    "revert",
    "show_entity",
    "suspend",
    "validate_card",
    "validate_slice",
    "versions",
    "with_archive_version",
    "write_card",
]
