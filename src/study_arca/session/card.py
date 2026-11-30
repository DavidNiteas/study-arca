"""Session 卡（`arca.session/1`）：元类骨架的机器权威落位。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9（Session 元类定稿）+
`research/p2-session-design.md` §4.2 承载表。

**卡不复制正文内容**（单权威：内容住 Page）。卡只记：

- 身份：`session_id` / `template_id` / `template_version`（创建时钉住）/ `title`；
- 持有关系：`parent`（直接持有 `direct` / 引用持有 `reference`，01 §2.9.1 嵌套规则）；
- 落位索引：`parts`（骨架四部分 + 模板扩展 section 各自指向哪个 Page 或页内 section）；
- 归档索引：`archive`（`current` + `versions`；切片文件本体 P2.4 落）；
- 生命周期**输入**：`lifecycle_inputs`（只存输入不存派生状态，见 :mod:`.lifecycle`）；
- `created_at`。

红线（A17 退役 + 归档替代闭合）：**无 kind、无 style、无状态字段、无闭合判据字段**。
:data:`CARD_KEYS` 是白名单——写入任何白名单外的键都会被 :func:`validate_card` 拒绝，
而不是「多写一个字段也没关系」。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.space import commands as wiki_commands

from ..refs import (
    SESSION_CARD_SCHEMA,
    SESSION_ID_RE,
    TEMPLATE_ID_RE,
    SessionRef,
    archive_version_number,
)
from . import _substrate
from .errors import CardError

#: 卡的 schema 标量（与 `refs.SESSION_CARD_SCHEMA` 同一事实源）
SCHEMA = SESSION_CARD_SCHEMA
#: 卡的文件名（落在 session 根页的 `files/` 下，File 权威）
CARD_FILENAME = "session.json"

#: 骨架四部分（模板必须覆盖；01 §2.9.1 摘要 + 正文三部分）
ABSTRACT_PART = "abstract"
BODY_PARTS = ("body.goal", "body.progress", "body.conclusions")
SKELETON_PARTS = (ABSTRACT_PART,) + BODY_PARTS
#: 归档部分（骨架的第三段；索引结构本批就有，切片本体 P2.4 落）
ARCHIVE_PART = "archive"

#: 卡允许的顶层键（白名单；无 kind/style/状态/闭合判据）
#: `template_sha256`（P2.4 承接 P2.2 初审 P3-1）是**可选**演进键：0.x 直接加键不 bump
#: schema，老卡缺它不是错误（读容忍），新卡一律带（`null` = 模板文件已不可及时算不出）。
CARD_REQUIRED_KEYS = frozenset(
    {
        "schema",
        "session_id",
        "template_id",
        "template_version",
        "title",
        "parent",
        "parts",
        "archive",
        "lifecycle_inputs",
        "created_at",
    }
)
CARD_OPTIONAL_KEYS = frozenset({"template_sha256"})
CARD_KEYS = CARD_REQUIRED_KEYS | CARD_OPTIONAL_KEYS

#: part 名形态：骨架四部分 + 归档，或以 `body.*` / `extra.*` 命名的模板扩展 section
PART_RE = re.compile(r"^(abstract|archive|body\.[a-z0-9][a-z0-9._-]*|extra\.[a-z0-9][a-z0-9._-]*)$")

#: 父持有方式（01 §2.9.1：直接持有 = 子 Page 树内；引用持有 = Relation）
PARENT_MODES = ("direct", "reference")

#: 归档切片版本标签（`v1`、`v2`…；不可变链）
ARCHIVE_VERSION_RE = re.compile(r"^v[1-9][0-9]*$")
#: `template_sha256` 形态（模板文件内容 sha256；64 位小写 hex）
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_PART_DESCRIPTOR_KEYS = frozenset({"page_id", "section"})
_PARENT_KEYS = frozenset({"session_id", "mode"})
#: 归档索引键：`current` / `versions` 必填；`parts`（P2.4）记录每版覆盖范围
#: （`{vN: null}` = 整归档，`{vN: ["body.conclusions"]}` = 部分归档）
_ARCHIVE_KEYS = frozenset({"current", "versions", "parts"})
_LIFECYCLE_KEYS = frozenset({"suspended_at", "archived_at"})


def now_iso() -> str:
    """UTC ISO 时间戳（`+00:00`；与 federation pin 的时区口径一致）。"""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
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
    for key in _LIFECYCLE_KEYS:
        value = inputs.get(key)
        if value is not None:
            _require_timestamp(value, f"lifecycle_inputs.{key}")


def validate_card(data: Any) -> None:
    """校验 Session 卡（语义错误抛 :class:`CardError`，不返回布尔值）。"""

    if not isinstance(data, Mapping):
        raise CardError(f"Session 卡必须是 JSON 对象：{data!r}")
    unknown = set(data) - CARD_KEYS
    if unknown:
        raise CardError(
            f"Session 卡含非法字段：{sorted(unknown)}（白名单见 CARD_KEYS；"
            "无 kind/style/状态/闭合判据字段）"
        )
    missing = CARD_REQUIRED_KEYS - set(data)
    if missing:
        raise CardError(f"Session 卡缺字段：{sorted(missing)}")
    if data.get("schema") != SCHEMA:
        raise CardError(f"schema 必须是 {SCHEMA}，实际 {data.get('schema')!r}")

    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        raise CardError(f"session_id 形态非法：{session_id!r}（应为 ses-YYYYMMDD-<小写 slug>）")
    template_id = data.get("template_id")
    if not isinstance(template_id, str) or not TEMPLATE_ID_RE.match(template_id):
        raise CardError(f"template_id 形态非法：{template_id!r}（应为 stl-<slug>）")
    _require_text(data.get("template_version"), "template_version")
    _require_text(data.get("title"), "title")
    template_sha = data.get("template_sha256")
    if template_sha is not None and (
        not isinstance(template_sha, str) or not _SHA256_RE.match(template_sha)
    ):
        raise CardError(
            f"template_sha256 必须是 64 位小写 hex 或 null：{template_sha!r}"
            "（模板文件内容摘要，P2.4 承接 P2.2 初审 P3-1）"
        )

    _validate_parent(data.get("parent"))

    parts = data.get("parts")
    if not isinstance(parts, Mapping):
        raise CardError(f"parts 必须是对象：{parts!r}")
    for part, descriptor in parts.items():
        if not isinstance(part, str) or not PART_RE.match(part):
            raise CardError(f"parts 键不是合法 part 名：{part!r}")
        _validate_part_descriptor(part, descriptor)
    missing_parts = [part for part in SKELETON_PARTS if part not in parts]
    if missing_parts:
        raise CardError(f"parts 缺少骨架部分：{missing_parts}（模板不可删减元类骨架）")

    _validate_archive(data.get("archive"))
    _validate_lifecycle_inputs(data.get("lifecycle_inputs"))
    _require_timestamp(data.get("created_at"), "created_at")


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
) -> dict[str, Any]:
    """构造并校验一张新卡（**不含正文**，只有落位索引）。

    `template_sha256` 钉住创建时模板文件的内容摘要（P2.4）：同版本 `--force` 覆盖后，
    既有实例的卡能检出「模板语义已漂移」；算不出时写 `null`（不阻止建卡）。
    """

    card: dict[str, Any] = {
        "schema": SCHEMA,
        "session_id": session_id,
        "template_id": template_id,
        "template_version": template_version,
        "template_sha256": template_sha256,
        "title": title,
        "parent": dict(parent) if parent is not None else None,
        "parts": {part: dict(descriptor) for part, descriptor in parts.items()},
        "archive": dict(archive) if archive is not None else {"current": None, "versions": []},
        "lifecycle_inputs": (
            dict(lifecycle_inputs)
            if lifecycle_inputs is not None
            else {"suspended_at": None, "archived_at": None}
        ),
        "created_at": created_at or now_iso(),
    }
    validate_card(card)
    return card


def card_bytes(card: Mapping[str, Any]) -> bytes:
    """卡的落盘字节（UTF-8、缩进 2、尾随换行；File 权威，sha256 由写入方算）。"""

    validate_card(card)
    return (json.dumps(card, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def next_archive_version(card: Mapping[str, Any]) -> str:
    """下一个归档版本（`vN+1`；首次为 `v1`）——只读卡索引，不看磁盘。"""

    archive = card.get("archive") or {}
    versions = archive.get("versions") or []
    if not versions:
        return "v1"
    return f"v{max(archive_version_number(item) for item in versions) + 1}"


def with_archive_version(
    card: Mapping[str, Any], version: str, *, parts: list[str] | None = None
) -> dict[str, Any]:
    """在卡上登记一个归档版本（`versions` 追加、`current` 前移、`parts` 记覆盖范围）。

    `parts=None` = 整归档；`parts=["body.conclusions"]` = 部分归档。历史版本一律保留
    （01 §2.9.1「v2 取代 v1，历史保留」——切片文件本身也不可删改）。
    """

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
    validate_card(updated)
    return updated


def load_card(session: SessionRef) -> dict[str, Any]:
    """读并校验某个 session 的卡（`<session>/files/session.json`）。"""

    card_path = session.card_path
    try:
        text = card_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CardError(f"session 卡不存在：{card_path}") from exc
    except OSError as exc:
        raise CardError(f"session 卡不可读：{card_path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CardError(f"session 卡不是合法 JSON：{card_path}（{exc}）") from exc
    validate_card(data)
    return dict(data)


def write_card(session: SessionRef, card: Mapping[str, Any]) -> Path:
    """受管改写卡的字节（`PutFile` 更新 + 全量物化），返回卡文件路径。

    为什么不直接写文件：卡的字节是受管 File（`files/manifest.json` 记 sha256），
    绕过承载层直写会让整棵 Space 在校验时判为 `file_hash_mismatch`。生命周期输入、
    P2.4 的归档索引更新都必须走这里。
    """

    payload = card_bytes(card)
    if session.project_ref is None:
        raise CardError(f"改写卡需要所属项目（Space 落点不可推）：{session.session_id}")
    space = session.project_ref.space_ref
    model, page_paths = _substrate.load_model(space)
    rel = _substrate.rel_posix(space.root, session.root)
    owner = next((page_id for page_id, path in page_paths.items() if path == rel), None)
    if owner is None:
        raise CardError(f"session 根页不在 Page 树中（落点 {rel!r}）：{session.session_id}")
    record = next(
        (
            item
            for item in model.files.values()
            if item.owner_page_id == owner and item.filename == CARD_FILENAME
        ),
        None,
    )
    if record is None:
        raise CardError(f"session 根页没有 {CARD_FILENAME} 文件记录：{session.session_id}")
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=owner,
                filename=CARD_FILENAME,
                media_type=record.media_type,
                size=len(payload),
                sha256=hashlib.sha256(payload).hexdigest(),
                file_id=record.file_id,
            ),
        )
    except CommandRejected as exc:  # pragma: no cover - 正常路径不会触发
        raise CardError(f"Session 卡更新被拒绝：{exc}") from exc
    _substrate.save_model(space, model, page_paths=page_paths, blobs={record.file_id: payload})
    return session.card_path
