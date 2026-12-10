"""`sa verify` 的版本链侦查（M2-B）：机制之外的独立检查。

四段检查（不替代 hook，而是 hook 之外的兜底）：

1. 已跟踪文件中的 blob（同一 `blob_policy` 分类器）；
2. `__files__/objects/` 是否被 git 跟踪——**LFS 指针允许**（计入 `objects_tracked_pointers`），
   **真实字节被跟踪才 error**（blob-transport B1）；
3. 未注册的超阈值文本（`large_text` 注册表）；
4. 每个 objects 条目的对象是否存在且 sha 匹配——**复用 wiki 的 integrity 结果**，
   不在 arca 侧重复实现判定；未拉取的 LFS 指针（`not_fetched`）单列，不算 error。
   硬链接放行按**页所属项目**判定（与 `_substrate` 同源的 `hardlinks_criterion`）：
   `lfs-dedup` 项目的页允许字节共享（CoW 克隆或硬链接，正常形态），`lfs-swap` / `local`
   仍判 `st_nlink>1` 为 `file_hardlink_target`。混布 Space 里其它项目的违约为进
   `objects.space_errors`，只作诊断、不降级本项目退出码。

退出码：`status == "error"`（任一 error）即非 0。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

from . import blob_policy, large_text, refs, tempdirs
from .blob_transport import (
    LFS_MODES,
    TRANSPORT_LFS_DEDUP,
    BlobTransportError,
    hardlinks_criterion,
    project_allows_hardlinks,
    read_mode,
)
from .entity import _substrate
from .version_control import (
    GITATTRIBUTES_NAME,
    GITATTRIBUTES_RULE,
    is_objects_path,
)

SCHEMA = "sa.version-chain-verify/1"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=False,
    )


def _tracked(root: Path) -> list[str]:
    raw = _git(root, "ls-files", "-z").stdout
    return [os.fsdecode(item) for item in raw.split(b"\0") if item]


def _index_entries(root: Path) -> dict[str, tuple[str, str]]:
    raw = _git(root, "ls-files", "--stage", "-z").stdout
    entries: dict[str, tuple[str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        fields = meta.split(b" ")
        if len(fields) != 3 or fields[2] != b"0":
            continue
        entries[os.fsdecode(path)] = (
            fields[0].decode("ascii", "replace"),
            fields[1].decode("ascii"),
        )
    return entries


def _index_bytes(root: Path, sha: str) -> bytes | None:
    result = _git(root, "cat-file", "blob", sha)
    if result.returncode != 0:
        return None
    return result.stdout


def _inspect_tracked(
    root: Path, registry: dict[str, str], threshold: int
) -> tuple[list[dict], list[str], list[str], list[dict], int]:
    """扫已跟踪路径：blob / objects（真实字节 vs LFS 指针）/ 未注册大文本。

    `objects_tracked`：受跟踪且**内容是真实字节**的对象路径 → error（对象区永不进 git）；
    `objects_tracked_pointers`：受跟踪但内容为 LFS 指针 → 允许（blob-transport 模式下的正常形态）。
    """

    from arca_wiki.adapters.filesystem.objects import is_lfs_pointer

    entries = _index_entries(root)
    tracked_blobs: list[dict] = []
    objects_tracked: list[str] = []
    objects_tracked_pointers: list[str] = []
    unregistered: list[dict] = []
    checked = 0
    for path in _tracked(root):
        if is_objects_path(path):
            mode_sha = entries.get(path)
            data = _index_bytes(root, mode_sha[1]) if mode_sha is not None else None
            if data is not None and is_lfs_pointer(data):
                objects_tracked_pointers.append(path)
            else:
                # gitlink / 取不到内容的也按「受跟踪对象」报错（无法证明是指针）
                objects_tracked.append(path)
            continue
        mode_sha = entries.get(path)
        if mode_sha is None:
            continue
        mode, sha = mode_sha
        if mode == "160000":  # 子模块 gitlink
            continue
        data = _index_bytes(root, sha)
        if data is None:
            continue
        checked += 1
        classification = blob_policy.classify(path, data, threshold_bytes=threshold)
        if classification.kind == blob_policy.KIND_BLOB:
            tracked_blobs.append(
                {
                    "path": path,
                    "reason": classification.reason,
                    "size": classification.size,
                }
            )
        elif classification.kind == blob_policy.KIND_LARGE_TEXT:
            digest = hashlib.sha256(data).hexdigest()
            if registry.get(path) != digest:
                unregistered.append(
                    {
                        "path": path,
                        "size": classification.size,
                        "sha256": digest,
                    }
                )
    return tracked_blobs, objects_tracked, objects_tracked_pointers, unregistered, checked


def _project_prefixes(project_id: str) -> tuple[str, str]:
    return project_id, project_id + "/"


def _inspect_objects(
    project_root: Path,
    *,
    deep: bool,
    allow_hardlinks: bool | Callable[[str], bool] | None = None,
) -> tuple[dict, list[Any], list[Any]]:
    """复用 wiki integrity：按 Page 过滤到本项目，汇总对象缺失/损坏。

    `allow_hardlinks`：**按页判据**（`page_rel -> bool`），语义与
    `blob_transport.page_allows_hardlinks` 完全一致——对每一页读**该页所属项目**的
    `__record__.json` 模式（`page_allows_hardlinks` 内部就是「定位页所属项目根 →
    `project_allows_hardlinks`」）。缺省（`None`）→ 用
    `blob_transport.hardlinks_criterion`（即 `page_allows_hardlinks` 的回调形态）：混布
    Space 里各项目各自判定，本项目的 `lfs-dedup` 不会把**其它 local 项目**的 `st_nlink>1`
    一起放行——它们只进 `space_errors`，不降级本项目退出码。

    `hardlinks_allowed`（**本项目自身**是否放行字节共享）与按页判据每页求值的构件同源，
    都落到 `blob_transport.project_allows_hardlinks`：

    - 显式布尔 = 调用方对**全部页**放行/拒绝，直接沿用（不再看项目记录）；
    - 否则（`None` 或 callable）→ 对本项目根求 `blob_transport.project_allows_hardlinks`
      ——正是 `page_allows_hardlinks` 在定位到页所属项目后用的同一个函数（SF-14：以前这里
      另走 `_mode_is_dedup`，与判据非同一函数；现在两者只差「按页定位项目根」这一步）。
      即：**收到 callable 时按页判定；本项目自身的 `hardlinks_allowed` 始终按项目模式求值**。

    返回 `(objects_section, project_errors, space_errors)`：结构错误按**目标项目**收敛，
    其它项目/不可归属的错误进 `space_errors`，不参与本项目退出码。
    """

    empty = {
        "state": "skipped",
        "reason": "not_v1_project",
        "pages": 0,
        "entries": 0,
        "missing": [],
        "mismatch": [],
        "history_only": [],
        "not_fetched": [],
    }
    if not (project_root / refs.PROJECT_RECORD_NAME).is_file():
        return empty, [], []
    try:
        project = refs.resolve_project(str(project_root))
    except refs.RefError as exc:
        return (
            {**empty, "reason": f"project_unresolved: {exc}"},
            [],
            [f"无法解析项目：{exc}"],
        )
    if allow_hardlinks is None:
        allow_hardlinks = hardlinks_criterion(project.space_ref)
    own_allowed = (
        allow_hardlinks
        if isinstance(allow_hardlinks, bool)
        else project_allows_hardlinks(project_root)
    )
    try:
        result = _substrate.load_space_result(
            project.space_ref,
            deep=deep,
            integrity=True,
            allow_hardlinks=allow_hardlinks,
        )
    except Exception as exc:  # noqa: BLE001 - 体检要如实报告不可用
        return (
            {**empty, "reason": f"space_unavailable: {exc}"},
            [],
            [f"Space 模型不可用：{exc}"],
        )
    page_paths = dict(result.page_paths)
    file_paths = _substrate.file_paths_for_model(result.model, page_paths)
    project_errors, space_errors = _substrate.split_project_errors(
        list(result.errors), project.project_id, page_paths, file_paths
    )
    payload = result.integrity or {}
    exact, prefix = _project_prefixes(project.project_id)
    pages = [
        page
        for page in payload.get("pages") or []
        if str(page.get("path") or "") == exact
        or str(page.get("path") or "").startswith(prefix)
    ]
    entries = sum(int(page.get("counts", {}).get("entries") or 0) for page in pages)
    missing: list[dict] = []
    mismatch: list[dict] = []
    broken_pages: list[str] = []
    history_only: list[dict] = []
    not_fetched: list[dict] = []
    for page in pages:
        if page.get("state") == "broken":
            broken_pages.append(str(page.get("page_id") or page.get("path")))
        for item in page.get("incomplete") or []:
            record = {"page": page.get("page_id"), **item}
            if item.get("state") == "missing":
                missing.append(record)
            else:
                mismatch.append(record)
        for item in page.get("history_only") or []:
            history_only.append({"page": page.get("page_id"), **item})
        for item in page.get("not_fetched") or []:
            not_fetched.append({"page": page.get("page_id"), **item})
    if broken_pages:
        state = "broken"
    elif history_only:
        state = "history-only"
    elif not_fetched:
        state = "not_fetched"
    elif pages:
        state = "complete"
    else:
        state = "skipped"
    section = {
        "state": state,
        "pages": len(pages),
        "entries": entries,
        "broken_pages": broken_pages,
        "missing": missing,
        "mismatch": mismatch,
        "history_only": history_only,
        "not_fetched": not_fetched,
        "reference_only": int(payload.get("reference_only") or 0),
        "hardlinks_allowed": bool(own_allowed),
    }
    if space_errors:
        section["space_errors"] = [
            f"{item.code}: {item.message}" for item in space_errors
        ]
    if not_fetched:
        section["hint"] = (
            f"检测到 {len(not_fetched)} 个未拉取的 LFS 指针对象：在工作区执行 `git lfs pull` "
            "拉取真实字节后重试（这不是损坏）"
        )
    return section, project_errors, space_errors


def _text_normalization(root: Path) -> dict[str, Any]:
    """行尾/编码转换体检（warn 级）：large-text 注册与 hook 都按原始字节校验。"""

    attributes = root / GITATTRIBUTES_NAME
    has_rule = False
    if attributes.is_file():
        try:
            lines = attributes.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        has_rule = any(
            line.strip() == GITATTRIBUTES_RULE and not line.lstrip().startswith("#")
            for line in lines
        )
    config = _git(root, "config", "--get", "core.autocrlf")
    autocrlf = os.fsdecode(config.stdout).strip() if config.returncode == 0 else ""
    warnings: list[str] = []
    if autocrlf.lower() != "false":
        warnings.append(
            "git core.autocrlf 不是 false（当前："
            f"{autocrlf or '未设置'}）：行尾转换可能让 large-text 注册与 hook 判定不一致"
        )
    if not has_rule:
        warnings.append(
            f"{GITATTRIBUTES_NAME} 缺少 `{GITATTRIBUTES_RULE}`：行尾/编码转换可能让 "
            "large-text 注册与 hook 判定不一致"
        )
    return {
        "core_autocrlf": autocrlf or None,
        "gitattributes": str(attributes),
        "has_no_text_rule": has_rule,
        "warnings": warnings,
    }


def inspect_version_chain(
    project_root: str | Path, *, deep: bool = False
) -> dict[str, Any]:
    """返回 `sa.version-chain-verify/1` 侦查报告。`status=error` 即非 0 退出。"""

    root = Path(project_root).resolve()
    errors: list[str] = []
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "project_root": str(root),
        "status": "ok",
        "errors": errors,
        "tracked": {
            "files": 0,
            "blobs": [],
            "objects_tracked": [],
            "objects_tracked_pointers": [],
        },
        "derived": {"tracked": []},
        "blob_transport": None,
        "large_text": {"threshold": blob_policy.DEFAULT_LARGE_TEXT_THRESHOLD, "unregistered": []},
        "objects": {
            "state": "skipped",
            "pages": 0,
            "entries": 0,
            "missing": [],
            "mismatch": [],
            "history_only": [],
            "not_fetched": [],
        },
    }
    if not (root / ".git").exists():
        errors.append(f"不是 git 仓库（缺 .git）：{root}")
        payload["status"] = "error"
        return payload

    payload["text_normalization"] = _text_normalization(root)
    if (root / refs.PROJECT_RECORD_NAME).is_file():
        try:
            payload["blob_transport"] = read_mode(root)
        except BlobTransportError as exc:
            errors.append(str(exc))
    threshold = blob_policy.large_text_threshold(root)
    payload["large_text"]["threshold"] = threshold
    try:
        registry = {entry.path: entry.sha256 for entry in large_text.read_registry(root)}
    except large_text.LargeTextError as exc:
        errors.append(f"large-text 注册表不可读：{exc}")
        registry = {}
    (
        tracked_blobs,
        objects_tracked,
        objects_tracked_pointers,
        unregistered,
        checked,
    ) = _inspect_tracked(root, registry, threshold)
    payload["tracked"] = {
        "files": checked,
        "blobs": tracked_blobs,
        "objects_tracked": objects_tracked,
        "objects_tracked_pointers": objects_tracked_pointers,
    }
    payload["large_text"]["unregistered"] = unregistered
    derived_tracked = [
        path for path in _tracked(root) if tempdirs.is_cache_or_temp_path(path)
    ]
    payload["derived"] = {"tracked": derived_tracked}

    for item in tracked_blobs:
        errors.append(
            f"已跟踪 blob：{item['path']}（{item['reason']}，{item['size']} bytes）"
        )
    for path in objects_tracked:
        errors.append(f"__files__/objects/ 被 git 跟踪（真实字节）：{path}")
    if objects_tracked_pointers and payload["blob_transport"] not in LFS_MODES:
        # local（含记录缺失/不可读）没有 LFS 可拉：受跟踪指针 = 提交后对象永久缺失
        for path in objects_tracked_pointers:
            errors.append(
                "对象路径以 LFS 指针被 git 跟踪，但 blob_transport="
                f"{payload['blob_transport'] or 'local'}：local 没有 LFS 可拉，"
                "提交后对象永久缺失；如确需 LFS 先 `sa blob switch <project> lfs-swap`："
                f"{path}"
            )
    for path in derived_tracked:
        errors.append(f"__cache__/__temp__ 被 git 跟踪：{path}")
    for item in unregistered:
        errors.append(
            f"未注册超阈值文本：{item['path']}（{item['size']} bytes > 阈值 {threshold}）"
        )

    objects, project_object_errors, _space_object_errors = _inspect_objects(
        root,
        deep=deep,
    )
    payload["objects"] = objects
    errors.extend(
        f"{item.code}: {item.message}" for item in project_object_errors
    )
    for item in objects.get("missing") or []:
        errors.append(
            f"对象缺失：{item.get('path')}（page {item.get('page')}, file {item.get('file_id')}）"
        )
    for item in objects.get("mismatch") or []:
        if item.get("reason") == "hardlink_target":
            errors.append(
                f"对象与其它文件共享字节（nlink>1），当前模式要求每页一份独立字节：{item.get('path')}"
            )
        else:
            errors.append(
                f"对象字节与 manifest 不符：{item.get('path')}（{item.get('reason')}）"
            )
    if payload.get("blob_transport") == TRANSPORT_LFS_DEDUP and (
        objects.get("missing") or objects.get("mismatch")
    ):
        # 双写风险提示（blob-transport B3）：dedup 下字节与 sha 不符 = 缓存或共享 inode
        # 被原位改坏。先强制重拉缓存，再重建字节共享；工具不自动执行。
        objects["hint"] = (
            f"检测到 {len(objects.get('missing') or [])} 个缺失 / "
            f"{len(objects.get('mismatch') or [])} 个字节不符（lfs-dedup）：可能是 CoW/硬链接"
            "共享的缓存被原位改写。先 `git lfs pull --force` 重拉真实字节，再重跑 "
            "`git lfs dedup` 重建字节共享（工具不自动执行）"
        )

    payload["status"] = "error" if errors else "ok"
    return payload


def report_lines(payload: dict[str, Any]) -> list[str]:
    """人读摘要。"""

    tracked = payload["tracked"]
    large = payload["large_text"]
    objects = payload["objects"]
    derived = payload.get("derived") or {"tracked": []}
    lines = [
        f"== 版本链验证 · {payload['status']} ==",
        f"  已跟踪文件 {tracked['files']}；tracked blobs {len(tracked['blobs'])}；"
        f"objects 被跟踪 {len(tracked['objects_tracked'])}"
        f"（LFS 指针 {len(tracked.get('objects_tracked_pointers') or [])}）；"
        f"cache/temp 被跟踪 {len(derived['tracked'])}；"
        f"未注册 large-text {len(large['unregistered'])}",
        f"  blob_transport {payload.get('blob_transport') or '—'}"
        f"{'（字节共享放行）' if objects.get('hardlinks_allowed') else ''}；"
        f"对象完整性 {objects.get('state')}（pages {objects.get('pages')} / "
        f"entries {objects.get('entries')}）",
    ]
    for item in tracked["blobs"]:
        lines.append(f"  ✗ blob {item['path']} [{item['reason']}] {item['size']}B")
    for path in tracked["objects_tracked"]:
        lines.append(f"  ✗ objects 被 git 跟踪（真实字节）：{path}")
    local_pointers = [
        path
        for path in tracked.get("objects_tracked_pointers") or []
        if payload.get("blob_transport") not in LFS_MODES
    ]
    for path in tracked.get("objects_tracked_pointers") or []:
        if path in local_pointers:
            lines.append(f"  ✗ objects 受跟踪 LFS 指针（local 模式拒绝）：{path}")
        else:
            lines.append(f"  · objects 受跟踪 LFS 指针（允许）：{path}")
    for path in derived["tracked"]:
        lines.append(f"  ✗ __cache__/__temp__ 被 git 跟踪：{path}")
    for item in large["unregistered"]:
        lines.append(
            f"  ✗ 未注册 large-text {item['path']} {item['size']}B "
            f"（sa project large-text {item['path']} --reason \"…\" "
            f"--sha256 {item['sha256']} --size {item['size']}）"
        )
    for item in objects.get("missing") or []:
        lines.append(f"  ✗ 对象缺失 {item.get('path')}")
    for item in objects.get("mismatch") or []:
        if item.get("reason") == "hardlink_target":
            lines.append(
                f"  ✗ 对象与其它文件共享字节（当前模式要求唯一份）{item.get('path')}"
            )
        else:
            lines.append(f"  ✗ 对象不符 {item.get('path')} [{item.get('reason')}]")
    for item in objects.get("not_fetched") or []:
        lines.append(
            f"  ~ 对象未拉取（LFS 指针）{item.get('path')} "
            f"（page {item.get('page')}, file {item.get('file_id')}）"
        )
    if objects.get("hint"):
        lines.append(f"  WARN {objects['hint']}")
    for error in objects.get("space_errors") or []:
        lines.append(f"  · Space 级（未计入本项目）：{error}")
    normalization = payload.get("text_normalization") or {}
    for warning in normalization.get("warnings") or []:
        lines.append(f"  WARN {warning}")
    if payload["status"] == "ok":
        lines.append("  ✓ 文本/blob 分离成立")
    return lines


__all__ = ["SCHEMA", "inspect_version_chain", "report_lines"]
