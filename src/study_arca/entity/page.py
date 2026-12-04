"""Page 级操作原语（P3.3 W1/W4）：File 挂载 + 正文受管写。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.10.5（page 及以下 = schema 硬校验）
+ `research/p33-business-walkthrough.md` §4 W1/W4。

分层口径：本模块是**entity 层对 Page 的操作面**（不是 session 专属）：

- :func:`attach_file`：把一个本地文件挂进**指定实体的根页**（或显式 PageId）的 `files/`
  ——读字节 → `PutFile`（受管 File 记录）→ `manifest.json` 随全量物化刷新；返回
  FileId / sha256 / size。同名文件已在该页时**更新同一条 File 记录**（同一 FileId），
  而不是再插一条记录（`files/` 物理按文件名落盘，两条记录同名会互相覆盖）。
- :func:`write_body`：受管改写实体某个 part 的正文（条件写：`expected_revision`）。
  inline part 只替换该段的块，不动其他段；独立页 part 整页覆盖。
- :func:`write_page_text`：`_substrate.write_page_text` 的公开入口（W4「转正」）。

材料段联动（W1）：卡 `features` 含 `material` 且卡里有 `materials` part 时，`attach_file`
自动向该段落追加一条登记行（sha256 + 名称 + FileId）——段落契约由 API 兜底，调用方不必
记得手写（`skill:material-mount` 的格式仍是人读惯例，不替代本兜底）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping

from . import _substrate, card as card_mod
from .kinds import BODY_PART
from .errors import SessionError

#: 扩展名 → 标准 MIME（未知一律 `application/octet-stream`，不猜）
MEDIA_TYPES = {
    ".json": "application/json",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
DEFAULT_MEDIA_TYPE = "application/octet-stream"

#: 需要带 `{#part}` 锚点的约定段落（与 :data:`study_arca.entity.instantiate.ANCHOR_PARTS` 同口径；
#: 这里本地声明是为了不把 page 原语绑到 instantiate 模块）
ANCHOR_PARTS = frozenset({"goal", "progress", "conclusions", "participants", "survey", "materials"})


def _entity_space(entity: Any) -> Any:
    project = getattr(entity, "project_ref", None)
    if project is None:
        raise SessionError(
            f"实体缺少所属项目，Page 操作无落点：{getattr(entity, 'entity_id', entity)!r}"
        )
    return project.space_ref


def _entity_root_page(entity: Any) -> tuple[Any, dict[str, str], str]:
    space = _entity_space(entity)
    model, page_paths = _substrate.load_model(space)
    page_id = _substrate.owner_page_id(space, page_paths, entity.root)
    if page_id is None:
        raise SessionError(
            f"实体根页不在 Page 树中（落点 {entity.root}）：{getattr(entity, 'entity_id', entity)!r}"
        )
    return space, page_paths, page_id


# ---------------------------------------------------------------------------
# 正文（W4）
# ---------------------------------------------------------------------------


def write_page_text(
    space: Any,
    *,
    page_id: str,
    text: str,
    expected_revision: str | None = None,
    model: Any = None,
    page_paths: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """公开的受管正文写入（`_substrate.write_page_text` 的对外名字，W4「转正」）。

    `model`/`page_paths` 可传入调用方刚加载的模型（P7.3：省掉写入面的第二次全量 load；
    失败封闭性由 `save_space` 的写前校验 + 增量判定兜底）。
    """

    return _substrate.write_page_text(
        space,
        page_id=page_id,
        text=text,
        expected_revision=expected_revision,
        model=model,
        page_paths=page_paths,
    )


def read_page_text(space: Any, page_id: str) -> str:
    """读一个 plain Page 的当前正文（不存在或非字符串正文返回空串）。"""

    model, _page_paths = _substrate.load_model(space)
    record = model.pages.get(page_id)
    if record is None:
        return ""
    content = record.content
    return content if isinstance(content, str) else ""


def _part_display_title(entity: Any, card: Mapping[str, Any], part: str) -> str:
    """part 的人读标题：优先按卡钉住的模板解析；解析不到退回骨架默认名。"""

    from ..templates.template import DEFAULT_TITLES

    template_id = card.get("template_id")
    project = getattr(entity, "project_ref", None)
    if template_id and project is not None:
        try:
            from ..templates.registry import TemplateRegistry

            template = TemplateRegistry(project=project).load(
                template_id, card.get("template_version")
            ).template
            section = template.section(part)
            if section is not None:
                return section.display_title
        except Exception:  # noqa: BLE001 - 模板已删/漂移时退回默认标题（正文仍可写）
            pass
    return DEFAULT_TITLES.get(part, part)


def _heading_matches(line: str, part: str, title: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("## "):
        return False
    content = stripped[3:].strip()
    if f"{{#{part}}}" in content:
        return True
    plain = content.replace(f"{{#{part}}}", "").strip()
    return bool(title) and plain.startswith(title)


def _replace_section(text: str, part: str, title: str, body: str) -> str:
    """把 `text` 里 part 对应的 `##` 段整段替换为 `body`；找不到就在文末新建该段。"""

    anchor = f" {{#{part}}}" if part in ANCHOR_PARTS else ""
    heading = f"## {title}{anchor}"
    block_lines = [heading, ""] + body.rstrip("\n").splitlines()
    lines = text.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if _heading_matches(line, part, title)),
        None,
    )
    if start is None:
        head = lines if text.strip() else []
        if head:
            return "\n".join(head).rstrip("\n") + "\n\n" + "\n".join(block_lines) + "\n"
        return "\n".join(block_lines) + "\n"
    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("# ") or stripped.startswith("## "):
            end = index
            break
    new_lines = lines[:start] + block_lines
    if end < len(lines):
        new_lines += [""] + lines[end:]
    return "\n".join(new_lines).rstrip("\n") + "\n"


def write_body(
    entity: Any,
    text: str,
    *,
    part: str = BODY_PART,
    expected_revision: str | None = None,
) -> dict[str, Any]:
    """受管改写实体某 part 的正文（inline 段替换 / 独立页整页覆盖）。

    `expected_revision` 非空即条件写：顶到别人改过的版本就 `revision_conflict` 拒绝
    （承载层 `WriteContent(expected_revision=…)` 的前置校验）。
    """

    if not isinstance(text, str):
        raise SessionError(f"正文必须是字符串：{text!r}")
    card = card_mod.load_card(entity)
    descriptor = card["parts"].get(part)
    if descriptor is None:
        raise SessionError(
            f"实体 {getattr(entity, 'entity_id', entity)!r} 没有 part {part!r}"
            f"（卡的 parts：{sorted(card['parts'])}）；换 --body-part"
        )
    space = _entity_space(entity)
    page_id = descriptor["page_id"]
    anchored = part in ANCHOR_PARTS
    loaded_model = None
    loaded_paths: Mapping[str, str] | None = None
    if descriptor["section"] is None:
        # 独立页：整页正文就是这个 part
        final_text = text if text.endswith("\n") or not text else text + "\n"
    else:
        title = _part_display_title(entity, card, part)
        # P7.3：读旧正文与写入共用一次 load（原来 read_page_text + write_page_text 各扫一遍）
        loaded_model, loaded_paths = _substrate.load_model(space)
        record = loaded_model.pages.get(page_id)
        current = (
            record.content if record is not None and isinstance(record.content, str) else ""
        )
        final_text = _replace_section(current, part, title, text)
    receipt = write_page_text(
        space,
        page_id=page_id,
        text=final_text,
        expected_revision=expected_revision,
        model=loaded_model,
        page_paths=loaded_paths,
    )
    return {
        "kind": getattr(entity, "kind", card.get("schema")),
        "entity_id": getattr(entity, "entity_id", None),
        "part": part,
        "page_id": page_id,
        "page_revision": receipt["page_revision"],
        "content_sha256": hashlib.sha256(final_text.encode("utf-8")).hexdigest(),
        "content_bytes": len(final_text.encode("utf-8")),
        "anchored": anchored,
    }


# ---------------------------------------------------------------------------
# File 挂载（W1）
# ---------------------------------------------------------------------------


def _media_type_for(path: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    return MEDIA_TYPES.get(path.suffix.lower(), DEFAULT_MEDIA_TYPE)


def _materials_registration_line(
    filename: str, *, file_id: str, sha256: str, size: int
) -> str:
    return (
        f"- `{filename}`（FileId `{file_id}`；sha256 `{sha256[:12]}…`；{size} B）"
        "｜由 attach 自动登记"
    )


def _register_material(
    entity: Any,
    *,
    page_id: str | None,
    filename: str,
    file_id: str,
    sha256: str,
    size: int,
) -> dict[str, Any]:
    """材料段登记（W1 联动）：只在实体确实「打材料标签 + 有 materials part」时生效。"""

    try:
        card = card_mod.load_card(entity)
    except Exception as exc:  # noqa: BLE001 - 卡不可读时挂载仍成立，只跳过段落登记
        return {"registered": False, "reason": f"卡不可读：{exc}"}
    if "material" not in (card.get("features") or ()):
        return {"registered": False, "reason": "未打材料标签（无段落契约）"}
    descriptor = card["parts"].get("materials")
    if descriptor is None:
        return {"registered": False, "reason": "卡里没有 materials part"}
    target_page = descriptor["page_id"]
    if page_id is not None and target_page != page_id:
        return {
            "registered": False,
            "reason": "材料段在另一个页（非本次挂载页），未自动登记",
        }
    space = _entity_space(entity)
    current = read_page_text(space, target_page)
    marker = f"sha256 `{sha256[:12]}…`"
    if marker in current:
        return {"registered": False, "reason": "同 sha256 已在材料段登记", "page_id": target_page}
    line = _materials_registration_line(filename, file_id=file_id, sha256=sha256, size=size)
    title = _part_display_title(entity, card, "materials")
    updated = _upsert_line(current, "materials", title, filename, line)
    write_page_text(space, page_id=target_page, text=updated)
    return {"registered": True, "page_id": target_page, "line": line}


def _upsert_line(text: str, part: str, title: str, filename: str, line: str) -> str:
    """材料段登记是**按文件名 upsert**：同名材料更新原登记行，不同名追加。"""

    lines = text.splitlines()
    start = next(
        (index for index, item in enumerate(lines) if _heading_matches(item, part, title)),
        None,
    )
    if start is None:
        block = [f"## {title} {{#{part}}}", "", line]
        if text.strip():
            return text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n"
        return "\n".join(block) + "\n"
    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("# ") or stripped.startswith("## "):
            end = index
            break
    needle = f"`{filename}`"
    for index in range(start + 1, end):
        if needle in lines[index]:
            lines[index] = line
            return "\n".join(lines).rstrip("\n") + "\n"
    insert_at = end
    while insert_at > start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    new_lines = lines[:insert_at] + ["", line] + lines[insert_at:]
    return "\n".join(new_lines).rstrip("\n") + "\n"


def attach_file(
    target: Any,
    source_path: str | Path,
    *,
    name: str | None = None,
    media_type: str | None = None,
    page_id: str | None = None,
) -> dict[str, Any]:
    """把本地文件挂进目标实体根页（或显式 PageId）的 `files/`。

    返回 `{file_id, sha256, size, filename, page_id, path, media_type, updated,
    materials_registered}`。同名文件已在该页 → 更新同一条 File 记录（`updated=True`）。
    """

    source = Path(source_path)
    if not source.is_file():
        raise SessionError(f"挂载源不是文件（或不存在）：{source}")
    payload = source.read_bytes()
    filename = (name or source.name).strip()
    if not filename:
        raise SessionError("挂载文件名不能为空（--as）")
    media = _media_type_for(source if name is None else Path(filename), media_type)

    space, page_paths, root_page = _entity_root_page(target)
    target_page = page_id or root_page
    model, page_paths = _substrate.load_model(space)
    if target_page not in model.pages:
        raise SessionError(
            f"挂载页不在 Page 树中：{target_page}（实体根页 {root_page}）"
        )
    page_rel = page_paths.get(target_page)
    if page_rel is None:
        raise SessionError(
            f"挂载页没有物理落点：{target_page}（Page 树与目录映射不一致）"
        )
    stored = _substrate.put_file(
        space,
        page_id=target_page,
        filename=filename,
        payload=payload,
        media_type=media,
    )
    file_id = stored["file_id"]
    digest = stored["sha256"]

    registration = _register_material(
        target,
        page_id=page_id,
        filename=filename,
        file_id=file_id,
        sha256=digest,
        size=len(payload),
    )
    return {
        "kind": getattr(target, "kind", None),
        "entity_id": getattr(target, "entity_id", None),
        "file_id": file_id,
        "filename": filename,
        "sha256": digest,
        "size": len(payload),
        "media_type": media,
        "page_id": target_page,
        # 物理路径按**目标页**的实际落点拼（own-page / 跨实体 --page 同源）：
        # 用实体根拼会在子页挂载时返回不存在的路径（P2-1 初审实测）。
        "path": str(space.root / page_rel / "files" / filename),
        "updated": stored["updated"],
        "materials_registered": registration["registered"],
        "materials_registration": registration,
    }


__all__ = [
    "ANCHOR_PARTS",
    "DEFAULT_MEDIA_TYPE",
    "MEDIA_TYPES",
    "attach_file",
    "read_page_text",
    "write_body",
    "write_page_text",
]
