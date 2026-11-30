"""session 只读查询：`list` / `show`（不写任何东西）。

`list` 沿 P2.1 P3-6 惯例：坏卡在 stderr 告警但**不中断**列表——一个坏卡不该让整个
项目看不见自己的其他 session。
"""

from __future__ import annotations

import sys
from typing import Any

from .. import refs
from ..refs import ProjectRef, SessionRef
from . import _substrate, card as card_mod, lifecycle
from .errors import CardError, SessionError


def _summary(card: dict[str, Any], root: Any) -> dict[str, Any]:
    return {
        "session_id": card["session_id"],
        "title": card["title"],
        "template_id": card["template_id"],
        "template_version": card["template_version"],
        "parent": card["parent"],
        "lifecycle": lifecycle.derive(card),
        "created_at": card["created_at"],
        "session_ref": str(root),
    }


def list_sessions(project: ProjectRef) -> dict[str, Any]:
    """列出项目下全部 session（含直接持有的嵌套子 session；按 session_id 排序）。"""

    if not isinstance(project, ProjectRef):
        raise SessionError(f"project 必须是 ProjectRef：{project!r}")
    rows: list[dict[str, Any]] = []
    for root in refs.iter_session_dirs(project.root):
        try:
            card = refs.read_session_card(root)
            card_mod.validate_card(card)
        except (CardError, refs.RefError) as exc:
            # P3-6：坏卡不静默跳过——如实告警（不中断）
            print(
                f"[WARN] 跳过无法读取的 session 卡：{root / refs.SESSION_CARD_REL}（{exc}）",
                file=sys.stderr,
            )
            continue
        rows.append(_summary(card, root))
    rows.sort(key=lambda row: row["session_id"])
    return {
        "project_id": project.project_id,
        "project_ref": str(project.root),
        "count": len(rows),
        "sessions": rows,
    }


def show_session(session: SessionRef) -> dict[str, Any]:
    """一张 session 的卡内容 + 骨架各部分落位（含物理路径与页标题）+ 派生生命周期。"""

    if not isinstance(session, SessionRef):
        raise SessionError(f"session 必须是 SessionRef：{session!r}")
    card = card_mod.load_card(session)

    page_paths: dict[str, str] = {}
    page_titles: dict[str, str] = {}
    model_loaded = False
    if session.project_ref is not None:
        model, page_paths = _substrate.load_model(session.project_ref.space_ref)
        page_titles = {page_id: record.title for page_id, record in model.pages.items()}
        model_loaded = True

    parts = []
    for part, descriptor in card["parts"].items():
        page_id = descriptor["page_id"]
        if model_loaded and page_id not in page_titles:
            # P3-4：卡与物理树不一致不中断（show 仍给出卡内容），但必须如实告警
            print(
                f"[WARN] session {card['session_id']} 的 part {part!r} 落点缺失："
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

    return {
        "session_ref": str(session.root),
        "session_id": card["session_id"],
        "title": card["title"],
        "template_id": card["template_id"],
        "template_version": card["template_version"],
        "parent": card["parent"],
        "lifecycle": lifecycle.derive(card),
        "archive": card["archive"],
        "parts": parts,
        "card": card,
    }
