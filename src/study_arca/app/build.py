"""`sa app build`：执行 `build.command`，产物落 `__cache__/<app_id>/` 并校验。

执行口径（A3 工单 / 01 §6.1）：

- 仅当契约 `capabilities` 含 `build`（否则 `sa` 在 CLI 层退 2，本模块抛
  :class:`AppBuildError` 兜底）；
- 命令由 :func:`study_arca.app.runner.run_command` 执行（**本包唯一** subprocess
  出口），cwd = `<session>/__src__/<entry.cwd>`，注入同一套 SDK 环境变量；
- 产物声明 `artifacts[].path` **相对** `__cache__/<app_id>/`；构建后逐条校验存在且
  `resolve()` 后仍落在该缓存目录内（拒绝 symlink/junction 逃逸到 session 外）；
- `--clean`：先清**声明的构建产物**、`run.log` 与 `pycache/`，其余一律不动
  （`trust.json` / `runtime.json` / 启动器 / app 自留缓存都保留）；产物路径先做
  **包含性校验**（`resolve()` 必须在缓存内，库层直调传 `..` 也拒绝），路径含重解析点
  同样拒绝（不穿透链接删外部内容）；`resolve()` 后恰为缓存根（如 `dist/..`）整体拒绝，
  绝不清空整个缓存；
- 回执：`{status, app_id, exit_code, duration_ms, cache_dir, artifacts, cleaned, errors}`；
  `status` 为 `ok` / `fail`；失败（命令非零、产物缺失或逃逸）→ 调用方退 1。

`sa` 不自动 commit：本模块只写 `__cache__/<app_id>/`，不碰页正文、卡、manifest。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Any

from . import runner as _runner
from . import runtime as _runtime
from .contract import AppContract

#: `--clean` 额外清掉的派生目录（Python 字节码缓存，落 `SA_APP_CACHE`）
PYCACHE_DIR_NAME = "pycache"


class AppBuildError(RuntimeError):
    """构建前置条件不满足（缺 capability / 缓存落点是重解析点 / 清理失败）。"""


def _guard_cache(cache: Path) -> None:
    """写面守卫：`__cache__` 与 `<app_id>` 不得是重解析点（防写穿到 session 外）。"""

    for candidate in (cache.parent, cache):
        link_like = candidate.exists() or candidate.is_symlink()
        if link_like and _runtime.is_reparse_link(candidate):
            raise AppBuildError(
                f"拒绝在重解析点（symlink/junction）下构建：{candidate}"
            )


def _guard_product_path(cache: Path, target: Path) -> None:
    """产物路径必须落在缓存内，且 `target` 到 `cache` 之间不得有重解析点。

    包含性校验与 `publish` 对源字节同口径（`resolve()` 后 `is_relative_to(cache)`）：
    库层直调传 `../../outside` 也必须拒绝，不能靠契约层的 `..` 校验兜底。
    """

    cache_resolved = cache.resolve()
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError) as exc:
        raise AppBuildError(f"产物路径不可解析：{target}（{exc}）") from exc
    if not resolved.is_relative_to(cache_resolved):
        raise AppBuildError(
            f"产物路径逃出缓存目录：{target}（解析为 {resolved}）"
        )
    current = target
    while True:
        if _runtime.is_reparse_link(current):
            raise AppBuildError(f"构建产物路径含重解析点，拒绝继续：{current}")
        if current == cache or current.parent == current:
            return
        current = current.parent


def _remove_path(target: Path) -> None:
    if _runtime.is_reparse_link(target):
        # 只在 guard 已放行（整条链无重解析点）时才会走到这里；双保险仍只删链接。
        if target.is_dir() and not target.is_symlink():
            os.rmdir(target)
        else:
            target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
    elif target.exists():
        target.unlink()


def clean_cache(contract: AppContract, cache: Path) -> list[str]:
    """清**声明的构建产物**、`run.log` 与 `pycache/`；其余（trust/runtime/启动器/其它）不动。

    返回被删除的相对路径（POSIX，相对缓存根）。产物路径若含重解析点则整体拒绝
    （宁可不清理也不穿透链接删外部内容）；目标 **`resolve()` 后等于缓存根**
    （如 `dist/..`）同样整体拒绝——绝不清空缓存（含 `trust.json`）。
    """

    _guard_cache(cache)
    if not cache.is_dir():
        return []

    targets = [cache / artifact.path for artifact in contract.artifacts]
    run_log = cache / _runtime.RUN_LOG_NAME
    pycache = cache / PYCACHE_DIR_NAME
    targets.extend([run_log, pycache])

    # 缓存根按 **resolve() 后** 比较：`dist/..`、`./.` 之类字符串上不等于 `cache`，
    # 解析后却正是缓存根（P3-1′）；命中即整体拒绝，绝不清空缓存（含 trust.json）。
    cache_resolved = cache.resolve()

    removed: list[str] = []
    for target in targets:
        try:
            resolved_target = target.resolve()
        except (OSError, RuntimeError) as exc:
            raise AppBuildError(f"清理目标不可解析：{target}（{exc}）") from exc
        if resolved_target == cache_resolved:
            raise AppBuildError(
                f"产物路径解析后指向缓存根本身（拒绝清空整个缓存）：{target}"
            )
        # 即使目标此刻不存在，也要检查路径链：父目录是 junction 时清理会写穿/删穿。
        _guard_product_path(cache, target)
        if not (target.exists() or target.is_symlink()):
            continue
        try:
            _remove_path(target)
        except OSError as exc:
            raise AppBuildError(f"清理构建产物失败：{target}（{exc}）") from exc
        removed.append(target.relative_to(cache).as_posix())

    # 产物删空后的父目录（仅限缓存内、且确实为空）一并收掉，让下次构建从干净状态开始。
    for artifact in contract.artifacts:
        parent = (cache / artifact.path).parent
        while True:
            try:
                resolved_parent = parent.resolve()
            except (OSError, RuntimeError):
                break
            if resolved_parent == cache_resolved or not resolved_parent.is_relative_to(
                cache_resolved
            ):
                break
            _guard_product_path(cache, parent)
            try:
                parent.rmdir()  # 非空会抛 OSError：跳过
            except OSError:
                break
            removed.append(resolved_parent.relative_to(cache_resolved).as_posix() + "/")
            parent = parent.parent
    return removed


def _artifact_entry(cache: Path, cache_resolved: Path, relative: str) -> dict[str, Any]:
    """校验一条产物声明，返回 `{path, exists, size, sha256, error}`。"""

    entry: dict[str, Any] = {
        "path": relative,
        "exists": False,
        "size": 0,
        "sha256": None,
        "error": None,
    }
    target = cache / relative
    try:
        resolved = target.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        entry["error"] = f"产物不存在：{relative}（{exc}）"
        return entry
    if not resolved.is_relative_to(cache_resolved):
        entry["error"] = (
            f"产物逃出缓存目录（symlink/junction 逃逸）：{relative} → {resolved}"
        )
        return entry
    if not resolved.is_file():
        entry["error"] = f"产物不是文件：{relative}"
        return entry
    try:
        payload = resolved.read_bytes()
    except OSError as exc:
        entry["error"] = f"产物不可读：{relative}（{exc}）"
        return entry
    entry.update(
        exists=True,
        size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    return entry


def run_build(
    contract: AppContract,
    session: Any,
    *,
    clean: bool = False,
    stdout: Any = None,
    stderr: Any = None,
) -> dict[str, Any]:
    """执行构建并校验产物；返回回执（`status` 为 `ok` / `fail`）。"""

    if not contract.has_build or contract.build is None:
        raise AppBuildError(
            f"{contract.app_id} 未声明 build capability（capabilities 不含 build）"
        )

    cache = _runtime.cache_dir(session, contract.app_id)
    cleaned: list[str] = []
    if clean:
        cleaned = clean_cache(contract, cache)
    # 构建前守一道：产物路径的父链若已是重解析点，命令写进去就穿出缓存了。
    _guard_cache(cache)
    for artifact in contract.artifacts:
        _guard_product_path(cache, cache / artifact.path)

    started = time.perf_counter()
    exit_code: int | None
    error: str | None = None
    try:
        exit_code = _runner.run_command(
            contract,
            session,
            contract.build.command,
            token=_runtime.new_token(),
            stdout=stdout,
            stderr=stderr,
        )
    except _runner.AppRunError as exc:
        exit_code = None
        error = str(exc)
    duration_ms = int(round((time.perf_counter() - started) * 1000))

    cache_resolved = cache.resolve()
    artifacts = [
        _artifact_entry(cache, cache_resolved, artifact.path)
        for artifact in contract.artifacts
    ]
    errors = [item["error"] for item in artifacts if item["error"]]
    if error is not None:
        errors.insert(0, error)
    status = "ok" if exit_code == 0 and not errors else "fail"

    return {
        "status": status,
        "app_id": contract.app_id,
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "cache_dir": str(cache),
        "artifacts": artifacts,
        "cleaned": cleaned,
        "errors": errors,
    }


__all__ = [
    "AppBuildError",
    "PYCACHE_DIR_NAME",
    "clean_cache",
    "run_build",
]
