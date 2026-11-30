"""session-like 模板（`arca.session-template/1`）：元类的数据化具体形。

设计权威：`research/p2-session-design.md` §5.1（模板 schema 草案）+ 01 §2.9.1
（元类骨架：模板可扩展、不可删减）+ §2.9.3（框架只供机制，不教下游做事）。

模板是**数据文档**（不是代码）：注册后才可用（先定义再使用），且自身版本化。
本模块只负责「文档 ↔ 值对象」与骨架校验；目录布局与两级查找在 :mod:`.registry`，
从模板生成实例在 :mod:`.instantiate`。

与 §5.1 草案的差异（实现所需，非语义扩张）：

- `sections[]` 允许可选的 `title`（展示名，缺省按 part 取中文默认名）与 `description`
  （占位正文里的指引）；草案只有一个模板级 `description`，无法表达「各部分各自的指引」。
- `sections[]` 的 `versioned` 显式解析（默认：`archive` 部分为真，其余为假），P2.4 消费。
- 顶层字段白名单固定为 8 个键（`schema/id/name/description/version/sections/
  allowed_child_templates/constraints`）：草案示例里带 `*` 的必填标注变成解析期强制。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..refs import TEMPLATE_ID_RE
from ..entity.card import PART_RE
from ..entity.kinds import (
    KINDS,
    NARRATIVE_KINDS,
    NARRATIVE_SKELETON_PARTS,
    SESSION,
    SESSION_SKELETON_PARTS,
    EntityKind,
    kind_for_name,
)
from .errors import TemplateError

#: 模板 schema 标量
TEMPLATE_SCHEMA = "arca.session-template/1"
#: 模板版本标量形态（`1`、`1.2`、`2026-11-30` 均可；按点分段数值比较）
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
#: 部分落位策略（P2.2 三形态）
PAGE_POLICIES = ("inline", "own-page", "sub-pages")
#: 模板顶层键白名单（P2.5 增补 `entity_kind`：叙事级模板声明级别）
TEMPLATE_KEYS = frozenset(
    {
        "schema",
        "id",
        "name",
        "description",
        "version",
        "sections",
        "allowed_child_templates",
        "constraints",
        "entity_kind",
    }
)
#: section 键白名单
SECTION_KEYS = frozenset(
    {"part", "required", "page_policy", "title", "description", "sub_template", "versioned"}
)
#: 骨架部分的默认展示名（模板可覆盖）
DEFAULT_TITLES = {
    "abstract": "摘要",
    "body": "正文",
    "body.goal": "目标与意图",
    "body.progress": "规划与进展",
    "body.conclusions": "结论与产出",
    "archive": "归档",
}

#: Page 目录里的底座保留条目名：part 末段同名会让部分页写进底座自己的条目
#: （`files/` = 附属文件区；`page.json`/`index.md`/… = 页级产物；`.wiki` = 控制区）。
#: 与承载层 `arca_wiki.adapters.filesystem.layout` 的常量对齐——由
#: `test_reserved_entry_names_cover_layout_constants` 钉住，漂移即测试失败。
RESERVED_PAGE_ENTRY_NAMES = frozenset(
    {"files", ".wiki", "page.json", "index.md", "content.json", "index.manual.md"}
)

#: 需要物理目录的 page_policy（会生成 `<session>/<part 末段>/`，故受保留名约束）
DIRECTORY_PAGE_POLICIES = ("own-page", "sub-pages")


@dataclass(frozen=True)
class Section:
    """模板的一个部分：骨架部分或模板扩展 section。"""

    part: str
    page_policy: str
    required: bool = True
    title: str | None = None
    description: str | None = None
    sub_template: str | None = None
    versioned: bool = False

    @property
    def display_title(self) -> str:
        return self.title or DEFAULT_TITLES.get(self.part, self.part)

    @property
    def is_skeleton(self) -> bool:
        return self.part in SESSION_SKELETON_PARTS or self.part in NARRATIVE_SKELETON_PARTS

    def to_dict(self) -> dict[str, Any]:
        return {
            "part": self.part,
            "required": self.required,
            "page_policy": self.page_policy,
            "title": self.title,
            "description": self.description,
            "sub_template": self.sub_template,
            "versioned": self.versioned,
        }


@dataclass(frozen=True)
class Template:
    """一份已解析、已校验的 session-like / 叙事级模板版本。"""

    template_id: str
    name: str
    description: str
    version: str
    sections: tuple[Section, ...]
    allowed_child_templates: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    #: 模板服务的实体级别（P2.5）：`session`（stl-）或 section/chapter/book（ntl-）
    entity_kind: str = SESSION.name

    @property
    def kind(self) -> EntityKind:
        return KINDS[self.entity_kind]

    def section(self, part: str) -> Section | None:
        for section in self.sections:
            if section.part == part:
                return section
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TEMPLATE_SCHEMA,
            "id": self.template_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "sections": [section.to_dict() for section in self.sections],
            "allowed_child_templates": list(self.allowed_child_templates),
            "constraints": list(self.constraints),
            "entity_kind": self.entity_kind,
        }

    def to_bytes(self) -> bytes:
        return (json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TemplateError(f"{field_name} 必须是非空字符串：{value!r}")
    return value.strip()


def _optional_text(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    return _require_text(value, field_name)


def _require_sequence(value: Any, field_name: str) -> Sequence[Any]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise TemplateError(f"{field_name} 必须是数组：{value!r}")
    return value


def _parse_section(index: int, data: Any) -> Section:
    if not isinstance(data, Mapping):
        raise TemplateError(f"sections[{index}] 必须是对象：{data!r}")
    unknown = set(data) - SECTION_KEYS
    if unknown:
        raise TemplateError(f"sections[{index}] 含未知字段：{sorted(unknown)}")
    part = data.get("part")
    if not isinstance(part, str) or not PART_RE.match(part):
        raise TemplateError(f"sections[{index}].part 不合法：{part!r}")
    policy = data.get("page_policy")
    if policy not in PAGE_POLICIES:
        raise TemplateError(
            f"sections[{index}].page_policy 必须是 {'/'.join(PAGE_POLICIES)}：{policy!r}"
        )
    required = data.get("required", True)
    if not isinstance(required, bool):
        raise TemplateError(f"sections[{index}].required 必须是布尔：{required!r}")
    versioned = data.get("versioned")
    if versioned is None:
        versioned = part == "archive"
    elif not isinstance(versioned, bool):
        raise TemplateError(f"sections[{index}].versioned 必须是布尔：{versioned!r}")
    sub_template = _optional_text(data.get("sub_template"), f"sections[{index}].sub_template")
    if sub_template is not None:
        if not TEMPLATE_ID_RE.match(sub_template):
            raise TemplateError(
                f"sections[{index}].sub_template 形态非法：{sub_template!r}（应为 stl-/ntl-<slug>）"
            )
        if policy != "sub-pages":
            raise TemplateError(
                f"sections[{index}].sub_template 只用于 page_policy=sub-pages：{part!r}={policy!r}"
            )
    return Section(
        part=part,
        page_policy=policy,
        required=required,
        title=_optional_text(data.get("title"), f"sections[{index}].title"),
        description=_optional_text(data.get("description"), f"sections[{index}].description"),
        sub_template=sub_template,
        versioned=versioned,
    )


def parse_template(data: Any) -> Template:
    """JSON 文档 → :class:`Template`（含骨架校验；不合法抛 :class:`TemplateError`）。"""

    if not isinstance(data, Mapping):
        raise TemplateError(f"模板必须是 JSON 对象：{data!r}")
    unknown = set(data) - TEMPLATE_KEYS
    if unknown:
        raise TemplateError(f"模板含未知字段：{sorted(unknown)}")
    if data.get("schema") != TEMPLATE_SCHEMA:
        raise TemplateError(f"schema 必须是 {TEMPLATE_SCHEMA}，实际 {data.get('schema')!r}")
    template_id = data.get("id")
    if not isinstance(template_id, str) or not TEMPLATE_ID_RE.match(template_id):
        raise TemplateError(f"id 形态非法：{template_id!r}（应为 stl-/ntl-<slug>）")
    name = _require_text(data.get("name"), "name")
    description = _require_text(data.get("description"), "description")
    version = _require_text(data.get("version"), "version")
    if not VERSION_RE.match(version):
        raise TemplateError(f"version 形态非法：{version!r}（字母数字与 ._-，≤32）")

    entity_kind = data.get("entity_kind", SESSION.name)
    if not isinstance(entity_kind, str) or entity_kind not in KINDS:
        raise TemplateError(
            f"entity_kind 非法：{entity_kind!r}（应为 {'/'.join(KINDS)}）"
        )
    if template_id.startswith("stl-") and entity_kind != SESSION.name:
        raise TemplateError(
            f"stl- 模板只能是 session 级：{template_id!r} 声明 entity_kind={entity_kind!r}"
            "（叙事级模板请用 ntl- 前缀）"
        )
    if template_id.startswith("ntl-") and entity_kind not in {
        item.name for item in NARRATIVE_KINDS
    }:
        raise TemplateError(
            f"ntl- 模板必须声明叙事级 entity_kind（section/chapter/book）："
            f"{template_id!r} 声明 {entity_kind!r}"
            "（session 级模板请用 stl- 前缀）"
        )

    raw_sections = _require_sequence(data.get("sections"), "sections")
    if not raw_sections:
        raise TemplateError("sections 不能为空（模板至少覆盖元类骨架）")
    sections = tuple(_parse_section(index, item) for index, item in enumerate(raw_sections))

    allowed: list[str] = []
    for item in _require_sequence(data.get("allowed_child_templates"), "allowed_child_templates"):
        if not isinstance(item, str) or not TEMPLATE_ID_RE.match(item):
            raise TemplateError(f"allowed_child_templates 元素形态非法：{item!r}")
        allowed.append(item)

    constraints: list[str] = []
    for item in _require_sequence(data.get("constraints"), "constraints"):
        constraints.append(_require_text(item, "constraints[]"))

    template = Template(
        template_id=template_id,
        name=name,
        description=description,
        version=version,
        sections=sections,
        allowed_child_templates=tuple(allowed),
        constraints=tuple(constraints),
        entity_kind=entity_kind,
    )
    validate_template(template)
    return template


def part_dirname(part: str) -> str:
    """part → 物理目录基名（末段 + 文件系统安全化；与 :mod:`.instantiate` 的落目录同源）。"""

    base = part.split(".")[-1].lower()
    cleaned = re.sub(r"[^a-z0-9-]+", "-", base).strip("-")
    return cleaned or "part"


def validate_template(template: Template) -> None:
    """骨架与结构校验（注册即拒；01 §2.9.1「可扩展、不可删减」）。

    骨架按模板声明的 `entity_kind` 取（P2.5）：session 四部分；叙事级 = 摘要 + 正文
    （归档可选——骨架校验不要求 archive 部分，模板可自行加上）。
    """

    seen: dict[str, Section] = {}
    for section in template.sections:
        if section.part in seen:
            raise TemplateError(f"part 重复：{section.part!r}（一个模板里每个 part 只能有一个 section）")
        seen[section.part] = section

    skeleton = template.kind.skeleton_parts
    missing = [part for part in skeleton if part not in seen]
    if missing:
        raise TemplateError(
            f"模板 {template.template_id} 缺少元类骨架部分：{missing}"
            f"（{template.entity_kind} 骨架 = {' + '.join(skeleton)}；模板可扩展，不可删减）"
        )
    for part in skeleton:
        if not seen[part].required:
            raise TemplateError(
                f"骨架部分必须 required=true：{part!r}（骨架是元类不变量，不是可选配置）"
            )
    # 需要物理目录的部分：末段名不得撞底座保留条目（P2.2 终修 P1-1）
    for section in template.sections:
        if section.page_policy not in DIRECTORY_PAGE_POLICIES:
            continue
        dirname = part_dirname(section.part)
        if dirname in RESERVED_PAGE_ENTRY_NAMES:
            raise TemplateError(
                f"section {section.part!r}（page_policy={section.page_policy}）的物理目录名 "
                f"{dirname!r} 与载体保留名冲突（保留：{', '.join(sorted(RESERVED_PAGE_ENTRY_NAMES))}）；"
                "会写进底座自己的条目里（如 files/ 附属文件区），请改 section 名"
            )


def section_for_part(template: Template, part: str) -> Section:
    section = template.section(part)
    if section is None:
        raise TemplateError(f"模板 {template.template_id} 没有 part：{part!r}")
    return section


def version_key(version: str) -> tuple[Any, ...]:
    """版本排序键：点分段，全数字段按数值比较；其余段按字符串兜底（保证可比较）。"""

    numeric: list[int] = []
    for piece in version.split("."):
        if not piece.isdigit():
            return (0, version)
        numeric.append(int(piece))
    return (1, tuple(numeric), version)


def latest_version(versions: Sequence[str]) -> str:
    if not versions:
        raise TemplateError("没有可选版本")
    return max(versions, key=version_key)


def filename_for(template_id: str, version: str) -> str:
    """模板落盘文件名：`<id>.<version>.json`（同 id 多版本共存）。"""

    if not TEMPLATE_ID_RE.match(template_id):
        raise TemplateError(f"模板 id 形态非法：{template_id!r}")
    if not VERSION_RE.match(version):
        raise TemplateError(f"模板 version 形态非法：{version!r}")
    return f"{template_id}.{version}.json"


def parse_filename(filename: str) -> tuple[str, str] | None:
    """`<id>.<version>.json` → `(id, version)`；不符合命名口径返回 `None`。

    id 不含 `.`（正则保证），因此按**第一个点**切分：`stl-x.1.2.json` → `("stl-x", "1.2")`。
    """

    if not filename.endswith(".json"):
        return None
    stem = filename[: -len(".json")]
    template_id, dot, version = stem.partition(".")
    if not dot:
        return None
    if not TEMPLATE_ID_RE.match(template_id) or not VERSION_RE.match(version):
        return None
    return template_id, version
