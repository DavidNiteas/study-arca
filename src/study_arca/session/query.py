"""session 只读查询：`list` / `show`（不写任何东西）。

`list` 沿 P2.1 P3-6 惯例：坏卡在 stderr 告警但**不中断**列表——一个坏卡不该让整个
项目看不见自己的其他 session。

`show` 额外做**模板漂移检测**（P2.4 承接 P2.2 初审 P3-1）：卡里 `template_sha256` 与
当前注册表里同 id 同版本文件的 sha256 不一致 → stderr `[WARN]`。同版本 `--force` 覆盖
会改变后续新实例的语义，既有实例必须能看见自己「钉住的模板已经不是当初那份」。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

from .. import refs
from ..refs import ProjectRef, SessionRef
from . import _substrate, card as card_mod, lifecycle
from .errors import CardError, SessionError, TemplateError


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


def _template_drift(
    card: dict[str, Any], project: ProjectRef | None
) -> dict[str, Any] | None:
    """卡钉住的模板摘要 vs 当前注册表文件摘要（不一致/已不在注册表 → 返回漂移说明）。

    只读；`None` = 不漂移（或无法判定：老卡没有 `template_sha256`，或 session 无项目）。
    """

    pinned = card.get("template_sha256")
    if not pinned or project is None:
        return None
    from .registry import TemplateRegistry

    try:
        registered = TemplateRegistry(project=project).load(
            card["template_id"], card["template_version"]
        )
    except TemplateError as exc:
        print(
            f"[WARN] session {card['session_id']} 的模板 {card['template_id']}@"
            f"{card['template_version']} 已不在注册表中（{exc}）；卡里钉住的 "
            f"template_sha256={pinned[:12]}… 无法复核",
            file=sys.stderr,
        )
        return {"drift": "unregistered", "pinned": pinned, "current": None}
    current = hashlib.sha256(Path(registered.path).read_bytes()).hexdigest()
    if current == pinned:
        return None
    print(
        f"[WARN] session {card['session_id']} 的模板 {card['template_id']}@"
        f"{card['template_version']} 内容已漂移：卡内 {pinned[:12]}… ≠ 当前 "
        f"{current[:12]}…（{registered.path}）；同版本 --force 覆盖会改变新实例语义，"
        "历史实例保持钉住的内容",
        file=sys.stderr,
    )
    return {
        "drift": "content_drift",
        "pinned": pinned,
        "current": current,
        "path": str(registered.path),
        "source": registered.level,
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
        "template_sha256": card.get("template_sha256"),
        "template_drift": _template_drift(card, session.project_ref),
        "parent": card["parent"],
        "lifecycle": lifecycle.derive(card),
        "archive": card["archive"],
        "parts": parts,
        "card": card,
    }
