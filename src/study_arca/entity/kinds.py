"""四级实体的类型常量（P2.5：一个通用实现 + 四个类型常量）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.10.2「元类收缩」（2026-12-02
用户裁定，P3.1R）——session 与叙事级同构：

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

#: 摘要部分（四级共有）
ABSTRACT_PART = "abstract"
#: 正文部分（四级共有；session 的正文内部怎么分节由谱系模板/skill 决定）
BODY_PART = "body"
#: 归档部分（index 常备；模板可扩展，叙事级不强制出现在骨架里）
ARCHIVE_PART = "archive"
#: session 骨架两部分（P3.1R 元类收缩：摘要 + 正文；归档可选）
SESSION_SKELETON_PARTS = (ABSTRACT_PART, BODY_PART)
#: 叙事级骨架两部分（摘要 + 正文；归档可选）
NARRATIVE_SKELETON_PARTS = (ABSTRACT_PART, BODY_PART)


@dataclass(frozen=True)
class EntityKind:
    """一级实体的类型常量（行为代码只读它，不写 if/else 分支）。"""

    name: str
    id_prefix: str
    #: 卡里实体 id 的字段名：session 沿用 `session_id`，叙事级用 `entity_id`
    id_field: str
    card_schema: str
    card_filename: str
    skeleton_parts: tuple[str, ...]
    label: str
    #: 是否支持 `parent`（直接持有子实体；P2.2 的 session 嵌套）
    supports_parent: bool = False
    #: 是否带跨级引用字段 `cites`（叙事级特有，01 §2.9.3 单向引用）
    supports_cites: bool = False
    #: 本级 `cites` 允许指向的**下级**种类（严格向下链：book→chapter→section→session；
    #: section→{session}、chapter→{section,session}、book→{chapter,section,session}）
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

#: 四级（name → 常量）
KINDS: dict[str, EntityKind] = {
    SESSION.name: SESSION,
    SECTION.name: SECTION,
    CHAPTER.name: CHAPTER,
    BOOK.name: BOOK,
}
#: 叙事三级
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
