"""`sa blob status`：按项目 manifest 统计 blob 的本地可用性（blob-transport B1/B2）。

**复用 wiki 的 integrity 判定**（不在 arca 侧重复实现字节探测），把逐条状态折算成
分发诊断需要的四态：

============ ============================================================
`present`    字节在位且 sha 与 manifest 一致
`not_fetched` 落点是未拉取的 LFS 指针（`git lfs pull` 可恢复，**不是损坏**）
`folded`     字节已折叠（`__files__/folds.json` 的可信 `drop` 锚点）
`missing`    字节缺失或与声明不符（`broken` 也归此态，`reason` 保留原判）
============ ============================================================

`ref != None` 的上游引用（reference-only）不属本地 blob，单列计数、不计入四态。

回执带项目当前的 `blob_transport` 模式（`local` / `lfs-swap` / `lfs-dedup`；未知值
fail-closed）。**模式决定指针语义**（B2 初审 P2-2）：`lfs-*` 模式下指针 = `not_fetched`
（可恢复，退 0）；`local` 模式下出现指针 = `degraded=true`、`state="error"`
（`pointer_in_local_mode`，local 没有 LFS 可拉，退出码 1）。

**只按本项目收敛**（B1 初审 P1）：同 Space 其它项目的坏页/坏 manifest 不得让本项目
报 `state="error"`。

`allow_hardlinks`（B3）：`lfs-dedup` 模式下传 `allow_hardlinks=True`（工作树对象与缓存共享
字节，CoW 克隆或硬链接，均属正常形态）；`local` / `lfs-swap` 保持关闭（`st_nlink>1` 判违约）。
回执带该字段。

- `broken_pages`：本项目页（`page.path` 落在项目前缀下）里 `state="broken"` 的页；
- `errors`：结构错误里**能归属到本项目**的部分（`object_id` 是项目相对路径，或该页
  的路径在本项目下）——二者任一非空即 `degraded=true`、`state="error"`；
- `space_errors`：无法归属到本项目（或任何路径前缀）的 Space 级错误，**只列出**，
  不降级本项目。

退出码由调用方决定：`state=="error"` 或有 `missing` → 1；仅 `not_fetched`
（`lfs-*` 模式下）→ 0（可恢复，但给出提示）。

`state=="missing"`（有缺失且无坏页）是**防御性分支**：目前 wiki integrity 把任何
缺失/不符的对象页判成 `broken`，所以实际缺失会先落 `state=="error"`（`counts.missing`
仍如实计数）；保留该分支是为了不依赖 integrity 的页状态实现细节。
"""

from __future__ import annotations

from typing import Any

from . import blob_transport, refs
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
        mode = blob_transport.read_mode(project)
    except blob_transport.BlobTransportError as exc:
        raise BlobStatusError(str(exc)) from exc

    try:
        result = _substrate.load_space_result(
            project.space_ref,
            deep=deep,
            integrity=True,
            allow_hardlinks=(mode == blob_transport.TRANSPORT_LFS_DEDUP),
        )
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

    errors, space_errors = _split_errors(
        list(result.errors),
        project.project_id,
        dict(result.page_paths or {}),
        _substrate.file_paths_for_model(result.model, dict(result.page_paths or {})),
    )
    if mode not in blob_transport.LFS_MODES and counts["not_fetched"]:
        # local（含记录缺失/不可读）没有 LFS 可拉：落点是指针 = 对象实际拿不到
        degraded = True
        errors.append(
            "pointer_in_local_mode: "
            f"{counts['not_fetched']} 个对象落点是 LFS 指针，但 blob_transport={mode}"
            "（local 没有 LFS 可拉，clone/提交后对象永久缺失；如确需 LFS："
            "`sa blob switch <project> lfs-swap`）"
        )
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
        if mode in blob_transport.LFS_MODES:
            hint = (
                f"检测到 {counts['not_fetched']} 个未拉取的 LFS 指针对象：在工作区执行 "
                "`git lfs pull` 拉取真实字节后重试（这不是损坏，不要删除对象路径）"
            )
        else:
            hint = (
                f"检测到 {counts['not_fetched']} 个 LFS 指针对象，但当前模式是 {mode}："
                "local 没有 LFS 可拉。如确需 LFS 传输，先 "
                "`sa blob switch <project> lfs-swap`，再 `git lfs pull`"
            )
    elif mode == blob_transport.TRANSPORT_LFS_DEDUP and counts["missing"]:
        # 双写风险提示（blob-transport B3）：dedup 下字节缺失/不符 = 缓存或共享 inode
        # 被原位改坏。先强制重拉缓存，再重建字节共享；工具不自动执行。
        hint = (
            f"检测到 {counts['missing']} 个对象字节缺失或与 manifest 不符（lfs-dedup）："
            "可能是 CoW/硬链接共享的缓存被原位改写。先 `git lfs pull --force` 重拉真实字节，"
            "再重跑 `git lfs dedup` 重建字节共享（工具不自动执行）"
        )
    return {
        "schema": SCHEMA,
        "project_id": project.project_id,
        "project_root": str(project.root),
        "mode": mode,
        "allow_hardlinks": mode == blob_transport.TRANSPORT_LFS_DEDUP,
        "state": state,
        "degraded": degraded,
        "errors": errors,
        "space_errors": space_errors,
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


def _split_errors(
    violations: list,
    project_id: str,
    page_paths: dict,
    file_paths: dict | None = None,
) -> tuple[list[str], list[str]]:
    """把结构错误拆成（本项目 / 不可归属），避免别的项目坏页污染本项目诊断。"""

    project_errors, space_errors = _substrate.split_project_errors(
        violations, project_id, page_paths, file_paths
    )
    return (
        [f"{item.code}: {item.message}" for item in project_errors],
        [f"{item.code}: {item.message}" for item in space_errors],
    )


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
        f"== blob status · {report['state']} · {report['project_id']}"
        f"（mode {report.get('mode') or 'local'}） ==",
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
    for error in report.get("space_errors") or []:
        lines.append(f"  · Space 级（未计入本项目）：{error}")
    if report.get("hint"):
        lines.append(f"  WARN {report['hint']}")
    return lines


__all__ = ["SCHEMA", "STATUSES", "BlobStatusError", "inspect_blob_status", "report_lines"]
