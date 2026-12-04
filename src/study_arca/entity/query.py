"""实体只读查询：`list` / `show`（四级共用；不写任何东西）。

`list` 沿 P2.1 P3-6 惯例：坏卡在 stderr 告警但**不中断**列表——一个坏卡不该让整个
项目看不见自己的其他实体。

`show` 额外做**模板漂移检测**（P2.4 承接 P2.2 初审 P3-1）：卡里 `template_sha256` 与
当前注册表里同 id 同版本的**生效语义摘要**（`effective_sha256`，P3.0 继承后与文件摘要
可能不同）不一致 → stderr `[WARN]`。叙事级的 `cites` 在这里做**存在性检查**
（结构校验在卡层，存在性需要项目上下文）。
"""

from __future__ import annotations

import sys
from typing import Any

from .. import refs
from ..refs import ProjectRef
from . import _substrate, card as card_mod, lifecycle
from .component import is_component_card
from .errors import CardError, NarrativeError, TemplateError
from .kinds import SESSION, EntityKind


def _summary(card: dict[str, Any], root: Any, kind: EntityKind) -> dict[str, Any]:
    row: dict[str, Any] = {
        "kind": kind.name,
        kind.id_field: card[kind.id_field],
        "title": card["title"],
        "template_id": card.get("template_id"),
        "template_version": card.get("template_version"),
        "lifecycle": lifecycle.derive(card),
        "created_at": card["created_at"],
    }
    if kind.supports_parent:
        row["parent"] = card["parent"]
    if kind.supports_cites:
        row["cites"] = len(card.get("cites") or [])
    ref_key = "session_ref" if kind.name == "session" else "entity_ref"
    row[ref_key] = str(root)
    if kind.name == "session":
        row["session_id"] = card["session_id"]
    return row


def list_entities(project: ProjectRef, kind: EntityKind = SESSION) -> dict[str, Any]:
    """列出项目下某一级实体（session 含直接持有的嵌套子 session；按 id 排序）。

    组件 session 对业务视图**透明**（P3.1R §2.10.4）：继承宿主身份，不进实体清单。
    """

    if not isinstance(project, ProjectRef):
        raise NarrativeError(f"project 必须是 ProjectRef：{project!r}")
    rows: list[dict[str, Any]] = []
    for root in refs.iter_entity_dirs(project.root, kind.name):
        try:
            card = refs.read_entity_card(root)
            card_mod.validate_card(card, kind)
        except (CardError, refs.RefError) as exc:
            # P3-6：坏卡不静默跳过——如实告警（不中断）
            print(
                f"[WARN] 跳过无法读取的 {kind.name} 卡："
                f"{root / 'files' / kind.card_filename}（{exc}）",
                file=sys.stderr,
            )
            continue
        if is_component_card(card):
            continue
        rows.append(_summary(card, root, kind))
    rows.sort(key=lambda row: row[kind.id_field])
    key = "sessions" if kind.name == "session" else "entities"
    return {
        "kind": kind.name,
        "project_id": project.project_id,
        "project_ref": str(project.root),
        "count": len(rows),
        key: rows,
    }


def list_sessions(project: ProjectRef) -> dict[str, Any]:
    """列出项目下全部 session（P2.2 公开面，委托 :func:`list_entities`）。"""

    return list_entities(project, SESSION)


def template_drift(
    card: dict[str, Any], project: ProjectRef | None
) -> dict[str, Any] | None:
    """卡钉住的模板摘要 vs 当前注册表生效摘要（不一致/已不在注册表 → 返回漂移说明）。

    **不打印**（P3.2：`check` 复用同一判定，输出由调用方决定）；`show_entity` 负责告警。
    """

    pinned = card.get("template_sha256")
    if not pinned or project is None:
        return None
    from ..templates.registry import TemplateRegistry

    try:
        registered = TemplateRegistry(project=project).load(
            card.get("template_id"), card.get("template_version")
        )
    except TemplateError as exc:
        return {
            "drift": "unregistered",
            "pinned": pinned,
            "current": None,
            "error": str(exc),
        }
    current = registered.effective_sha256
    if current == pinned:
        return None
    return {
        "drift": "content_drift",
        "pinned": pinned,
        "current": current,
        "path": str(registered.path),
        "source": registered.level,
    }


