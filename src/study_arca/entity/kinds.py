"""四级实体的类型常量。

四级同构——session 与叙事级同构：

| 部分 | session | section/chapter/book |
|---|---|---|
| 摘要 | `abstract` | `abstract` |
| 正文 | `body`（自由正文） | `body`（单段正文） |
| 归档 | 索引常备（切片按需发布） | 同左，**可选**（模板可不含） |

**元类收缩（破坏性变更，0.x 直接改）**：旧版 session 骨架是「摘要 + body.goal /
body.progress / body.conclusions 三段」，三段现已**移出元类**、归任务谱系
（`tst-task` 特征模板的规范化段落）。`body.goal` 等仍是合法的普通 section 名，
但不再是保留字。

四级只在**常量**上不同：id 前缀、卡 schema/文件名、骨架部分、是否支持嵌套持有与
跨级引用。行为代码（卡校验、实例化、归档、查询、网络）只有一份。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .. import refs


ABSTRACT_PART = "abstract"

BODY_PART = "body"

ARCHIVE_PART = "archive"

SESSION_SKELETON_PARTS = (ABSTRACT_PART, BODY_PART)

NARRATIVE_SKELETON_PARTS = (ABSTRACT_PART, BODY_PART)


@dataclass(frozen=True)
class EntityKind:
    """一级实体的类型常量（行为代码只读它，不写 if/else 分支）。"""

    name: str
    id_prefix: str

    id_field: str
    card_schema: str
    card_filename: str
    skeleton_parts: tuple[str, ...]
    label: str

    supports_parent: bool = False

    supports_cites: bool = False


    allowed_cite_kinds: tuple[str, ...] = ()

    @property
    def is_narrative(self) -> bool:
        return self.name in refs.NARRATIVE_KINDS

    def id_re(self):
        return refs.entity_id_re(self.name)


SESSION = EntityKind(
    name="session",
    id_prefix=refs.ENTITY_ID_PREFIXES["session"],
    id_field="session_id",
    card_schema=refs.ENTITY_CARD_SCHEMAS["session"],
    card_filename=refs.ENTITY_CARD_FILES["session"],
    skeleton_parts=SESSION_SKELETON_PARTS,
    label="Session",
    supports_parent=True,
    supports_cites=False,
)
SECTION = EntityKind(
    name="section",
    id_prefix=refs.ENTITY_ID_PREFIXES["section"],
    id_field="entity_id",
    card_schema=refs.ENTITY_CARD_SCHEMAS["section"],
    card_filename=refs.ENTITY_CARD_FILES["section"],
    skeleton_parts=NARRATIVE_SKELETON_PARTS,
    label="Section",
    supports_cites=True,
    allowed_cite_kinds=("session",),
)
CHAPTER = EntityKind(
    name="chapter",
    id_prefix=refs.ENTITY_ID_PREFIXES["chapter"],
    id_field="entity_id",
    card_schema=refs.ENTITY_CARD_SCHEMAS["chapter"],
    card_filename=refs.ENTITY_CARD_FILES["chapter"],
    skeleton_parts=NARRATIVE_SKELETON_PARTS,
    label="Chapter",
    supports_cites=True,
    allowed_cite_kinds=("section", "session"),
)
BOOK = EntityKind(
    name="book",
    id_prefix=refs.ENTITY_ID_PREFIXES["book"],
    id_field="entity_id",
    card_schema=refs.ENTITY_CARD_SCHEMAS["book"],
    card_filename=refs.ENTITY_CARD_FILES["book"],
    skeleton_parts=NARRATIVE_SKELETON_PARTS,
    label="Book",
    supports_cites=True,
    allowed_cite_kinds=("chapter", "section", "session"),
)


KINDS: dict[str, EntityKind] = {
    SESSION.name: SESSION,
    SECTION.name: SECTION,
    CHAPTER.name: CHAPTER,
    BOOK.name: BOOK,
}

NARRATIVE_KINDS: tuple[EntityKind, ...] = (SECTION, CHAPTER, BOOK)


def kind_for_name(name: str) -> EntityKind:
    """按种类名取常量；未知种类抛 :class:`KeyError`（调用方先校验）。"""

    return KINDS[name]


def kind_for_schema(schema: Any) -> EntityKind:
    """按卡 schema 反推种类（`arca.section/1` → SECTION）。"""

    for kind in KINDS.values():
        if kind.card_schema == schema:
            return kind
    raise KeyError(schema)


def kind_for_entity_id(entity_id: Any) -> EntityKind:
    """按 id 前缀反推种类；不匹配抛 :class:`KeyError`。"""

    name = refs.entity_kind_for_id(entity_id)
    if name is None:
        raise KeyError(entity_id)
    return KINDS[name]
