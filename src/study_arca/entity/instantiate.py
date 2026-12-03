"""instantiate：模板 → Page 子树 + 实体卡（四级共用一份实现）。

设计权威：`research/p2-session-design.md` §4.1（Session → Page 组）+ §4.2（承载表）+
§5.2（先定义再使用、版本化）+ 01 §2.9.3（2026-11-30 四级同构裁定）。

展开规则（`page_policy` 三形态；四级一致）：

| page_policy | 物理形态 | 卡的 part 落位 |
|---|---|---|
| `inline` | 写进实体根页 `index.md` 的同名 section（`## <部分名>`） | `{page_id: 根页, section: <part>}` |
| `own-page` | 实体根页下的独立子页（目录名取 part 末段，如 `goal/`） | `{page_id: 该子页, section: null}` |
| `sub-pages` | 子页目录容器（占位说明允许的子模板类型；子实体由后续批次创建） | `{page_id: 容器页, section: null}` |

- 每部分生成**说明性占位正文**（如「目标与意图（待填）」+ 模板 description 的指引），
  不预填业务内容；
- 实体卡写 `files/<kind>.json`（File 权威）——卡只记落位索引，**不复制正文**；
- 创建时把模板版本钉进卡（`template_version`）+ 模板文件摘要（`template_sha256`）。

落点（P2.5 施工报告 §2）：叙事级实体与 session 同层，是**项目根页下的一级实体**
（`<project>/<sec-…>/`）；session 支持嵌套（`parent` 直接持有），叙事级不支持。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any, Mapping, Sequence

from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.identity.ids import mint_id
from arca_wiki.core.space import commands as wiki_commands

from .. import refs
from ..refs import EntityRef, ProjectRef, SessionRef
from ..templates import template as template_mod
from . import _substrate, card as card_mod, kinds
from .errors import NarrativeError
from .features import (
    FEATURE_SECTION_GUIDANCE,
    FEATURE_SECTION_TITLES,
    contracted_sections,
    lineage_prefix,
    order_tags,
)
from .kinds import ABSTRACT_PART, BODY_PART, SESSION, EntityKind

#: 卡作为 File 落在实体根页的 `files/` 下
CARD_MEDIA_TYPE = "application/json"
#: 需要写约定锚点的段落（标签的形式后果；锚点字面量 `{#part}`，与标题解耦）
ANCHOR_PARTS = frozenset(
    part
    for label in ("task", "interactive", "survey", "material")
    for part in contracted_sections([label])
)


def _now() -> datetime:
    return datetime.now()


def _slug_from(title: str, slug: str | None, kind: EntityKind = SESSION) -> str:
    """实体 slug：显式或由标题派生（非 ASCII 退化为稳定短哈希，与 project 同法）。"""

    raw = (slug or "").strip().lower()
    if not raw:
        raw = refs.slugify(title)
    raw = re.sub(r"[^a-z0-9-]+", "-", raw).strip("-")
    if not raw:
        raw = refs.slugify(title)
    if not raw or not re.match(r"^[a-z0-9][a-z0-9-]{0,63}$", raw):
        raise NarrativeError(
            f"{kind.name} slug 非法：{raw!r}（应为小写 [a-z0-9-]；用 --slug 指定 ASCII 短名）"
        )
    return raw


def _part_dirname(part: str, used: set[str]) -> str:
    """part → 物理目录名（末段安全化；同级重名追加 `-2`）。"""

    base = template_mod.part_dirname(part)
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def _guidance(section: template_mod.Section, template: template_mod.Template) -> str:
    return (section.description or template.description or "").strip()


def _anchor_suffix(part: str) -> str:
    """约定段落的锚点字面量（`{#part}`）；普通 section 无锚点。"""

    return f" {{#{part}}}" if part in ANCHOR_PARTS else ""


def _inline_block(section: template_mod.Section, template: template_mod.Template) -> str:
    """`inline` 部分的占位块（根页内的 section）。"""

    block = f"## {section.display_title}（待填）{_anchor_suffix(section.part)}\n"
    guidance = _guidance(section, template)
    if guidance:
        block += f"\n{guidance}\n"
    return block


def _section_placeholder(
    section: template_mod.Section, template: template_mod.Template, kind: EntityKind
) -> str:
    """独立子页/容器页的占位正文（页面标题已在 page.json，正文只放指引）。

    约定段落若被模板放到独立页，也在正文首行带同样的锚点（人读标题与锚点解耦）。
    """

    heading = f"## {section.display_title}{_anchor_suffix(section.part)}"
    lines = [f"{heading}\n", f"（待填）{section.display_title}"]
    if section.page_policy == "sub-pages":
        allowed = (
            f"允许的子模板：`{section.sub_template}`。"
            if section.sub_template
            else "子实体类型不限定（父模板未声明 sub_template）。"
        )
        lines.append(f"本部分以子 {kind.name} 承载。{allowed}")
    guidance = _guidance(section, template)
    if guidance:
        lines.append(guidance)
    return "\n\n".join(lines) + "\n"


def _root_content(template: template_mod.Template) -> str:
    """实体根页正文：内联 section 按模板顺序落成 `## <部分名>` 块。"""

    blocks: list[str] = []
    abstract = template.section(ABSTRACT_PART)
    if abstract is not None and abstract.page_policy != "inline":
        blocks.append(f"摘要见子页：{abstract.display_title}。\n")
    for section in template.sections:
        if section.page_policy == "inline":
            blocks.append(_inline_block(section, template))
    return "\n".join(blocks)


def _root_page_id(page_paths: dict[str, str], entity_rel: str, kind: EntityKind) -> str:
    """按物理落点反查实体根页的 PageId（卡不存根页 id，路径是权威落点）。"""

    for page_id, relative in page_paths.items():
        if relative == entity_rel:
            return page_id
    raise NarrativeError(
        f"Page 树里没有落点为 {entity_rel!r} 的页面（{kind.name} 根页缺失）"
    )


def _parent_context(
    project: ProjectRef,
    parent: SessionRef,
    template_id: str,
    registry: Any,
    workspace: Any = None,
) -> tuple[dict[str, Any], template_mod.Template, str]:
    """校验直接持有关联，返回（父卡, 父模板, 子 session 的挂载 PageId）。

    `workspace`（P5.0 批化）：父实体可能只在内存批写器里（同批新建），卡读取走批写器。
    """

    parent_card = (
        workspace.load_card(parent.session_id)
        if workspace is not None
        else card_mod.load_card(parent)
    )
    if parent.project_ref is not None and parent.project_ref.project_id != project.project_id:
        raise NarrativeError(
            f"父 session 属于另一个项目（{parent.project_ref.project_id}）：{parent.session_id}"
        )
    parent_template = registry.load(
        parent_card["template_id"], parent_card["template_version"]
    ).template
    allowed = parent_template.allowed_child_templates
    if allowed and template_id not in allowed:
        raise NarrativeError(
            f"父模板 {parent_template.template_id}@{parent_template.version} 不允许子模板 "
            f"{template_id!r}（允许：{', '.join(allowed)}）"
        )
    container = ""
    for section in parent_template.sections:
        if section.page_policy == "sub-pages" and section.sub_template == template_id:
            descriptor = parent_card["parts"].get(section.part)
            if descriptor is not None:
                container = descriptor["page_id"]
                break
    return parent_card, parent_template, container


def _check_template_kind(template: template_mod.Template, kind: EntityKind) -> None:
    """模板声明的 `entity_kind` 必须与要实例化的级别一致（防拿 section 模板建 book）。"""

    if template.entity_kind != kind.name:
        raise NarrativeError(
            f"模板 {template.template_id}@{template.version} 是 {template.entity_kind} 级模板，"
            f"不能用于创建 {kind.name}（模板 entity_kind={template.entity_kind!r}）"
        )


def _check_role(template: template_mod.Template) -> None:
    """实例化入口限制（P3.1R）：特征模板被组合引用，组件模板随宿主，均不是业务入口。"""

    if template.role == "feature":
        raise NarrativeError(
            f"模板 {template.template_id}@{template.version} 是特征模板（tag={template.tag!r}），"
            "不能直接实例化：请用一个声明 features[] 的组合模板（组合索引）创建实例"
        )
    if template.role == "component":
        raise NarrativeError(
            f"模板 {template.template_id}@{template.version} 是组件模板，不能作为业务入口："
            "请用 `sa session add-component <宿主> --template ...` 挂到宿主下"
        )


def _ensure_feature_sections(
    template: template_mod.Template,
) -> template_mod.Template:
    """打标签 → 预铺规范化段落（P3.1R 段落契约）。

    构建期（而非事后检查）就保证「标记在」：启用标签后，模板生效集若缺对应段落，
    补一个 inline（空内容占位）的 section。特征模板本身已声明这些段落时不会被重复添加
    （模板可自定义标题/落位策略，段落契约只认锚点）。
    """

    tags = template.feature_tags
    if not tags:
        return template
    parts = contracted_sections(tags)
    present = {section.part for section in template.sections}
    added = [
        template_mod.Section(
            part=part,
            page_policy="inline",
            required=False,
            title=FEATURE_SECTION_TITLES.get(part),
            description=FEATURE_SECTION_GUIDANCE.get(part),
        )
        for part in parts
        if part not in present
    ]
    if not added:
        return template
    return template_mod.replace_sections(template, template.sections + tuple(added))


def _check_sub_templates(registry: Any, template: template_mod.Template, kind: EntityKind) -> None:
    """实例化期组合校验（P3.0）：`sub_template` 必须可解析，且方向 = 直接持有下一级。

    注册期对未注册的 `sub_template` 只 warning（前向声明）；真正建实例时解析不到
    或方向不对 → 硬拒（不创建任何页面/卡）。
    """

    for section in template.sections:
        target_id = section.sub_template
        if not target_id:
            continue
        try:
            target = registry.load(target_id).template
        except template_mod.TemplateError as exc:
            raise NarrativeError(
                f"{kind.name} 模板 {template.template_id}@{template.version} 的 section "
                f"{section.part!r} 引用的 sub_template {target_id} 不可解析：{exc}"
            ) from exc
        try:
            template_mod.validate_sub_template_direction(template, target)
        except template_mod.TemplateError as exc:
            raise NarrativeError(str(exc)) from exc


def _ref_for(kind: EntityKind, entity_id: str, project: ProjectRef, root: Any):
    if kind.name == "session":
        return SessionRef(entity_id, project, root)
    return EntityRef(kind=kind.name, entity_id=entity_id, project_ref=project, root_dir=root)


def _meta_skeleton_template(kind: EntityKind) -> template_mod.Template:
    """叙事级裸骨架模板（P3.3 W3）：不查注册表，直接按元类骨架铺页。

    设计依据：A19 §2.10.5——chapter/book「不发模板不发标签（永缓）」，section 的性质
    由持有拓扑决定；`section/chapter/book new` 因此**不需要**业务模板。骨架 = 摘要
    （inline）+ 正文（inline）；归档可选、不预铺（`sa <entity> archive` 照常可用）。
    """

    sections = (
        template_mod.Section(
            part=ABSTRACT_PART,
            page_policy="inline",
            required=True,
            title=template_mod.DEFAULT_TITLES[ABSTRACT_PART],
            description="一页以内说清这是什么、为什么存在；编排层不承诺业务结构。",
        ),
        template_mod.Section(
            part=BODY_PART,
            page_policy="inline",
            required=True,
            title=template_mod.DEFAULT_TITLES[BODY_PART],
            description="自由正文：编排说明、持有人脉络；语义规范见对应 skill。",
        ),
    )
    return template_mod.Template(
        template_id="",
        name=f"{kind.label} 元类骨架",
        description="叙事级裸骨架（由元类直接铺页，不依赖注册模板）。",
        version="0",
        sections=sections,
        entity_kind=kind.name,
        role="entry",
    )


def instantiate(
    project: ProjectRef,
    *,
    template_id: str | None,
    title: str,
    slug: str | None = None,
    template_version: str | None = None,
    parent: SessionRef | None = None,
    date: datetime | None = None,
    kind: EntityKind = SESSION,
    cites: Sequence[Mapping[str, Any]] | None = None,
    allow_component: bool = False,
    workspace: Any = None,
) -> dict[str, Any]:
    """按已注册模板实例化一个实体（模板 → Page 子树 + 卡）。

    `allow_component=True`：只给组件挂载路径用（`session add-component`）；普通业务入口
    对特征模板/组件模板均硬拒（P3.1R 入口限制）。

    `template_id=None`（P3.3 W3）：叙事级裸骨架实例——不查模板注册表，直接按元类骨架
    （摘要 + 正文）铺页；session 仍必须给模板。

    `workspace`（P5.0 批化）：可选的内存批写器（迁移 apply 用）。给了它就**不**自己
    载入/物化 Space——模型从批写器取、卡从批写器读（同批新建的父实体只在内存）、
    结果交给批写器累积，由调用方统一落盘。批写器需实现 ``load_model()`` /
    ``load_card(entity_id)`` / ``commit(model, page_paths, blobs)`` /
    ``entity_exists(entity_id, kind_name)`` 四个端口。
    """

    if not isinstance(project, ProjectRef):
        raise NarrativeError(f"project 必须是 ProjectRef：{project!r}")
    if parent is not None and not isinstance(parent, SessionRef):
        raise NarrativeError(f"parent 必须是 SessionRef：{parent!r}")
    if parent is not None and not kind.supports_parent:
        raise NarrativeError(
            f"{kind.name} 不支持 parent（叙事级实体是项目下的一级实体，P2.5 归属口径）"
        )
    if not kind.supports_cites and cites:
        raise NarrativeError(f"{kind.name} 卡没有 cites 字段（跨级引用只在叙事级）")
    display_title = (title or "").strip()
    if not display_title:
        raise NarrativeError(f"{kind.name} 标题不能为空（--title）")
    if cites:
        # 存在性检查（结构校验在卡层；这里需要项目上下文）——指向不存在实体即拒
        from . import cites as cites_mod

        cites = cites_mod.normalize(project, cites, host_kind=kind)

    from ..templates.registry import TemplateRegistry

    registry = TemplateRegistry(project=project)
    if template_id is None:
        if kind.name == SESSION.name:
            raise NarrativeError(
                "session new 需要 --template（session 由模板铺出）；"
                "裸骨架实例只对 section/chapter/book 开放（编排层不发业务模板）"
            )
        if parent is not None:  # pragma: no cover - 叙事级不支持 parent，前面已拒
            raise NarrativeError(f"{kind.name} 不支持 parent")
        registered = None
        template = _meta_skeleton_template(kind)
        tags: tuple[str, ...] = ()
        component = False
        template_sha256: str | None = None
        container_page = ""
    else:
        registered = registry.load(template_id, template_version)
        template = registered.template
        _check_template_kind(template, kind)
        if allow_component:
            if template.role != "component":
                raise NarrativeError(
                    f"模板 {template.template_id}@{template.version} 不是组件模板"
                    f"（role={template.role!r}）；组件挂载只能使用 component:true 模板"
                )
            if parent is None:
                raise NarrativeError("组件 session 必须给宿主（parent）：组件随宿主存在")
        else:
            _check_role(template)
        _check_sub_templates(registry, template, kind)
        template = _ensure_feature_sections(template)
        tags = order_tags(template.feature_tags)
        component = template.role == "component"
        # P2.4（承接 P2.2 初审 P3-1）：把模板**生效语义**的 sha256 钉进卡。
        # 无继承无组合 = 模板文件字节 sha256；有继承/组合 = 合并后的生效语义摘要
        # （父被 --force 覆盖 → 新实例摘要随之变化，沿 P2.4 漂移检测口径）。
        template_sha256 = registered.effective_sha256

        if parent is not None:
            _parent_card, _parent_template, container_page = _parent_context(
                project, parent, template.template_id, registry, workspace
            )
        else:
            container_page = ""

    stamp = date or _now()
    id_prefix = (
        # P3-2：前缀只认入口模板的**根标签**（features 不参与派生）
        lineage_prefix(template.tag) if kind.name == SESSION.name else kind.id_prefix
    )
    entity_id = f"{id_prefix}-{stamp:%Y%m%d}-{_slug_from(display_title, slug, kind)}"
    if not kind.id_re().match(entity_id):
        raise NarrativeError(
            f"{kind.id_field} 非法：{entity_id!r}"
            f"（应为 {id_prefix}-YYYYMMDD-<小写 slug>）"
        )

    project_root = project.root
    if workspace is not None:
        # 批写器维护「本批已建 id + 磁盘既有 id（一次扫描缓存）」，避免每实体全树 walk。
        if workspace.entity_exists(entity_id, kind.name):
            raise NarrativeError(
                f"{kind.id_field} 在项目内已存在：{entity_id}；换 --slug 或改标题"
            )
    else:
        for existing in refs.iter_entity_dirs(project_root, kind.name):
            if existing.name == entity_id:
                raise NarrativeError(
                    f"{kind.id_field} 在项目内已存在：{entity_id}（{existing}）；换 --slug 或改标题"
                )

    space = project.space_ref
    if workspace is not None:
        model, page_paths = workspace.load_model()
    else:
        model, page_paths = _substrate.load_model(space)

    record = refs.read_project_record(project_root)
    project_root_page = record.get("root_page_id")
    if not isinstance(project_root_page, str) or project_root_page not in model.pages:
        raise NarrativeError(
            f"项目记录里的 root_page_id 不在 Page 树中：{project_root_page!r}（{project_root}）"
        )

    if parent is not None:
        attach_parent = container_page
        if not attach_parent or attach_parent not in model.pages:
            attach_parent = _root_page_id(
                page_paths,
                _substrate.rel_posix(space.root, parent.root),
                kind,
            )
    else:
        attach_parent = project_root_page

    # 物理落点由**挂载页的实际路径**决定（嵌套子 session 挂在父的某个部分页下）。
    parent_rel = page_paths.get(attach_parent)
    if parent_rel is None:
        raise NarrativeError(
            f"挂载页没有物理落点：{attach_parent}（Page 树与目录映射不一致）"
        )
    entity_rel = f"{parent_rel}/{entity_id}" if parent_rel else entity_id
    entity_root = space.root / entity_rel
    if entity_root.exists():
        raise NarrativeError(
            f"{kind.name} 目录已存在：{entity_root}（换 --slug 或改标题）"
        )

    pages: list[dict[str, Any]] = []
    parts: dict[str, dict[str, Any]] = {}
    page_paths = dict(page_paths)

    root_page_id = mint_id("page")
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.CreatePage(
                parent_id=attach_parent,
                title=display_title,
                page_id=root_page_id,
                content=_root_content(template),
            ),
        )
    except CommandRejected as exc:
        raise NarrativeError(f"{kind.name} 根页创建被拒绝：{exc}") from exc
    page_paths[root_page_id] = entity_rel
    pages.append(
        {
            "page_id": root_page_id,
            "part": None,
            "page_policy": None,
            "title": display_title,
            "path": entity_rel,
            "role": f"{kind.name}-root",
        }
    )

    used_names: set[str] = set()
    for section in template.sections:
        if section.page_policy == "inline":
            parts[section.part] = {"page_id": root_page_id, "section": section.part}
            continue
        page_id = mint_id("page")
        dirname = _part_dirname(section.part, used_names)
        relative = f"{entity_rel}/{dirname}"
        try:
            model, _receipt = wiki_commands.apply_command(
                model,
                wiki_commands.CreatePage(
                    parent_id=root_page_id,
                    title=section.display_title,
                    page_id=page_id,
                    content=_section_placeholder(section, template, kind),
                ),
            )
        except CommandRejected as exc:
            raise NarrativeError(
                f"部分 {section.part!r} 的子页创建被拒绝：{exc}"
            ) from exc
        page_paths[page_id] = relative
        parts[section.part] = {"page_id": page_id, "section": None}
        pages.append(
            {
                "page_id": page_id,
                "part": section.part,
                "page_policy": section.page_policy,
                "title": section.display_title,
                "path": relative,
                "role": "section",
            }
        )

    card = card_mod.new_card(
        kind,
        entity_id=entity_id,
        template_id=(template.template_id if registered is not None else None),
        template_version=(template.version if registered is not None else None),
        template_sha256=template_sha256,
        title=display_title,
        parts=parts,
        parent=(
            {"session_id": parent.session_id, "mode": "direct"}
            if parent is not None
            else None
        ),
        cites=cites,
        features=tags,
        component=component,
    )

    payload_bytes = card_mod.card_bytes(card, kind)
    file_id = mint_id("file")
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=root_page_id,
                filename=kind.card_filename,
                media_type=CARD_MEDIA_TYPE,
                size=len(payload_bytes),
                sha256=hashlib.sha256(payload_bytes).hexdigest(),
                file_id=file_id,
            ),
        )
    except CommandRejected as exc:
        raise NarrativeError(f"{kind.label} 卡写入被拒绝：{exc}") from exc

    if workspace is not None:
        workspace.commit(model, page_paths, {file_id: payload_bytes})
    else:
        _substrate.save_model(space, model, page_paths=page_paths, blobs={file_id: payload_bytes})

    payload_parts = {
        part: {**descriptor, "path": page_paths.get(descriptor["page_id"])}
        for part, descriptor in parts.items()
    }
    payload: dict[str, Any] = {
        "kind": kind.name,
        "entity_id": entity_id,
        "entity_ref": str(entity_root),
        "project_id": project.project_id,
        "title": display_title,
        "template_id": (template.template_id if registered is not None else None),
        "template_version": (template.version if registered is not None else None),
        "template_sha256": template_sha256,
        "template_source": (registered.level if registered is not None else "meta-skeleton"),
        "role": template.role,
        "component": component,
        "features": list(tags),
        "root_page_id": root_page_id,
        "pages": pages,
        "parts": payload_parts,
        "card_path": str(entity_root / "files" / kind.card_filename),
        "card": card,
    }
    if kind.name == "session":
        # P2.2 公开面保持：session 回执仍带 session_id/session_ref（同值别名）
        payload["session_id"] = entity_id
        payload["session_ref"] = str(entity_root)
    return payload


def add_child_session(
    parent: SessionRef,
    *,
    template_id: str,
    title: str,
    slug: str | None = None,
    template_version: str | None = None,
    date: datetime | None = None,
) -> dict[str, Any]:
    """建直接持有的子 session（子 Page 树在父 session 目录内，01 §2.9.1）。"""

    if parent.project_ref is None:
        raise NarrativeError(
            f"父 session 缺少所属项目，无法实例化子 session：{parent.session_id}"
        )
    return instantiate(
        parent.project_ref,
        template_id=template_id,
        title=title,
        slug=slug,
        template_version=template_version,
        parent=parent,
        date=date,
        kind=SESSION,
    )


def add_component(
    host: SessionRef,
    *,
    template_id: str,
    title: str,
    slug: str | None = None,
    template_version: str | None = None,
    date: datetime | None = None,
    workspace: Any = None,
) -> dict[str, Any]:
    """在宿主下挂一个组件 session（P3.1R §2.10.4：显式创建、不自动铺）。"""

    if host.project_ref is None:
        raise NarrativeError(
            f"宿主 session 缺少所属项目，无法挂组件：{host.session_id}"
        )
    return instantiate(
        host.project_ref,
        template_id=template_id,
        title=title,
        slug=slug,
        template_version=template_version,
        parent=host,
        date=date,
        kind=SESSION,
        allow_component=True,
        workspace=workspace,
    )


#: 供 narrative 门面使用的显式导出（kind 常量）
__all__ = [
    "ANCHOR_PARTS",
    "CARD_MEDIA_TYPE",
    "ABSTRACT_PART",
    "add_child_session",
    "add_component",
    "instantiate",
    "_part_dirname",
    "_substrate",
    "_slug_from",
    "kinds",
]