def _warn_drift(card: dict[str, Any], kind: EntityKind, drift: dict[str, Any]) -> None:
    """把漂移判定翻译成 stderr 告警（文案沿用 P2.4 口径）。"""

    pinned = drift["pinned"]
    if drift["drift"] == "unregistered":
        print(
            f"[WARN] {kind.name} {card[kind.id_field]} 的模板 {card['template_id']}@"
            f"{card['template_version']} 已不在注册表中（{drift.get('error')}）；卡里钉住的 "
            f"template_sha256={pinned[:12]}… 无法复核",
            file=sys.stderr,
        )
        return
    print(
        f"[WARN] {kind.name} {card[kind.id_field]} 的模板 {card['template_id']}@"
        f"{card['template_version']} 内容已漂移：卡内 {pinned[:12]}… ≠ 当前 "
        f"{drift['current'][:12]}…（{drift['path']}）；同版本 --force 覆盖会改变新实例语义，"
        "历史实例保持钉住的内容",
        file=sys.stderr,
    )


def show_entity(entity: Any, kind: EntityKind | None = None) -> dict[str, Any]:
    """一张实体卡内容 + 骨架各部分落位（含物理路径与页标题）+ 派生生命周期。"""

    kind_spec = kind or card_mod.kind_spec_for(entity)
    card = card_mod.load_card(entity)

    page_paths: dict[str, str] = {}
    page_titles: dict[str, str] = {}
    model_loaded = False
    if getattr(entity, "project_ref", None) is not None:
        # P7.1 读侧降档：show 是只读查询，跳过逐文件哈希回读（结构错误仍照报）
        model, page_paths = _substrate.load_model(
            entity.project_ref.space_ref, verify_files=False
        )
        page_titles = {page_id: record.title for page_id, record in model.pages.items()}
        model_loaded = True

    parts = []
    for part, descriptor in card["parts"].items():
        page_id = descriptor["page_id"]
        if model_loaded and page_id not in page_titles:
            # P3-4：卡与物理树不一致不中断（show 仍给出卡内容），但必须如实告警
            print(
                f"[WARN] {kind_spec.name} {card[kind_spec.id_field]} 的 part {part!r} 落点缺失："
                f"page {page_id} 不在 Page 树中（卡与物理树不一致）",
                file=sys.stderr,
            )
        parts.append(
            {
                "part": part,
                "page_id": page_id,
                "section": descriptor["section"],
                "page_title": page_titles.get(page_id),
                "path": page_paths.get(page_id),
            }
        )

    drift = template_drift(card, getattr(entity, "project_ref", None))
    if drift:
        _warn_drift(card, kind_spec, drift)

    payload: dict[str, Any] = {
        "kind": kind_spec.name,
        kind_spec.id_field: card[kind_spec.id_field],
        "title": card["title"],
        "template_id": card.get("template_id"),
        "template_version": card.get("template_version"),
        "template_sha256": card.get("template_sha256"),
        "template_drift": drift,
        "lifecycle": lifecycle.derive_entity(entity),
        "component": is_component_card(card),
        "features": list(card.get("features") or []),
        "archive": card["archive"],
        "parts": parts,
        "card": card,
        "file_verify": "skipped",
    }
    if kind_spec.supports_parent:
        payload["parent"] = card["parent"]
        payload["session_ref"] = str(entity.root)
        payload["session_id"] = card["session_id"]
    else:
        payload["entity_ref"] = str(entity.root)
        payload["entity_id"] = card["entity_id"]
        payload["cites"] = card.get("cites") or []
        # 存在性检查（结构已在卡层校验）：缺失目标如实列出，不中断 show
        from . import cites as cites_mod

        issues = cites_mod.check(card, entity.project_ref)
        if issues:
            for issue in issues:
                print(f"[WARN] {kind_spec.name} cites 引用不成立：{issue}", file=sys.stderr)
        payload["cites_issues"] = issues
    return payload


def show_session(entity: Any) -> dict[str, Any]:
    """一张 session 的展示（P2.2 公开面，委托 :func:`show_entity`）。"""

    return show_entity(entity, SESSION)
