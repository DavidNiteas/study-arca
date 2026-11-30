"""instantiate：模板 → Page 子树 + Session 卡。

设计权威：`research/p2-session-design.md` §4.1（Session → Page 组）+ §4.2（承载表）+
§5.2（先定义再使用、版本化）+ 01 §2.9.3（Session 是 Project 子树内部再一层子树）。

展开规则（`page_policy` 三形态）：

| page_policy | 物理形态 | 卡的 part 落位 |
|---|---|---|
| `inline` | 写进 session 根页 `index.md` 的同名 section（`## <部分名>`） | `{page_id: 根页, section: <part>}` |
| `own-page` | session 根页下的独立子页（目录名取 part 末段，如 `goal/`） | `{page_id: 该子页, section: null}` |
| `sub-pages` | 子页目录容器（占位说明允许的子 session 类型；子 session 由后续批次创建） | `{page_id: 容器页, section: null}` |

- 每部分生成**说明性占位正文**（如「目标与意图（待填）」+ 模板 description 的指引），
  不预填业务内容；
- Session 卡写 `files/session.json`（File 权威，01 §2.9.3 推荐口径）——卡只记落位索引，
  **不复制正文**；
- 创建时把模板版本钉进卡（`template_version`），模板后续演进不改既有实例。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.identity.ids import mint_id
from arca_wiki.core.space import commands as wiki_commands

from .. import refs
from ..refs import ProjectRef, SessionRef
from . import _substrate, card as card_mod, template as template_mod
from .errors import SessionError
from .registry import TemplateRegistry

#: 卡作为 File 落在 session 根页的 `files/` 下
CARD_MEDIA_TYPE = "application/json"


def _now() -> datetime:
    return datetime.now()


def _slug_from(title: str, slug: str | None) -> str:
    """session slug：显式或由标题派生（非 ASCII 退化为稳定短哈希，与 project 同法）。"""

    raw = (slug or "").strip().lower()
    if not raw:
        raw = refs.slugify(title)
    raw = re.sub(r"[^a-z0-9-]+", "-", raw).strip("-")
    if not raw:
        raw = refs.slugify(title)
    if not raw or not re.match(r"^[a-z0-9][a-z0-9-]{0,63}$", raw):
        raise SessionError(
            f"session slug 非法：{raw!r}（应为小写 [a-z0-9-]；用 --slug 指定 ASCII 短名）"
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


def _inline_block(section: template_mod.Section, template: template_mod.Template) -> str:
    """`inline` 部分的占位块（根页内的 section）。"""

    block = f"## {section.display_title}（待填）\n"
    guidance = _guidance(section, template)
    if guidance:
        block += f"\n{guidance}\n"
    return block


def _section_placeholder(section: template_mod.Section, template: template_mod.Template) -> str:
    """独立子页/容器页的占位正文（页面标题已在 page.json，正文只放指引）。"""

    lines = [f"（待填）{section.display_title}"]
    if section.page_policy == "sub-pages":
        allowed = (
            f"允许的子模板：`{section.sub_template}`。"
            if section.sub_template
            else "子 session 类型不限定（父模板未声明 sub_template）。"
        )
        lines.append(f"本部分以子 session 承载。{allowed}")
    guidance = _guidance(section, template)
    if guidance:
        lines.append(guidance)
    return "\n\n".join(lines) + "\n"


def _root_content(template: template_mod.Template) -> str:
    """session 根页正文：内联 section 按模板顺序落成 `## <部分名>` 块。

    摘要若不在根页（模板把它落到独立页），根页给一句指路，避免根页空白。
    """

    blocks: list[str] = []
    abstract = template.section(card_mod.ABSTRACT_PART)
    if abstract is not None and abstract.page_policy != "inline":
        blocks.append(f"摘要见子页：{abstract.display_title}。\n")
    for section in template.sections:
        if section.page_policy == "inline":
            blocks.append(_inline_block(section, template))
    return "\n".join(blocks)


def _root_page_id(page_paths: dict[str, str], session_rel: str) -> str:
    """按物理落点反查 session 根页的 PageId（卡不存根页 id，路径是权威落点）。"""

    for page_id, relative in page_paths.items():
        if relative == session_rel:
            return page_id
    raise SessionError(f"Page 树里没有落点为 {session_rel!r} 的页面（session 根页缺失）")


def _parent_context(
    project: ProjectRef,
    parent: SessionRef,
    template_id: str,
    registry: TemplateRegistry,
) -> tuple[dict[str, Any], template_mod.Template, str]:
    """校验直接持有关联，返回（父卡, 父模板, 子 session 的挂载 PageId）。

    挂载页规则：父模板里若有一个 `sub-pages` 部分显式声明 `sub_template` = 本模板，
    子 session 挂在该部分页下（§4.1 的 `progress/<sub-session>/` 形态）；否则挂在
    父 session 根页下。
    """

    parent_card = card_mod.load_card(parent)
    if parent.project_ref is not None and parent.project_ref.project_id != project.project_id:
        raise SessionError(
            f"父 session 属于另一个项目（{parent.project_ref.project_id}）：{parent.session_id}"
        )
    parent_template = registry.load(
        parent_card["template_id"], parent_card["template_version"]
    ).template
    allowed = parent_template.allowed_child_templates
    if allowed and template_id not in allowed:
        raise SessionError(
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



def instantiate(
    project: ProjectRef,
    *,
    template_id: str,
    title: str,
    slug: str | None = None,
    template_version: str | None = None,
    parent: SessionRef | None = None,
    date: datetime | None = None,
) -> dict[str, Any]:
    """按已注册模板实例化一个 session（模板 → Page 子树 + 卡）。"""

    if not isinstance(project, ProjectRef):
        raise SessionError(f"project 必须是 ProjectRef：{project!r}")
    if parent is not None and not isinstance(parent, SessionRef):
        raise SessionError(f"parent 必须是 SessionRef：{parent!r}")
    display_title = (title or "").strip()
    if not display_title:
        raise SessionError("session 标题不能为空（--title）")

    registry = TemplateRegistry(project=project)
    registered = registry.load(template_id, template_version)
    template = registered.template
    # P2.4（承接 P2.2 初审 P3-1）：把模板**文件字节**的 sha256 钉进卡——同版本 --force
    # 覆盖后，既有实例能靠它检出「模板语义已漂移」（`sa session show` 报 [WARN]）。
    template_sha256 = hashlib.sha256(registered.path.read_bytes()).hexdigest()

    if parent is not None:
        _parent_card, _parent_template, container_page = _parent_context(
            project, parent, template.template_id, registry
        )
    else:
        container_page = ""

    stamp = date or _now()
    session_id = f"ses-{stamp:%Y%m%d}-{_slug_from(display_title, slug)}"
    if not refs.SESSION_ID_RE.match(session_id):
        raise SessionError(f"session_id 非法：{session_id!r}（应为 ses-YYYYMMDD-<小写 slug>）")

    project_root = project.root
    for existing in refs.iter_session_dirs(project_root):
        if existing.name == session_id:
            raise SessionError(
                f"session_id 在项目内已存在：{session_id}（{existing}）；换 --slug 或改标题"
            )

    space = project.space_ref
    model, page_paths = _substrate.load_model(space)

    record = refs.read_project_record(project_root)
    project_root_page = record.get("root_page_id")
    if not isinstance(project_root_page, str) or project_root_page not in model.pages:
        raise SessionError(
            f"项目记录里的 root_page_id 不在 Page 树中：{project_root_page!r}（{project_root}）"
        )

    if parent is not None:
        attach_parent = container_page
        if not attach_parent or attach_parent not in model.pages:
            attach_parent = _root_page_id(page_paths, _substrate.rel_posix(space.root, parent.root))
    else:
        attach_parent = project_root_page

    # 物理落点由**挂载页的实际路径**决定（嵌套子 session 挂在父的某个部分页下，
    # 例如 `<父>/progress/<子>`；顶层 session 挂在项目根页下 = 项目目录直属）。
    parent_rel = page_paths.get(attach_parent)
    if parent_rel is None:
        raise SessionError(f"挂载页没有物理落点：{attach_parent}（Page 树与目录映射不一致）")
    session_rel = f"{parent_rel}/{session_id}" if parent_rel else session_id
    session_root = space.root / session_rel
    if session_root.exists():
        raise SessionError(f"session 目录已存在：{session_root}（换 --slug 或改标题）")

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
        raise SessionError(f"session 根页创建被拒绝：{exc}") from exc
    page_paths[root_page_id] = session_rel
    pages.append(
        {
            "page_id": root_page_id,
            "part": None,
            "page_policy": None,
            "title": display_title,
            "path": session_rel,
            "role": "session-root",
        }
    )

    used_names: set[str] = set()
    for section in template.sections:
        if section.page_policy == "inline":
            parts[section.part] = {"page_id": root_page_id, "section": section.part}
            continue
        page_id = mint_id("page")
        dirname = _part_dirname(section.part, used_names)
        relative = f"{session_rel}/{dirname}"
        try:
            model, _receipt = wiki_commands.apply_command(
                model,
                wiki_commands.CreatePage(
                    parent_id=root_page_id,
                    title=section.display_title,
                    page_id=page_id,
                    content=_section_placeholder(section, template),
                ),
            )
        except CommandRejected as exc:
            raise SessionError(f"部分 {section.part!r} 的子页创建被拒绝：{exc}") from exc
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
        session_id=session_id,
        template_id=template.template_id,
        template_version=template.version,
        template_sha256=template_sha256,
        title=display_title,
        parts=parts,
        parent=(
            {"session_id": parent.session_id, "mode": "direct"} if parent is not None else None
        ),
    )

    payload_bytes = card_mod.card_bytes(card)
    file_id = mint_id("file")
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=root_page_id,
                filename=card_mod.CARD_FILENAME,
                media_type=CARD_MEDIA_TYPE,
                size=len(payload_bytes),
                sha256=hashlib.sha256(payload_bytes).hexdigest(),
                file_id=file_id,
            ),
        )
    except CommandRejected as exc:
        raise SessionError(f"Session 卡写入被拒绝：{exc}") from exc

    _substrate.save_model(space, model, page_paths=page_paths, blobs={file_id: payload_bytes})

    payload_parts = {
        part: {**descriptor, "path": page_paths.get(descriptor["page_id"])}
        for part, descriptor in parts.items()
    }
    return {
        "session_id": session_id,
        "session_ref": str(session_root),
        "project_id": project.project_id,
        "title": display_title,
        "template_id": template.template_id,
        "template_version": template.version,
        "template_sha256": template_sha256,
        "template_source": registered.level,
        "root_page_id": root_page_id,
        "pages": pages,
        "parts": payload_parts,
        "card_path": str(session_root / refs.SESSION_CARD_REL),
        "card": card,
    }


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
        raise SessionError(f"父 session 缺少所属项目，无法实例化子 session：{parent.session_id}")
    return instantiate(
        parent.project_ref,
        template_id=template_id,
        title=title,
        slug=slug,
        template_version=template_version,
        parent=parent,
        date=date,
    )
