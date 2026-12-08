"""`sa blob status`：按项目 manifest 统计 blob 的本地可用性（blob-transport B1）。

**复用 wiki 的 integrity 判定**（不在 arca 侧重复实现字节探测），把逐条状态折算成
分发诊断需要的四态：

============ ============================================================
`present`    字节在位且 sha 与 manifest 一致
`not_fetched` 落点是未拉取的 LFS 指针（`git lfs pull` 可恢复，**不是损坏**）
`folded`     字节已折叠（`__files__/folds.json` 的可信 `drop` 锚点）
`missing`    字节缺失或与声明不符（`broken` 也归此态，`reason` 保留原判）
============ ============================================================

`ref != None` 的上游引用（reference-only）不属本地 blob，单列计数、不计入四态。

**坏页 / 结构错误**：`load_space` 的 error 与 integrity 里 `state="broken"` 的页（含
manifest 不可读、entries=0 的页）会让回执 `degraded=true`、`state="error"`、`errors[]`
非空——四态计数可能全是 0，但绝不能因此报 `ok`。

退出码由调用方决定：`state=="error"` 或有 `missing` → 1；仅 `not_fetched` → 0
（可恢复，但给出提示）。
"""

from __future__ import annotations

from typing import Any

from . import refs
from .entity import _substrate

SCHEMA = "sa.blob-status/1"

#: 四态（顺序固定，人读/机读都按此输出）
STATUSES = ("present", "not_fetched", "folded", "missing")


class BlobStatusError(Exception):
    """`sa blob status` 无法判定（项目不可解析 / Space 不可用）。"""


def inspect_blob_status(project_root: str, *, deep: bool = False) -> dict[str, Any]:
    """返回 `sa.blob-status/1` 报告：四态计数 + 非 present 明细。"""

    try:
        project = refs.resolve_project(str(project_root))
    except refs.RefError as exc:
        raise BlobStatusError(f"无法解析项目：{exc}") from exc

    try:
        result = _substrate.load_space_result(project.space_ref, deep=deep, integrity=True)
    except Exception as exc:  # noqa: BLE001 - 诊断命令如实报告不可用
        raise BlobStatusError(f"Space 不可用：{exc}") from exc

    if result.model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in result.errors[:5])
        raise BlobStatusError(f"Space 物理树不可用（{project.space_ref.root}）：{detail}")

    payload = result.integrity or {}
    exact = project.project_id
    prefix = project.project_id + "/"
    pages = [
        page
        for page in payload.get("pages") or []
        if str(page.get("path") or "") == exact
        or str(page.get("path") or "").startswith(prefix)
    ]

    counts = {status: 0 for status in STATUSES}
    reference_only = 0
    entries: list[dict[str, Any]] = []
    broken_pages: list[dict[str, Any]] = []
    for page in pages:
        page_counts = page.get("counts") or {}
        page_id = page.get("page_id")
        if page.get("state") == "broken":
            # 坏页（manifest 不可读 / entries=0 的页也算）：四态计数可能全是 0，
            # 但整体必须降级为 error，不能静默报 ok。
            broken_pages.append(
                {
                    "page_id": page_id,
                    "path": page.get("path"),
                    "reason": page.get("reason") or None,
                }
            )
        counts["present"] += int(page_counts.get("ok") or 0)
        counts["not_fetched"] += int(page_counts.get("not_fetched") or 0)
        counts["folded"] += int(page_counts.get("history-only") or 0)
        # broken（sha 不符）与 missing 都归「本地不可用」，明细里保留原 state/reason
        counts["missing"] += int(page_counts.get("missing") or 0) + int(
            page_counts.get("broken") or 0
        )
        reference_only += int(page_counts.get("reference-only") or 0)
        for item in page.get("not_fetched") or []:
            entries.append(_detail(page_id, "not_fetched", item))
        for item in page.get("history_only") or []:
            entries.append(_detail(page_id, "folded", item))
        for item in page.get("incomplete") or []:
            entries.append(_detail(page_id, "missing", item))

    errors = [f"{item.code}: {item.message}" for item in result.errors]
    degraded = bool(errors or broken_pages)

    if degraded:
        state = "error"
    elif counts["missing"]:
        state = "missing"
    elif counts["not_fetched"]:
        state = "not_fetched"
    else:
        state = "ok"

    hint = ""
    if counts["not_fetched"]:
        hint = (
            f"检测到 {counts['not_fetched']} 个未拉取的 LFS 指针对象：在工作区执行 "
            "`git lfs pull` 拉取真实字节后重试（这不是损坏，不要删除对象路径）"
        )
    return {
        "schema": SCHEMA,
        "project_id": project.project_id,
        "project_root": str(project.root),
        "state": state,
        "degraded": degraded,
        "errors": errors,
        "broken_pages": broken_pages,
        "counts": counts,
        "reference_only": reference_only,
        "entries": sorted(
            entries,
            key=lambda item: (
                item["status"],
                str(item.get("page") or ""),
                str(item.get("path") or ""),
                str(item.get("sha256") or ""),
            ),
        ),
        "hint": hint,
    }


def _detail(page_id: Any, status: str, item: dict[str, Any]) -> dict[str, Any]:
    """把 integrity 的逐条明细折算成 blob 诊断条目（保留原 state/reason）。"""

    return {
        "status": status,
        "page": page_id,
        "file_id": item.get("file_id"),
        "path": item.get("path"),
        "sha256": item.get("sha256"),
        "state": item.get("state"),
        "reason": item.get("reason"),
        "fold_id": item.get("fold_id") or "",
    }


def report_lines(report: dict[str, Any]) -> list[str]:
    """人读摘要：四态计数 + 明细（page/file/sha/reason）。"""

    counts = report["counts"]
    lines = [
        f"== blob status · {report['state']} · {report['project_id']} ==",
        f"  present {counts['present']} / not_fetched {counts['not_fetched']} / "
        f"folded {counts['folded']} / missing {counts['missing']}"
        f"（reference-only {report['reference_only']}）",
    ]
    for item in report["entries"]:
        label = {
            "not_fetched": "~ 未拉取",
            "folded": "· 已折叠",
            "missing": "✗ 缺失",
        }.get(item["status"], item["status"])
        lines.append(
            f"  {label} page={item.get('page')} file={item.get('file_id')} "
            f"sha={str(item.get('sha256') or '')[:12]} reason={item.get('reason')}"
        )
    for page in report.get("broken_pages") or []:
        lines.append(
            f"  ✗ 坏页 page={page.get('page_id')} path={page.get('path')} "
            f"reason={page.get('reason')}"
        )
    for error in report.get("errors") or []:
        lines.append(f"  ✗ {error}")
    if report.get("hint"):
        lines.append(f"  WARN {report['hint']}")
    return lines


__all__ = ["SCHEMA", "STATUSES", "BlobStatusError", "inspect_blob_status", "report_lines"]
