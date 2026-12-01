"""Session 卡门面（P2.5：通用实现已上提 :mod:`study_arca.entity.card`）。

本模块保留 P2.2 的公开面与默认参数（session kind），行为与 P2.2 定稿一致；四级卡只有
一份校验/构造/读写实现。
"""

from __future__ import annotations

from typing import Any, Mapping

from ..entity import card as _card
from ..entity.kinds import (
    ABSTRACT_PART,
    ARCHIVE_PART,
    SESSION,
    SESSION_SKELETON_PARTS as SKELETON_PARTS,
)
from .errors import CardError

#: 卡的 schema 标量（与实体常量同源：`arca.session/1`）
SCHEMA = SESSION.card_schema
#: 卡的文件名（落在 session 根页的 `files/` 下，File 权威）
CARD_FILENAME = SESSION.card_filename

#: 骨架两部分（模板必须覆盖；P3.1R 元类收缩 = 摘要 + 正文）——单一事实源在
#: entity.kinds（`ABSTRACT_PART`/`SKELETON_PARTS`/`ARCHIVE_PART` 均为再导出）

CARD_REQUIRED_KEYS = _card.required_keys(SESSION)
CARD_OPTIONAL_KEYS = _card.optional_keys(SESSION)
CARD_KEYS = _card.all_keys(SESSION)

#: part 名形态：骨架 `abstract`/`body` + 归档 + 特征锚点（goal/progress/conclusions/
#: participants/survey/materials）+ `body.*` / `extra.*` 扩展 section 名
PART_RE = _card.PART_RE

#: 父持有方式（01 §2.9.1：直接持有 = 子 Page 树内；引用持有 = Relation）
PARENT_MODES = _card.PARENT_MODES

#: 归档切片版本标签（`v1`、`v2`…；不可变链）
ARCHIVE_VERSION_RE = _card.ARCHIVE_VERSION_RE

now_iso = _card.now_iso


def validate_card(data: Any) -> None:
    """校验 Session 卡（语义错误抛 :class:`CardError`，不返回布尔值）。"""

    _card.validate_card(data, SESSION)


def new_card(
    *,
    session_id: str,
    template_id: str,
    template_version: str,
    title: str,
    parts: Mapping[str, Mapping[str, Any]],
    parent: Mapping[str, Any] | None = None,
    archive: Mapping[str, Any] | None = None,
    lifecycle_inputs: Mapping[str, Any] | None = None,
    created_at: str | None = None,
    template_sha256: str | None = None,
    features: list[str] | None = None,
    component: bool = False,
) -> dict[str, Any]:
    """构造并校验一张新卡（**不含正文**，只有落位索引）。"""

    return _card.new_card(
        SESSION,
        entity_id=session_id,
        template_id=template_id,
        template_version=template_version,
        title=title,
        parts=parts,
        parent=parent,
        archive=archive,
        lifecycle_inputs=lifecycle_inputs,
        created_at=created_at,
        template_sha256=template_sha256,
        features=features,
        component=component,
    )


def card_bytes(card: Mapping[str, Any]) -> bytes:
    """卡的落盘字节（UTF-8、缩进 2、尾随换行；File 权威，sha256 由写入方算）。"""

    return _card.card_bytes(card, SESSION)


def next_archive_version(card: Mapping[str, Any]) -> str:
    """下一个归档版本（`vN+1`；首次为 `v1`）——只读卡索引，不看磁盘。"""

    return _card.next_archive_version(card)


def with_archive_version(
    card: Mapping[str, Any], version: str, *, parts: list[str] | None = None
) -> dict[str, Any]:
    """在卡上登记一个归档版本（`versions` 追加、`current` 前移、`parts` 记覆盖范围）。"""

    return _card.with_archive_version(card, version, parts=parts, kind=SESSION)


def load_card(session: Any) -> dict[str, Any]:
    """读并校验某个 session 的卡（`<session>/files/session.json`）。"""

    return _card.load_card(session)


def write_card(session: Any, card: Mapping[str, Any]) -> Any:
    """受管改写卡的字节（`PutFile` 更新 + 全量物化），返回卡文件路径。"""

    return _card.write_card(session, card)
