"""叙事级卡的绑定门面（P2.5：通用实现在 :mod:`study_arca.entity.card`）。

叙事级卡 schema：`arca.section/1` / `arca.chapter/1` / `arca.book/1`。与 session 卡结构
对齐（`session_id` → `entity_id`、模板钉住、parts 落位索引、归档索引、lifecycle_inputs、
created_at），另有跨级引用 `cites[]`（单向，只写本级卡）。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..entity import card as _card
from ..entity.kinds import NARRATIVE_KINDS, EntityKind
from ..entity.kinds import kind_for_name


def _kind(kind: str | EntityKind) -> EntityKind:
    if isinstance(kind, EntityKind):
        return kind
    return kind_for_name(kind)


def validate_card(data: Any, kind: str | EntityKind | None = None) -> None:
    """校验叙事级卡；`kind=None` 时由 schema 反推（必须是叙事级 schema）。"""

    if kind is None:
        kind = _card.kind_spec_for_schema(data.get("schema") if isinstance(data, Mapping) else None)
    _card.validate_card(data, _kind(kind))


def new_card(
    kind: str | EntityKind,
    *,
    entity_id: str,
    template_id: str,
    template_version: str,
    title: str,
    parts: Mapping[str, Mapping[str, Any]],
    archive: Mapping[str, Any] | None = None,
    lifecycle_inputs: Mapping[str, Any] | None = None,
    created_at: str | None = None,
    template_sha256: str | None = None,
    cites: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    return _card.new_card(
        _kind(kind),
        entity_id=entity_id,
        template_id=template_id,
        template_version=template_version,
        title=title,
        parts=parts,
        archive=archive,
        lifecycle_inputs=lifecycle_inputs,
        created_at=created_at,
        template_sha256=template_sha256,
        cites=cites,
    )


def card_bytes(card: Mapping[str, Any], kind: str | EntityKind | None = None) -> bytes:
    target = _kind(kind) if kind is not None else _card.kind_spec_for_schema(card.get("schema"))
    return _card.card_bytes(card, target)


def next_archive_version(card: Mapping[str, Any]) -> str:
    return _card.next_archive_version(card)


def with_archive_version(
    card: Mapping[str, Any],
    version: str,
    *,
    parts: list[str] | None = None,
    kind: str | EntityKind | None = None,
) -> dict[str, Any]:
    target = _kind(kind) if kind is not None else _card.kind_spec_for_schema(card.get("schema"))
    return _card.with_archive_version(card, version, parts=parts, kind=target)


def load_card(entity: Any) -> dict[str, Any]:
    return _card.load_card(entity)


def write_card(entity: Any, card: Mapping[str, Any]) -> Any:
    return _card.write_card(entity, card)


#: 叙事级卡文件名（与 entity.kinds 同一事实源）
CARD_FILENAMES = {kind.name: kind.card_filename for kind in NARRATIVE_KINDS}
