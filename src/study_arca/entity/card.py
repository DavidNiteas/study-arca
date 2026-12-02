"""通用实体卡（`arca.session/1` / `arca.section/1` / `arca.chapter/1` / `arca.book/1`）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.1（Session 元类）+ §2.9.3
（2026-11-30 四级同构裁定：section/chapter/book 与 session 同构，摘要 + 正文 + 归档可选）。

**一份实现 + 四个类型常量**（:mod:`study_arca.entity.kinds`）：结构差异只有 id 字段名、
id 前缀、卡 schema/文件名、骨架部分、是否支持 `parent`/`cites`。本模块按 kind 参数化，
不写四份重复校验。

**卡不复制正文内容**（单权威：内容住 Page）。卡只记：身份、模板钉住、parts 落位索引、
归档索引 `{current,versions,parts}`、生命周期输入、`created_at`；叙事级另有跨级引用
`cites[]`（只写在本级卡上 → 天然单向，下级卡的白名单里没有反向字段）。

红线（A17 退役 + 归档替代闭合）：**无 kind、无 style、无状态字段、无闭合判据字段**。
白名单外的键一律拒绝——「多写一个字段也没关系」不成立。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.space import commands as wiki_commands

from .. import refs
from ..templates.parts import PART_RE
from . import _substrate
from .errors import CardError
from .kinds import (
    ABSTRACT_PART,
    ARCHIVE_PART,
    SESSION,
    EntityKind,
)

#: 卡的文件名/ schema 由 kind 提供；这里保留 session 的默认常量（P2.2 公开面）
CARD_FILENAME = SESSION.card_filename
SCHEMA = SESSION.card_schema

# PART_RE 由模板层提供（P3.0：依赖方向 templates ← entity）；此处保留模块名导出。

#: 父持有方式（01 §2.9.1：直接持有 = 子 Page 树内；引用持有 = Relation）
PARENT_MODES = ("direct", "reference")

#: 归档切片版本标签（`v1`、`v2`…；不可变链）
ARCHIVE_VERSION_RE = refs.ARCHIVE_VERSION_RE
#: `template_sha256` 形态（模板文件内容 sha256；64 位小写 hex）
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_PART_DESCRIPTOR_KEYS = frozenset({"page_id", "section"})
_PARENT_KEYS = frozenset({"session_id", "mode"})
#: 归档索引键：`current` / `versions` 必填；`parts`（P2.4）记录每版覆盖范围
_ARCHIVE_KEYS = frozenset({"current", "versions", "parts"})
#: 生命周期输入域（P3.2 增可选 `suspended_note`：挂起原因，只在挂起期间成立）
_LIFECYCLE_KEYS = frozenset({"suspended_at", "archived_at", "suspended_note"})
#: 跨级引用条目（叙事级）：`kind` + `id` 定位下级实体；`project_id` 可选（缺省=本项目）；
#: `note` 是业务说明。**没有**任何反向字段（`cited_by` 之类），单向性是 schema 级事实。
_CITE_KEYS = frozenset({"kind", "id", "project_id", "note"})


def now_iso() -> str:
    """UTC ISO 时间戳（`+00:00`；与 federation pin 的时区口径一致）。"""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 白名单（按 kind 生成）
# ---------------------------------------------------------------------------


def required_keys(kind: EntityKind = SESSION) -> frozenset[str]:
    """必填键：session 带 `parent`，叙事级带 `cites`；其余同构。

    P3.1R：`lifecycle_inputs` 降为**可选**——组件 session 的卡不存生命周期
    （状态沿 parent 链派生自宿主，01 §2.10.4 双向铁律）。

    P3.3 W3：模板三键按 kind 区分——session **必有**（会话是模板铺出的受规范原子），
    叙事级（section/chapter/book）**可选**：编排层不发业务模板（A19 §2.10.5），
    `section/chapter/book new` 可省略 `--template` 直接按元类骨架实例化。
    """

    keys = {
        "schema",
        kind.id_field,
        "title",
        "parts",
        "archive",
        "created_at",
    }
    if kind.name == SESSION.name:
        keys.add("template_id")
        keys.add("template_version")
    if kind.supports_parent:
        keys.add("parent")
    if kind.supports_cites:
        keys.add("cites")
    return frozenset(keys)


def optional_keys(kind: EntityKind = SESSION) -> frozenset[str]:
    """可选键：模板摘要、组件卡缺席的生命周期输入、session 的特征清单。

    - `template_sha256`（P2.4 承接 P2.2 初审 P3-1，0.x 不 bump schema）；
    - `lifecycle_inputs`（P3.1R 组件 session：组件卡不存生命周期）；
    - `features`（P3.1R 特征组合：仅 session 卡；记录从组合模板展开的标签清单）；
    - `template_id` / `template_version`（P3.3 W3：叙事级裸骨架实例——无模板时三键缺席）。
    """

    keys = {"template_sha256", "lifecycle_inputs"}
    if kind.name == SESSION.name:
        keys.add("features")
    else:
        keys.add("template_id")
        keys.add("template_version")
    return frozenset(keys)


def all_keys(kind: EntityKind = SESSION) -> frozenset[str]:
    return required_keys(kind) | optional_keys(kind)


def entity_id_of(card: Mapping[str, Any], kind: EntityKind = SESSION) -> str:
    """取卡里的实体 id（session 键名 `session_id`，叙事级 `entity_id`）。"""

    return card.get(kind.id_field)


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CardError(f"{field_name} 必须是非空字符串：{value!r}")
    return value


def _require_timestamp(value: Any, field_name: str) -> str:
    text = _require_text(value, field_name)
    try:
        datetime.fromisoformat(text)
    except ValueError as exc:
        raise CardError(f"{field_name} 必须是 ISO 时间戳：{text!r}（{exc}）") from exc
    return text


def _validate_parent(parent: Any) -> None:
    if parent is None:
        return
    if not isinstance(parent, Mapping):
        raise CardError(f"parent 必须是对象或 null：{parent!r}")
    unknown = set(parent) - _PARENT_KEYS
    if unknown:
        raise CardError(f"parent 含未知字段：{sorted(unknown)}")
    session_id = parent.get("session_id")
    if not isinstance(session_id, str) or not refs.SESSION_ID_RE.match(session_id):
        raise CardError(f"parent.session_id 形态非法：{session_id!r}")
    mode = parent.get("mode")
    if mode not in PARENT_MODES:
        raise CardError(f"parent.mode 必须是 {'/'.join(PARENT_MODES)}：{mode!r}")


def _validate_part_descriptor(part: str, value: Any) -> None:
    if not isinstance(value, Mapping):
        raise CardError(f"parts[{part!r}] 必须是对象：{value!r}")
    unknown = set(value) - _PART_DESCRIPTOR_KEYS
    if unknown:
        raise CardError(f"parts[{part!r}] 含未知字段：{sorted(unknown)}")
    page_id = value.get("page_id")
    if not isinstance(page_id, str) or not page_id.strip():
        raise CardError(f"parts[{part!r}].page_id 必须是非空字符串：{page_id!r}")
    section = value.get("section")
    if section is not None and (not isinstance(section, str) or not section.strip()):
        raise CardError(f"parts[{part!r}].section 必须是 section id 或 null：{section!r}")


def _validate_archive(archive: Any) -> None:
    if not isinstance(archive, Mapping):
        raise CardError(f"archive 必须是对象：{archive!r}")
    unknown = set(archive) - _ARCHIVE_KEYS
    if unknown:
        raise CardError(f"archive 含未知字段：{sorted(unknown)}")
    versions = archive.get("versions")
    if not isinstance(versions, (list, tuple)):
        raise CardError(f"archive.versions 必须是数组：{versions!r}")
    for version in versions:
        if not isinstance(version, str) or not ARCHIVE_VERSION_RE.match(version):
            raise CardError(f"archive.versions 元素必须是 vN：{version!r}")
    if len(set(versions)) != len(versions):
        raise CardError(f"archive.versions 不得重复：{list(versions)}")
    current = archive.get("current")
    if current is not None and current not in versions:
        raise CardError(f"archive.current 必须是 versions 之一或 null：{current!r}")
    coverage = archive.get("parts")
    if coverage is None:
        return
    if not isinstance(coverage, Mapping):
        raise CardError(f"archive.parts 必须是对象（版本 → 覆盖范围）：{coverage!r}")
    for version, parts in coverage.items():
        if version not in versions:
            raise CardError(
                f"archive.parts 的键必须是 archive.versions 之一：{version!r}"
                f"（既有：{list(versions)}）"
            )
        if parts is None:
            continue
        if not isinstance(parts, (list, tuple)):
            raise CardError(
                f"archive.parts[{version!r}] 必须是 null（整归档）或 part 名数组：{parts!r}"
            )
        for part in parts:
            if not isinstance(part, str) or not PART_RE.match(part):
                raise CardError(f"archive.parts[{version!r}] 含非法 part 名：{part!r}")


def _validate_lifecycle_inputs(inputs: Any) -> None:
    if inputs is None:
        return
    if not isinstance(inputs, Mapping):
        raise CardError(f"lifecycle_inputs 必须是对象或 null：{inputs!r}")
    unknown = set(inputs) - _LIFECYCLE_KEYS
    if unknown:
        raise CardError(f"lifecycle_inputs 含未知字段：{sorted(unknown)}")
    for key in ("suspended_at", "archived_at"):
        value = inputs.get(key)
        if value is not None:
            _require_timestamp(value, f"lifecycle_inputs.{key}")
    note = inputs.get("suspended_note")
    if note is not None:
        if not isinstance(note, str) or not note.strip():
            raise CardError(
                f"lifecycle_inputs.suspended_note 必须是非空字符串或省略：{note!r}"
            )
        if inputs.get("suspended_at") is None:
            raise CardError(
                "lifecycle_inputs.suspended_note 只在 suspended_at 有值时成立"
                "（挂起原因不能脱离挂起状态残留）"
            )


def _validate_features(features: Any) -> None:
    """卡的特征清单（标签）：受控词汇内的去重字符串数组（P3.1R）。"""

    from .features import FEATURE_ORDER

    if not isinstance(features, (list, tuple)):
        raise CardError(f"features 必须是标签数组：{features!r}")
    seen: set[str] = set()
    for label in features:
        if not isinstance(label, str) or label not in FEATURE_ORDER:
            raise CardError(
                f"features 含未知标签：{label!r}（受控词汇：{'/'.join(FEATURE_ORDER)}）"
            )
        if label in seen:
            raise CardError(f"features 不得重复：{list(features)}")
        seen.add(label)


def validate_cites(cites: Any, host_kind: EntityKind = SESSION) -> None:
    """校验 `cites[]` 的**结构 + 方向**（存在性属业务校验，见 :mod:`study_arca.entity.cites`）。

    条目形如 `{kind: <下级种类>, id, project_id?, note?}`——**严格向下链**
    （book→chapter→section→session）：section 只能引 session，chapter 只能引
    section/session，book 可引 chapter/section/session；`book` 本身不可被引。
    允许目标取自宿主常量的 `allowed_cite_kinds`（单一事实源）。
    """

    allowed = host_kind.allowed_cite_kinds
    if not isinstance(cites, (list, tuple)):
        raise CardError(f"cites 必须是数组：{cites!r}")
    for index, entry in enumerate(cites):
        if not isinstance(entry, Mapping):
            raise CardError(f"cites[{index}] 必须是对象：{entry!r}")
        unknown = set(entry) - _CITE_KEYS
        if unknown:
            raise CardError(
                f"cites[{index}] 含未知字段：{sorted(unknown)}"
                f"（白名单：{sorted(_CITE_KEYS)}；单向引用只写本级卡，不存在反向字段）"
            )
        kind = entry.get("kind")
        if kind not in allowed:
            raise CardError(
                f"cites[{index}].kind 必须是 {host_kind.name} 的下级之一 "
                f"{'/'.join(allowed) or '（无）'}：{kind!r}"
                "（跨级引用严格单向：book→chapter→section→session，同级/向上/被引均拒绝）"
            )
        value = entry.get("id")
        if not isinstance(value, str) or not refs.entity_id_re(kind).match(value):
            raise CardError(
                f"cites[{index}].id 形态非法：{value!r}"
                f"（{kind} 应为 {refs.ENTITY_ID_PREFIXES[kind]}-YYYYMMDD-<小写 slug>）"
            )
        project_id = entry.get("project_id")
        if project_id is not None and (
            not isinstance(project_id, str) or not refs.PROJECT_ID_RE.match(project_id)
        ):
            raise CardError(
                f"cites[{index}].project_id 必须是项目 id 或 null：{project_id!r}"
            )
        note = entry.get("note")
        if note is not None and not isinstance(note, str):
            raise CardError(f"cites[{index}].note 必须是字符串或 null：{note!r}")


def validate_card(data: Any, kind: EntityKind = SESSION) -> None:
    """校验实体卡（语义错误抛 :class:`CardError`，不返回布尔值）。"""

    if not isinstance(data, Mapping):
        raise CardError(f"{kind.label} 卡必须是 JSON 对象：{data!r}")
    allowed = all_keys(kind)
    unknown = set(data) - allowed
    if unknown:
        raise CardError(
            f"{kind.label} 卡含非法字段：{sorted(unknown)}（白名单见 all_keys；"
            "无 kind/style/状态/闭合判据字段）"
        )
    missing = required_keys(kind) - set(data)
    if missing:
        raise CardError(f"{kind.label} 卡缺字段：{sorted(missing)}")
    if data.get("schema") != kind.card_schema:
        raise CardError(f"schema 必须是 {kind.card_schema}，实际 {data.get('schema')!r}")

    entity_id = data.get(kind.id_field)
    if not isinstance(entity_id, str) or not kind.id_re().match(entity_id):
        raise CardError(
            f"{kind.id_field} 形态非法：{entity_id!r}"
            f"（应为 {kind.id_prefix}-YYYYMMDD-<小写 slug>）"
        )
    template_id = data.get("template_id")
    if template_id is not None:
        if not isinstance(template_id, str) or not refs.TEMPLATE_ID_RE.match(template_id):
            raise CardError(f"template_id 形态非法：{template_id!r}（应为 stl-/ntl-<slug>）")
    template_version = data.get("template_version")
    if template_version is not None:
        _require_text(template_version, "template_version")
    _require_text(data.get("title"), "title")
    template_sha = data.get("template_sha256")
    if template_sha is not None and (
        not isinstance(template_sha, str) or not _SHA256_RE.match(template_sha)
    ):
        raise CardError(
            f"template_sha256 必须是 64 位小写 hex 或 null：{template_sha!r}"
            "（模板文件内容摘要，P2.4 承接 P2.2 初审 P3-1）"
        )

    if kind.supports_parent:
        _validate_parent(data.get("parent"))
    if kind.supports_cites:
        validate_cites(data.get("cites"), kind)

    parts = data.get("parts")
    if not isinstance(parts, Mapping):
        raise CardError(f"parts 必须是对象：{parts!r}")
    for part, descriptor in parts.items():
        if not isinstance(part, str) or not PART_RE.match(part):
            raise CardError(f"parts 键不是合法 part 名：{part!r}")
        _validate_part_descriptor(part, descriptor)
    missing_parts = [part for part in kind.skeleton_parts if part not in parts]
    if missing_parts:
        raise CardError(
            f"parts 缺少骨架部分：{missing_parts}（模板不可删减元类骨架；"
            f"{kind.label} 骨架 = {' + '.join(kind.skeleton_parts)}）"
        )

    _validate_archive(data.get("archive"))
    _validate_lifecycle_inputs(data.get("lifecycle_inputs"))
    if "features" in data:
        _validate_features(data["features"])
    _require_timestamp(data.get("created_at"), "created_at")


# ---------------------------------------------------------------------------
# 构造与读写
# ---------------------------------------------------------------------------


def new_card(
    kind: EntityKind = SESSION,
    *,
    entity_id: str,
    template_id: str | None = None,
    template_version: str | None = None,
    title: str,
    parts: Mapping[str, Mapping[str, Any]],
    parent: Mapping[str, Any] | None = None,
    archive: Mapping[str, Any] | None = None,
    lifecycle_inputs: Mapping[str, Any] | None = None,
    created_at: str | None = None,
    template_sha256: str | None = None,
    cites: Sequence[Mapping[str, Any]] | None = None,
    features: Sequence[str] | None = None,
    component: bool = False,
) -> dict[str, Any]:
    """构造并校验一张新卡（**不含正文**，只有落位索引）。

    `component=True`：组件 session 的卡**不写** `lifecycle_inputs`（状态派生自宿主）；
    同时禁止调用方显式给 `lifecycle_inputs`（铁律：组件卡不得有生命周期输入）。

    `template_id=None`（P3.3 W3）：叙事级裸骨架实例——模板三键整组缺席；
    session 仍必须给模板（session 是模板铺出的受规范原子）。
    """

    card: dict[str, Any] = {
        "schema": kind.card_schema,
        kind.id_field: entity_id,
        "title": title,
    }
    if template_id is not None:
        card["template_id"] = template_id
        if template_version is None:
            raise CardError(f"{kind.label} 卡给了 template_id 就必须给 template_version")
        card["template_version"] = template_version
        card["template_sha256"] = template_sha256
    elif template_version is not None:
        raise CardError(f"{kind.label} 卡给了 template_version 就必须给 template_id")
    if kind.supports_parent:
        card["parent"] = dict(parent) if parent is not None else None
    card["parts"] = {part: dict(descriptor) for part, descriptor in parts.items()}
    card["archive"] = (
        dict(archive) if archive is not None else {"current": None, "versions": []}
    )
    if component:
        if lifecycle_inputs:
            raise CardError(
                "组件 session 的卡不得存 lifecycle_inputs（状态沿 parent 链派生自宿主）"
            )
    else:
        card["lifecycle_inputs"] = (
            dict(lifecycle_inputs)
            if lifecycle_inputs is not None
            else {"suspended_at": None, "archived_at": None}
        )
    if kind.supports_cites:
        card["cites"] = [dict(entry) for entry in (cites or ())]
    if features:
        card["features"] = list(features)
    card["created_at"] = created_at or now_iso()
    validate_card(card, kind)
    return card


def card_bytes(card: Mapping[str, Any], kind: EntityKind = SESSION) -> bytes:
    """卡的落盘字节（UTF-8、缩进 2、尾随换行；File 权威，sha256 由写入方算）。"""

    validate_card(card, kind)
    return (json.dumps(card, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def next_archive_version(card: Mapping[str, Any]) -> str:
    """下一个归档版本（`vN+1`；首次为 `v1`）——只读卡索引，不看磁盘。"""

    archive = card.get("archive") or {}
    versions = archive.get("versions") or []
    if not versions:
        return "v1"
    return f"v{max(refs.archive_version_number(item) for item in versions) + 1}"


def with_archive_version(
    card: Mapping[str, Any],
    version: str,
    *,
    parts: list[str] | None = None,
    kind: EntityKind = SESSION,
) -> dict[str, Any]:
    """在卡上登记一个归档版本（`versions` 追加、`current` 前移、`parts` 记覆盖范围）。"""

    updated = dict(card)
    archive = dict(card.get("archive") or {"current": None, "versions": []})
    versions = list(archive.get("versions") or [])
    if version in versions:
        raise CardError(f"归档版本已在卡索引中：{version}（版本链只增不改）")
    versions.append(version)
    archive["versions"] = versions
    archive["current"] = version
    coverage = dict(archive.get("parts") or {})
    coverage[version] = list(parts) if parts else None
    archive["parts"] = coverage
    updated["archive"] = archive
    validate_card(updated, kind)
    return updated


def load_card(entity: Any) -> dict[str, Any]:
    """读并校验某个实体的卡（`<entity>/files/<kind>.json`）。"""

    kind_spec = kind_spec_for(entity)
    card_path = entity.card_path
    try:
        text = card_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CardError(f"{kind_spec.label} 卡不存在：{card_path}") from exc
    except OSError as exc:
        raise CardError(f"{kind_spec.label} 卡不可读：{card_path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CardError(f"{kind_spec.label} 卡不是合法 JSON：{card_path}（{exc}）") from exc
    validate_card(data, kind_spec)
    return dict(data)


def kind_spec_for(entity: Any) -> EntityKind:
    """由实体引用取类型常量（`:class:`EntityRef` 带 `kind`，SessionRef 恒为 session）。"""

    kind = getattr(entity, "kind", None)
    if not isinstance(kind, str):
        raise CardError(f"实体引用缺 kind：{entity!r}")
    from .kinds import KINDS

    if kind not in KINDS:
        raise CardError(f"实体种类非法：{kind!r}")
    return KINDS[kind]


def kind_spec_for_schema(schema: Any) -> EntityKind:
    """由卡 schema 取类型常量（`arca.section/1` → SECTION）。"""

    from .kinds import KINDS

    for kind in KINDS.values():
        if kind.card_schema == schema:
            return kind
    raise CardError(
        f"未知实体卡 schema：{schema!r}"
        f"（应为 {', '.join(item.card_schema for item in KINDS.values())}）"
    )


def write_card(entity: Any, card: Mapping[str, Any]) -> Path:
    """受管改写卡的字节（`PutFile` 更新 + 全量物化），返回卡文件路径。

    为什么不直接写文件：卡的字节是受管 File（`files/manifest.json` 记 sha256），
    绕过承载层直写会让整棵 Space 在校验时判为 `file_hash_mismatch`。
    """

    kind = kind_spec_for(entity)
    payload = card_bytes(card, kind)
    if getattr(entity, "project_ref", None) is None:
        raise CardError(
            f"改写卡需要所属项目（Space 落点不可推）：{entity.entity_id}"
        )
    space = entity.project_ref.space_ref
    model, page_paths = _substrate.load_model(space)
    rel = _substrate.rel_posix(space.root, entity.root)
    owner = next((page_id for page_id, path in page_paths.items() if path == rel), None)
    if owner is None:
        raise CardError(
            f"实体根页不在 Page 树中（落点 {rel!r}）：{entity.entity_id}"
        )
    record = next(
        (
            item
            for item in model.files.values()
            if item.owner_page_id == owner and item.filename == kind.card_filename
        ),
        None,
    )
    if record is None:
        raise CardError(
            f"实体根页没有 {kind.card_filename} 文件记录：{entity.entity_id}"
        )
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=owner,
                filename=kind.card_filename,
                media_type=record.media_type,
                size=len(payload),
                sha256=hashlib.sha256(payload).hexdigest(),
                file_id=record.file_id,
            ),
        )
    except CommandRejected as exc:  # pragma: no cover - 正常路径不会触发
        raise CardError(f"{kind.label} 卡更新被拒绝：{exc}") from exc
    _substrate.save_model(space, model, page_paths=page_paths, blobs={record.file_id: payload})
    return entity.card_path
