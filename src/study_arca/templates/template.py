"""模板值对象与骨架校验（P3.0：从 `session/template.py` 上提为级别无关的模板层）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9（术语链：元类→模板→实例；
四级同构）+ `02-施工路线图.md` P3.0 行（统一模板层：继承与组合、跨级模板引用）。

模板是**数据文档**（不是代码）：注册后才可用（先定义再使用），且自身版本化。
本模块只负责「文档 ↔ 值对象」、继承合并与骨架校验；目录布局与两级查找在
:mod:`study_arca.templates.registry`，从模板生成实例在
:mod:`study_arca.entity.instantiate`。

本包是**级别无关**的：session 族与叙事族走同一套解析、校验、注册机制；级别差异只由
`entity_kind`（一等字段，取值见 :mod:`study_arca.entity.kinds`）与骨架常量表达。

继承与组合（P3.1R 口径）：

- `extends: <template_id>@<version>`（P3.0 继承机器保留，新范式不再使用）；
- `features: [<template_id>@<version>, ...]`（P3.1R 组合索引）——入口模板实例化时把各
  特征模板的 sections 并进生效集：入口 sections 保序在前、同 `part` 入口覆盖、其余追加
  （:func:`compose_feature`）；特征模板是片段（`role=feature`），不做骨架校验；
- 组件模板 `component: true`（`role=component`）铺出的实体自动为组件 session；
- 合并顺序：先 `extends` 继承合并，再 `features` 组合展开；骨架对**最终生效集**校验；
- `inherited_sha256` 记录解析时**父模板/特征模板文件内容**的 sha256（不落盘，加载时重算）；
- 父/特征被同版本 `--force` 覆盖后，子模板文件不变，但生效语义变了——
  由 `effective_sha256` 检出（沿 P2.4 漂移口径）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from ..entity.kinds import (
    KINDS,
    NARRATIVE_KINDS,
    NARRATIVE_SKELETON_PARTS,
    SESSION,
    SESSION_SKELETON_PARTS,
    EntityKind,
)
from ..refs import TEMPLATE_ID_RE
from .errors import TemplateError
from .parts import (
    DIRECTORY_PAGE_POLICIES,
    PART_RE,
    RESERVED_PAGE_ENTRY_NAMES,
    part_dirname,
)

#: 模板 schema 标量
TEMPLATE_SCHEMA = "arca.session-template/1"
#: 模板版本标量形态（`1`、`1.2`、`2026-11-30` 均可；按点分段数值比较）
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
#: 部分落位策略（P2.2 三形态）
PAGE_POLICIES = ("inline", "own-page", "sub-pages")
#: 模板角色（P3.1R）：entry = 业务实例化入口；feature = 特征片段（被 features 组合）；
#: component = 组件 session（随宿主，不直接做业务入口）
TEMPLATE_ROLES = ("entry", "feature", "component")
#: 模板顶层键白名单（P3.1R 增补 `features` / `role` / `tag` / `component`；
#: P3.3 W10 增补 `skills[]`——机器可读的 skill 钩子）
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
        "extends",
        "features",
        "role",
        "tag",
        "component",
        "skills",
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
    "archive": "归档",
    # P3.1R 特征段落（标签=受控词汇锚点，标题只是人读面貌）
    "goal": "目标",
    "progress": "进展",
    "conclusions": "结论",
    "participants": "参与方",
    "survey": "调查与来源",
    "materials": "材料",
    # P8.1 视图谱系（view-）的规范化段落
    "view-definition": "视图定义",
    "view-outputs": "输出与格式",
    # 旧 sheet 名（body.* 已不是骨架保留字，但仍是合法 section 名；保留默认展示名
    # 让历史模板/测试数据读起来不失真——纯展示，无校验含义）
    "body.goal": "目标与意图",
    "body.progress": "规划与进展",
    "body.conclusions": "结论与产出",
}

#: `sub-pages` 容器「直接持有」的下一级实体种类（P3.0 跨级方向校验）。
#: 口径 = 直接持有（不是 cite 的任意向下链）：book→chapter、chapter→section、
#: section→session、session→session（session 的嵌套直接持有，01 §2.9.1）。
DIRECT_CHILD_KINDS = {
    "session": (SESSION.name,),
    "section": (SESSION.name,),
    "chapter": ("section",),
    "book": ("chapter",),
}

#: skill 名形态（`interactive-writing` 这类小写短名；`skill:` 钩子的机器可读版）
SKILL_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")

#: 继承深度 lint 阈值（超过则注册回执带 warning；不硬拒）
MAX_INHERITANCE_DEPTH = 3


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
    """一份已解析、已校验的 session-like / 叙事级模板版本。

    `sections` 在注册/加载后是**生效集**（继承与特征组合已合并）；`extends` 保留声明，
    `inherited_sha256` 是解析时父模板文件内容的 sha256（仅内存，不落盘）。
    """

    template_id: str
    name: str
    description: str
    version: str
    sections: tuple[Section, ...]
    allowed_child_templates: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    #: 模板服务的实体级别（P2.5）：`session` 或 section/chapter/book
    entity_kind: str = SESSION.name
    #: 模板继承声明（P3.0）：`<template_id>@<version>`；None = 无继承
    extends: str | None = None
    #: 解析时父模板**文件内容** sha256（不落盘；由注册表加载/注册时填入）
    inherited_sha256: str | None = None
    #: extends 祖先链文件摘要（直接父→祖父…；派生不落盘——祖父被覆盖也能检出）
    ancestor_sha256: tuple[tuple[str, str], ...] = ()
    #: 特征组合各特征文件摘要（按 features 声明顺序；派生不落盘——非末位覆盖也检出）
    feature_sha256: tuple[tuple[str, str], ...] = ()
    #: 特征组合（P3.1R）：启用的特征模板 `<id>@<version>` 清单（组合索引）
    features: tuple[str, ...] = ()
    #: 模板角色：entry / feature / component（P3.1R）
    role: str = "entry"
    #: 特征标签（受控词汇 topic/task/interactive/survey/material；entry 可空）
    tag: str | None = None
    #: 组件模板标记（`component: true`；与 role=component 互锁）
    component: bool = False
    #: 机器可读的 skill 钩子（P3.3 W10）：模板依赖的 skill 名清单（可空）
    skills: tuple[str, ...] = ()
    #: 生效标签（派生，不落盘）：本模板 tag ∪ 各特征模板 tag
    feature_tags: tuple[str, ...] = ()

    @property
    def kind(self) -> EntityKind:
        return KINDS[self.entity_kind]

    def section(self, part: str) -> Section | None:
        for section in self.sections:
            if section.part == part:
                return section
        return None

    def to_dict(self) -> dict[str, Any]:
        """落盘形态（不写 `inherited_sha256` / `feature_tags`：它们是派生值）。"""

        payload: dict[str, Any] = {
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
        if self.extends is not None:
            payload["extends"] = self.extends
        if self.role != "entry":
            payload["role"] = self.role
        if self.tag is not None:
            payload["tag"] = self.tag
        if self.component:
            payload["component"] = True
        if self.features:
            payload["features"] = list(self.features)
        if self.skills:
            payload["skills"] = list(self.skills)
        return payload

    def effective_dict(self) -> dict[str, Any]:
        """生效语义形态（含祖先/特征哈希映射；用于计算 `effective_sha256`）。

        `inherited_sha256` 只钉**直接父**文件字节（P3.0 旧口径）；P2-1 起生效摘要另带
        `ancestor_sha256`（完整 extends 链）与 `feature_sha256`（全部参与特征，按声明序），
        任何祖先或被组合特征被 `--force` 覆盖都会改变 effective 摘要 → 实例漂移可检出。
        """

        payload = self.to_dict()
        payload["inherited_sha256"] = self.inherited_sha256
        payload["ancestor_sha256"] = [list(item) for item in self.ancestor_sha256]
        payload["feature_sha256"] = [list(item) for item in self.feature_sha256]
        return payload

    def effective_bytes(self) -> bytes:
        """生效语义的稳定序列化（`sort_keys`：与内存字段顺序无关）。"""

        return (
            json.dumps(self.effective_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")

    def to_bytes(self) -> bytes:
        return (json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    def with_inherited(self, parent: "Template", inherited_sha256: str) -> "Template":
        """返回「本模板（子）继承 parent 后」的生效值对象（不修改自身）。"""

        return merge_templates(self, parent, inherited_sha256=inherited_sha256)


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


def parse_extends(value: Any) -> tuple[str, str]:
    """`<template_id>@<version>` → `(id, version)`；形态非法抛 :class:`TemplateError`。"""

    if not isinstance(value, str):
        raise TemplateError(f"extends 必须是 `<template_id>@<version>` 字符串：{value!r}")
    template_id, _sep, version = value.strip().rpartition("@")
    if not template_id or not TEMPLATE_ID_RE.match(template_id) or not VERSION_RE.match(version):
        raise TemplateError(
            f"extends 形态非法：{value!r}（应为 `<template_id>@<version>`，"
            "如 `ntl-parent@1`；必须显式钉版本）"
        )
    return template_id, version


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
                f"sections[{index}].sub_template 形态非法：{sub_template!r}（应为 stp-/vtl-/tst-/ftl-/cmp-/ntl-<slug>）"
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
    """JSON 文档 → :class:`Template`（含结构校验；不合法抛 :class:`TemplateError`）。

    带 `extends` 的模板此处只做**自身**校验：骨架要等注册表解析父模板、合并生效集后
    再验（:func:`validate_skeleton`）。
    """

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
    if template_id.startswith(("stl-", "stp-", "vtl-", "tst-", "ftl-", "cmp-")) and entity_kind != SESSION.name:
        raise TemplateError(
            f"{template_id.split('-', 1)[0]}- 模板只能是 session 级：{template_id!r} "
            f"声明 entity_kind={entity_kind!r}（叙事级模板请用 ntl- 前缀）"
        )
    if template_id.startswith("ntl-") and entity_kind not in {
        item.name for item in NARRATIVE_KINDS
    }:
        raise TemplateError(
            f"ntl- 模板必须声明叙事级 entity_kind（section/chapter/book）："
            f"{template_id!r} 声明 {entity_kind!r}"
            "（session 级模板请用 stp-/vtl-/tst-/ftl-/cmp- 前缀）"
        )

    component_flag = data.get("component", False)
    if not isinstance(component_flag, bool):
        raise TemplateError(f"component 必须是布尔：{component_flag!r}")
    role = data.get("role", "component" if component_flag else "entry")
    if role not in TEMPLATE_ROLES:
        raise TemplateError(
            f"role 必须是 {'/'.join(TEMPLATE_ROLES)}：{role!r}"
        )
    if component_flag != (role == "component"):
        raise TemplateError(
            f"component 标记与 role 不一致：component={component_flag!r}, role={role!r}"
            "（组件模板 = component:true + role=component）"
        )
    tag = data.get("tag")
    if tag is not None:
        from ..entity.features import FEATURE_ORDER

        if tag not in FEATURE_ORDER:
            raise TemplateError(
                f"tag 必须是受控词汇之一 {'/'.join(FEATURE_ORDER)}：{tag!r}"
            )
    if role == "feature" and tag is None:
        raise TemplateError(
            f"特征模板必须声明 tag（受控词汇标签）：{template_id!r}"
        )
    if role == "component" and tag is not None:
        raise TemplateError(
            f"组件模板不声明 tag（组件不是标签）：{template_id!r} tag={tag!r}"
        )

    _check_prefix_role(template_id, role, component=component_flag)

    extends_raw = data.get("extends")
    extends = None
    if extends_raw is not None:
        parent_id, parent_version = parse_extends(extends_raw)
        extends = f"{parent_id}@{parent_version}"
    if role == "feature" and extends is not None:
        raise TemplateError(
            f"特征模板不支持 extends（组合即展开，不叠继承）：{template_id!r}"
        )

    features: list[str] = []
    for item in _require_sequence(data.get("features"), "features"):
        feature_id, feature_version = parse_extends(item)
        reference = f"{feature_id}@{feature_version}"
        if feature_id == template_id:
            raise TemplateError(f"features 不能引用模板自身：{reference}")
        if reference in features:
            raise TemplateError(f"features 重复：{reference}")
        features.append(reference)
    if features and role != "entry":
        raise TemplateError(
            f"只有 entry 模板可以做组合索引（声明 features[]）：{template_id!r} role={role!r}"
        )
    if entity_kind != SESSION.name and (features or tag is not None):
        raise TemplateError(
            f"features/tag 是 session 层机制：{template_id!r} 是 {entity_kind} 级模板。"
            "section 性质由持有拓扑决定（A19 §2.10.5）——section/chapter/book 不声明特征标签"
        )

    skills: list[str] = []
    for item in _require_sequence(data.get("skills"), "skills"):
        if not isinstance(item, str) or not SKILL_NAME_RE.match(item.strip()):
            raise TemplateError(
                f"skills 元素形态非法：{item!r}（应为小写短名，如 interactive-writing）"
            )
        skill_name = item.strip()
        if skill_name in skills:
            raise TemplateError(f"skills 重复：{skill_name}")
        skills.append(skill_name)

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
        extends=extends,
        features=tuple(features),
        role=role,
        tag=tag,
        component=component_flag,
        skills=tuple(skills),
    )
    validate_template(template)
    return template


def _check_prefix_role(template_id: str, role: str, *, component: bool) -> None:
    """前缀 ↔ 角色互锁（P3.1R 前缀表，防「换个前缀就绕开入口/组件限制」）。"""

    prefix = template_id.split("-", 1)[0]
    expected = {
        "stp": "entry",
        "vtl": "entry",
        "stl": "entry",
        "ntl": "entry",
        "tst": "feature",
        "ftl": "feature",
        "cmp": "component",
    }[prefix]
    if role != expected:
        raise TemplateError(
            f"模板前缀 {prefix}- 与角色互锁：应为 role={expected}，实际 role={role!r}"
            f"（{template_id!r}）"
        )
    if prefix == "cmp" and not component:
        raise TemplateError(f"cmp- 模板必须声明 component:true：{template_id!r}")


def validate_structure(template: Template) -> None:
    """模板自身的结构校验（重复 part、保留目录名、特征段落契约；不含骨架完整性）。"""

    seen: dict[str, Section] = {}
    for section in template.sections:
        if section.part in seen:
            raise TemplateError(f"part 重复：{section.part!r}（一个模板里每个 part 只能有一个 section）")
        seen[section.part] = section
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
    if template.role == "feature" and template.tag is not None:
        from ..entity.features import FEATURE_SECTIONS

        required = FEATURE_SECTIONS[template.tag]
        missing = [part for part in required if part not in seen]
        if missing:
            raise TemplateError(
                f"特征模板 {template.template_id} 的标签 {template.tag!r} 要求段落 "
                f"{list(required)}，缺少 {missing}（段落契约是标签的形式后果）"
            )


def validate_skeleton(template: Template) -> None:
    """骨架校验（对**生效集**做；注册即拒；01 §2.10「可扩展、不可删减」）。

    骨架按模板声明的 `entity_kind` 取：session 与叙事级同构 = 摘要 + 正文
    （归档可选——骨架校验不要求 archive 部分，模板可自行加上）。特征模板是**片段**
    （被组合展开进 entry 模板），不做骨架校验。
    """

    if template.role == "feature":
        return
    seen = {section.part: section for section in template.sections}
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


def validate_template(template: Template) -> None:
    """结构校验 +（无继承时）骨架校验。

    有 `extends` 的模板骨架要等合并父模板后再验——注册表负责（P3.0）。
    """

    validate_structure(template)
    if template.extends is None:
        validate_skeleton(template)


def merge_templates(child: Template, parent: Template, *, inherited_sha256: str) -> Template:
    """把子模板叠加到父模板上，返回**生效集**值对象（P3.0 继承合并）。

    - 父 sections 保序；子同 `part` 覆盖、新 `part` 追加；
    - `allowed_child_templates` / `constraints` 取父 ∪ 子（保序去重）；
    - 名称/描述/版本/`entity_kind` 取子；`extends` 保留；`inherited_sha256` 记录父文件摘要。
    """

    if parent.entity_kind != child.entity_kind:
        raise TemplateError(
            f"模板 {child.template_id}@{child.version}（{child.entity_kind} 级）不能继承 "
            f"{parent.template_id}@{parent.version}（{parent.entity_kind} 级）：跨级别继承不允许"
        )
    merged: dict[str, Section] = {section.part: section for section in parent.sections}
    order: list[str] = [section.part for section in parent.sections]
    for section in child.sections:
        if section.part not in merged:
            order.append(section.part)
        merged[section.part] = section
    allowed = tuple(
        dict.fromkeys(parent.allowed_child_templates + child.allowed_child_templates)
    )
    constraints = tuple(dict.fromkeys(parent.constraints + child.constraints))
    skills = tuple(dict.fromkeys(parent.skills + child.skills))
    return replace(
        child,
        sections=tuple(merged[part] for part in order),
        allowed_child_templates=allowed,
        constraints=constraints,
        skills=skills,
        inherited_sha256=inherited_sha256,
    )


def compose_feature(base: Template, feature: Template) -> Template:
    """把特征模板 sections 并进入口模板（P3.1R 组合展开；**不是继承**）。

    - 入口模板 sections 保序在前；特征模板只**追加**新 part，同 part 由入口模板覆盖；
    - `allowed_child_templates` / `constraints` 取 base ∪ feature（保序去重）；
    - 名称/描述/版本/角色/标签/features 全取 base；`inherited_sha256` **不动**（它只属
      extends 直接父语义；特征文件摘要由注册表写入 `feature_sha256` 有序映射）。
    """

    merged: dict[str, Section] = {section.part: section for section in base.sections}
    order: list[str] = [section.part for section in base.sections]
    for section in feature.sections:
        if section.part not in merged:
            order.append(section.part)
            merged[section.part] = section
        # 同 part：入口模板的定义优先（组合不覆盖入口骨架与段落策略）
    allowed = tuple(
        dict.fromkeys(base.allowed_child_templates + feature.allowed_child_templates)
    )
    constraints = tuple(dict.fromkeys(base.constraints + feature.constraints))
    skills = tuple(dict.fromkeys(base.skills + feature.skills))
    return replace(
        base,
        sections=tuple(merged[part] for part in order),
        allowed_child_templates=allowed,
        constraints=constraints,
        skills=skills,
    )


def allowed_child_kinds(kind: EntityKind) -> tuple[str, ...]:
    """`sub-pages` 容器允许持有的子实体种类（直接持有下一级；P3.0 方向校验）。"""

    return DIRECT_CHILD_KINDS.get(kind.name, ())


def validate_sub_template_direction(host: Template, target: Template) -> None:
    """`sub_template` 引用的实体种类必须是宿主能**直接持有**的下一级。

    例：book 模板 `sub_template` 引 chapter ✓；section 模板引 chapter ✗（反向/越级）。
    注册时引用可解析 → 直接拒；实例化时再兜底一次（前向声明可能后注册成错误级别）。
    """

    allowed = allowed_child_kinds(host.kind)
    if target.entity_kind not in allowed:
        raise TemplateError(
            f"模板 {host.template_id}@{host.version}（{host.entity_kind} 级）的 sub_template "
            f"不能引用 {target.template_id}@{target.version}（{target.entity_kind} 级）："
            f"{host.entity_kind} 级只能直接持有 {'/'.join(allowed) or '（无）'} 级"
        )


def section_for_part(template: Template, part: str) -> Section:
    section = template.section(part)
    if section is None:
        raise TemplateError(f"模板 {template.template_id} 没有 part：{part!r}")
    return section


def replace_sections(template: Template, sections: Sequence[Section]) -> Template:
    """返回替换 sections 后的模板副本（其余字段不动；供实例化期预铺段落用）。"""

    return replace(template, sections=tuple(sections))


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
