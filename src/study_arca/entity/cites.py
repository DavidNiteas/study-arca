"""跨级引用（`cites[]`）的存在性检查与构造辅助（P2.5 任务③）。

设计权威：01 §2.9.3 四级同构 + 02 P2.5 ③（book→chapter→section→session **单向**）。

**单向性是 schema 级事实**：引用只写在本级卡上（叙事级卡的 `cites[]`），下级卡的白名单
里根本没有反向字段（写 `cited_by` 之类会被卡校验拒绝），不需要下级配合，也不存在
「反向引用」这种状态。本模块只负责**存在性**（结构合法性在
:func:`study_arca.entity.card.validate_cites`）——卡校验是纯函数，不能读文件系统。

跨项目引用：条目可带 `project_id`（A18 允许叙事实体引用跨项目 session）。缺省 = 本项目；
带别的 `project_id` 时在**同一 Space** 下按 `project_id/entity_id` 定位。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import refs
from ..refs import ProjectRef
from .card import validate_cites
from .errors import NarrativeError
from .kinds import CITE_TARGET_KINDS


def _exists(
    kind: str, entity_id: str, project_ref: ProjectRef | None, project_id: str | None
) -> bool:
    if project_ref is None:
        return False
    if project_id is None or project_id == project_ref.project_id:
        root = project_ref.root
        if not root.is_dir():
            return False
        if any(path.name == entity_id for path in refs.iter_entity_dirs(root, kind)):
            return True
        return (root / entity_id / "files" / refs.ENTITY_CARD_FILES[kind]).is_file()
    other = project_ref.space_ref.root / project_id
    return (other / entity_id / "files" / refs.ENTITY_CARD_FILES[kind]).is_file()


def check(card: Mapping[str, Any], project_ref: ProjectRef | None) -> list[str]:
    """返回 `cites` 的存在性问题清单（空 = 全部可解析）。只诊断，不抛异常。"""

    entries = card.get("cites")
    if not entries:
        return []
    if project_ref is None:
        return ["[refs_unchecked] 实体无所属项目，跳过 cites 存在性检查（无法定位 Space/项目）"]
    issues: list[str] = []
    for index, entry in enumerate(entries):
        kind = entry.get("kind")
        entity_id = entry.get("id")
        project_id = entry.get("project_id")
        if kind not in CITE_TARGET_KINDS:
            issues.append(f"cites[{index}] 种类非法：{kind!r}")
            continue
        if not _exists(kind, entity_id, project_ref, project_id):
            where = project_id or project_ref.project_id
            issues.append(
                f"cites[{index}] 指向的 {kind} 不存在：{entity_id}（项目 {where}）"
                "——跨级引用只能指向真实存在的下级实体，且不持有反向引用"
            )
    return issues


def normalize(
    project: ProjectRef, cites: Sequence[Mapping[str, Any]] | None
) -> list[dict[str, Any]]:
    """校验并归一 `--cite` 条目（结构 + 存在性；指向不存在实体即拒）。"""

    if not cites:
        return []
    entries = [dict(entry) for entry in cites]
    validate_cites(entries)
    issues = check({"cites": entries}, project)
    blocking = [item for item in issues if not item.startswith("[refs_unchecked]")]
    if blocking:
        raise NarrativeError(
            "跨级引用不成立（cites 指向的下级实体必须存在）：\n- " + "\n- ".join(blocking)
        )
    return entries


def parse_specs(specs: Sequence[str] | None) -> list[dict[str, Any]]:
    """把 CLI 的 `kind:id[:project_id]` 文本解析成 cites 条目（未做存在性检查）。"""

    entries: list[dict[str, Any]] = []
    for raw in specs or ():
        if not isinstance(raw, str) or ":" not in raw:
            raise NarrativeError(
                f"--cite 写法应为 <kind>:<id>[:<project_id>]：{raw!r}"
                "（kind ∈ session/section/chapter）"
            )
        pieces = raw.split(":")
        if len(pieces) not in (2, 3):
            raise NarrativeError(
                f"--cite 写法应为 <kind>:<id>[:<project_id>]：{raw!r}"
            )
        kind, entity_id = pieces[0].strip(), pieces[1].strip()
        project_id = pieces[2].strip() if len(pieces) == 3 else None
        entry = {"kind": kind, "id": entity_id, "note": None}
        if project_id:
            entry["project_id"] = project_id
        entries.append(entry)
    return entries
