"""页面正文确认（1.0.2）：给「纯手改」一条显式入基线的通道。

语义
----

1.0.1 的 `.wiki/page-baseline.json` 是**受管写背书**的期望声明：手改正文 → `check` 报
``page_body_drift``（WARN，不判死），下一次受管写按当前态重新背书。这条链路里，
「不想跑一次受管写、但确认手改内容」的用户没有出口——手改只能永远停在 WARN。

``reconcile`` 补上这个出口，语义对齐 git 的 staged：

- **手改** = 工作区修改（check 可见 WARN）；
- **确认** = 把当前正文摘要写进基线（``endorsed_at`` 更新），此后 check 回 ``ok``；
- 它**不写正文**、不触发受管写，只更新期望声明；与「受管写自动背书」并存：
  受管写仍按当前态重新背书（``drifted_before`` 计数），reconcile 是纯手改流的通道。

安全
----

- 默认 **dry-run**：只列清单，不写基线；
- ``apply=True`` 才写；给 ``page_ids`` 时只确认这些页，否则确认范围内全部 drifted /
  unendorsed 页；
- 范围可以是一个项目（页面路径以 ``project_id`` 开头）或整个 Space；项目级确认只改
  本项目页面的基线条目，不吞并其他项目的漂移；
- 应用「全部」时顺带清理范围内已不在树中的陈旧基线条目（否则 check 永远留 stale WARN）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from arca_wiki.adapters.filesystem import page_baseline as page_baseline_mod

from .. import refs
from . import _substrate
from .errors import SessionError

RECONCILE_STATUS_DRYRUN = "dry-run"
RECONCILE_STATUS_CONFIRMED = "confirmed"
RECONCILE_STATUS_NOOP = "noop"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _in_scope(path: str, project_id: str | None) -> bool:
    if project_id is None:
        return True
    return path == project_id or path.startswith(f"{project_id}/")


def _resolve_scope(target: Any) -> tuple[str, Any]:
    """返回 ``("project", ProjectRef)`` 或 ``("space", SpaceRef)``。"""

    if isinstance(target, refs.ProjectRef):
        return "project", target
    if isinstance(target, refs.SpaceRef):
        return "space", target
    if target is not None:
        path = Path(str(target))
        if path.is_dir():
            if (path / "record.json").is_file():
                return "project", refs.resolve_project(str(path))
            return "space", refs.resolve_space(str(path))
        try:
            return "project", refs.resolve_project(target)
        except refs.RefError:
            return "space", refs.resolve_space(target)
    try:
        return "project", refs.resolve_project(None)
    except refs.RefError:
        return "space", refs.resolve_space(None)


def _scan(
    model: Any,
    page_paths: dict[str, str],
    baseline: Any,
    project_id: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 ``(drifted, stale)``：范围内正文漂移/未登记页 + 范围内陈旧基线条目。"""

    drifted: list[dict[str, Any]] = []
    for page_id in sorted(model.pages):
        path = page_paths.get(page_id, "")
        if not _in_scope(path, project_id):
            continue
        record = model.pages[page_id]
        digest = page_baseline_mod.body_digest(record.content)
        entry = baseline.entries.get(page_id)
        if entry is None:
            drifted.append(
                {"page_id": page_id, "path": path or page_id, "reason": "unendorsed"}
            )
        elif entry.body_sha256 != digest:
            drifted.append(
                {"page_id": page_id, "path": path or page_id, "reason": "drifted"}
            )

    stale: list[dict[str, Any]] = []
    for page_id, entry in baseline.entries.items():
        if page_id in model.pages:
            continue
        if not _in_scope(entry.path, project_id):
            continue
        stale.append(
            {"page_id": page_id, "path": entry.path or page_id, "reason": "stale"}
        )
    stale.sort(key=lambda item: item["page_id"])
    return drifted, stale


def reconcile(
    target: Any = None,
    *,
    apply: bool = False,
    page_ids: Iterable[str] | None = None,
    all_pages: bool = False,
) -> dict[str, Any]:
    """列出/确认页面正文漂移（dry-run 默认；``apply=True`` 才写基线）。

    ``target``：项目目录/ID 或 Space 目录/短名；``None`` 按祖先发现。
    ``page_ids``：只确认指定页（必须属于当前范围）；``all_pages`` 是显式别名，
    与省略 ``page_ids`` 等效（确认范围内全部 drifted/unendorsed）。
    """

    if page_ids is not None and all_pages:
        raise SessionError("reconcile 的 --page 与 --all 只能二选一")
    scope_kind, scope_ref = _resolve_scope(target)
    space = scope_ref.space_ref if scope_kind == "project" else scope_ref
    project_id = scope_ref.project_id if scope_kind == "project" else None

    try:
        model, page_paths = _substrate.load_model(space, verify_files=False)
    except SessionError:
        raise

    baseline = page_baseline_mod.load_baseline(str(space.root))
    drifted, stale = _scan(model, page_paths, baseline, project_id)
    drift_ids = {item["page_id"] for item in drifted}
    stale_ids = {item["page_id"] for item in stale}

    selected: list[str] = []
    if page_ids is not None:
        requested = [str(item) for item in page_ids]
        unknown = [
            item
            for item in requested
            if item not in model.pages or not _in_scope(page_paths.get(item, ""), project_id)
        ]
        if unknown:
            raise SessionError(
                "reconcile 的 --page 不在当前范围/不在树中：" + "、".join(unknown[:5])
            )
        selected = sorted(set(requested))
    elif apply or all_pages:
        selected = sorted(drift_ids)

    written = "skipped"
    applied: list[str] = []
    pruned: list[str] = []
    if apply:
        selected_set = set(selected)
        # 只有「确认范围内全部」才顺带清理该范围的陈旧条；逐页确认不动 stale。
        prune_scope = page_ids is None
        now = _now()
        entries: list[Any] = []
        for page_id in sorted(model.pages):
            path = page_paths.get(page_id, "")
            old = baseline.entries.get(page_id)
            if page_id in selected_set:
                record = model.pages[page_id]
                entries.append(
                    page_baseline_mod.BaselineEntry(
                        page_id=page_id,
                        path=path,
                        body_sha256=page_baseline_mod.body_digest(record.content),
                        endorsed_at=now,
                    )
                )
                applied.append(page_id)
            elif old is not None:
                if prune_scope and page_id in stale_ids:
                    continue
                entries.append(old)
        for page_id, entry in baseline.entries.items():
            if page_id in model.pages:
                continue
            if prune_scope and page_id in stale_ids:
                continue
            entries.append(entry)
        pruned = sorted(stale_ids) if prune_scope else []
        written = page_baseline_mod.write_entries(
            str(space.root), space_id=str(getattr(model, "space_id", "")), entries=entries
        )
        if written == "failed":
            raise SessionError(
                f"页面正文基线写入失败（{page_baseline_mod.BASELINE_REL}）；未确认任何页面"
            )

    after = page_baseline_mod.load_baseline(str(space.root))
    remaining_drift, remaining_stale = _scan(model, page_paths, after, project_id)
    remaining = remaining_drift + remaining_stale

    if not apply:
        status = RECONCILE_STATUS_DRYRUN
    elif applied or pruned:
        status = RECONCILE_STATUS_CONFIRMED
    else:
        status = RECONCILE_STATUS_NOOP

    scope_payload: dict[str, Any] = {
        "kind": scope_kind,
        "ref": str(scope_ref.root),
        "space_ref": str(space.root),
    }
    if project_id is not None:
        scope_payload["project_id"] = project_id

    return {
        "status": status,
        "command": "project reconcile",
        "dry_run": not apply,
        "scope": scope_payload,
        "baseline": {
            "path": page_baseline_mod.BASELINE_REL,
            "status_before": baseline.status,
            "status_after": after.status,
            "write": written,
        },
        "drifted": drifted,
        "stale": stale,
        "selected": selected,
        "applied": applied,
        "pruned_stale": pruned,
        "remaining": remaining,
        "counts": {
            "drifted": len(drifted),
            "stale": len(stale),
            "selected": len(selected),
            "applied": len(applied),
            "pruned_stale": len(pruned),
            "remaining": len(remaining),
        },
    }


def report_lines(payload: dict[str, Any]) -> list[str]:
    """人读摘要（CLI 打印用）。"""

    scope = payload.get("scope") or {}
    label = scope.get("project_id") or scope.get("kind") or "?"
    mode = "dry-run" if payload.get("dry_run") else "apply"
    lines = [
        f"页面正文确认（{mode}）· 范围 {label} · {payload['status']}",
    ]
    drifted = payload.get("drifted") or []
    if drifted:
        lines.append(f"  待确认 {len(drifted)} 页：")
        for item in drifted:
            lines.append(f"    [{item['reason']}] {item['path']}")
    else:
        lines.append("  没有正文漂移/未登记页。")
    stale = payload.get("stale") or []
    if stale:
        lines.append(f"  陈旧基线条目 {len(stale)} 条（确认全部时清理）：")
        for item in stale:
            lines.append(f"    [stale] {item['path']}")
    if payload.get("dry_run") and drifted:
        lines.append("  确认命令：加 --apply（逐页用 --page <page-id>，全部用 --all/省略）")
    applied = payload.get("applied") or []
    if applied:
        lines.append(f"  已确认入基线 {len(applied)} 页。")
    pruned = payload.get("pruned_stale") or []
    if pruned:
        lines.append(f"  已清理陈旧基线条目 {len(pruned)} 条。")
    remaining = payload.get("remaining") or []
    if remaining:
        lines.append(f"  范围内仍有 {len(remaining)} 项偏离（未确认）。")
    return lines


__all__ = [
    "RECONCILE_STATUS_CONFIRMED",
    "RECONCILE_STATUS_DRYRUN",
    "RECONCILE_STATUS_NOOP",
    "reconcile",
    "report_lines",
]
