"""三类字节中的 cache / temp 落位与过期清理（storage-classes S1+S2）。

落位（页面根，与 `__files__/` 并列）：

- `__cache__/`：业务缓存。**不自动清理**，由每个业务提供自己的 clean。
- `__temp__/`：临时中间物。**按时间过期自动清理**（默认 24h）。

两者都不进 git、不进 manifest、不参与完整性判定；页面扫描把 `__xxx__` 目录
（含 `__files__`/`__cache__`/`__temp__`/`__src__`）当固有结构跳过
（见 `arca_wiki.adapters.filesystem.layout.NON_PAGE_DIR_PREFIX`）。
"""

from __future__ import annotations

import os
import time
from datetime import timedelta
from pathlib import Path

from arca_wiki import fsops
from arca_wiki.adapters.filesystem import layout

CACHE_DIR = layout.CACHE_DIR
TEMP_DIR = layout.TEMP_DIR
DEFAULT_MAX_AGE = timedelta(hours=24)

#: 递归找页面 `__temp__` 时不再下钻的目录（. 开头与 `__xxx__` 都是固有结构）。
_WALK_SKIP = frozenset({".git", ".wiki", ".arca"})


def page_temp_dir(page_root: str | Path) -> Path:
    """某页面根的临时区：`<page>/__temp__`。"""

    return Path(page_root) / TEMP_DIR


def page_cache_dir(page_root: str | Path) -> Path:
    """某页面根的业务缓存区：`<page>/__cache__`。"""

    return Path(page_root) / CACHE_DIR


def project_temp_dir(project_root: str | Path) -> Path:
    """项目根页的临时区：`<project>/__temp__`（项目根即根页）。"""

    return Path(project_root) / TEMP_DIR


def is_cache_or_temp_path(path: str | Path) -> bool:
    """路径任一段是否为 `__cache__` / `__temp__`（大小写不敏感）。"""

    parts = [
        part.casefold()
        for part in str(path).replace("\\", "/").split("/")
        if part
    ]
    return any(part in {CACHE_DIR.casefold(), TEMP_DIR.casefold()} for part in parts)


def _is_reparse(path: str | Path) -> bool:
    """重解析点（junction/symlink）：清理时不进入、不删除。"""

    try:
        return bool(fsops.reparse_tag(str(path)))
    except OSError:
        return True


def _relative(base: Path, path: str | Path) -> str:
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        return Path(path).as_posix()


def _clean_children(
    directory: Path, cutoff: float, base: Path
) -> tuple[list[str], int]:
    """递归删除 `directory` 下 mtime ≤ cutoff 的普通文件/空目录。

    返回 `(相对 base 的删除清单, 删除字节数)`。跳过符号链接/重解析点；
    目录只有在**自身过期且删空后**才 `rmdir`（其 mtime 在删子项前取样）。
    """

    removed: list[str] = []
    total = 0
    try:
        entries = sorted(os.scandir(directory), key=lambda item: item.name)
    except OSError:
        return removed, total
    for entry in entries:
        if entry.is_symlink():
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if entry.is_dir(follow_symlinks=False):
            if _is_reparse(entry.path):
                continue
            child_removed, child_bytes = _clean_children(
                Path(entry.path), cutoff, base
            )
            removed.extend(child_removed)
            total += child_bytes
            try:
                with os.scandir(entry.path) as iterator:
                    empty = next(iterator, None) is None
            except OSError:
                empty = False
            if empty and info.st_mtime <= cutoff:
                try:
                    os.rmdir(entry.path)
                    removed.append(_relative(base, entry.path))
                except OSError:
                    pass
        elif entry.is_file(follow_symlinks=False):
            if info.st_mtime <= cutoff:
                try:
                    os.unlink(entry.path)
                    removed.append(_relative(base, entry.path))
                    total += int(info.st_size)
                except OSError:
                    pass
    return removed, total


def clean_expired_with_stats(
    root: str | Path, older_than: timedelta = DEFAULT_MAX_AGE
) -> tuple[list[str], int]:
    """清理 `root` 下过期项，返回 `(相对 root 的删除清单, 字节数)`。"""

    base = Path(root)
    if not base.is_dir() or base.is_symlink() or _is_reparse(base):
        return [], 0
    cutoff = time.time() - older_than.total_seconds()
    return _clean_children(base, cutoff, base)


def clean_expired(
    root: str | Path, older_than: timedelta = DEFAULT_MAX_AGE
) -> list[str]:
    """清理 `root` 下过期项，返回相对 `root` 的删除清单（只删普通文件/空目录）。"""

    paths, _bytes = clean_expired_with_stats(root, older_than)
    return paths


def iter_temp_dirs(project_root: str | Path):
    """产出项目内所有页面根的 `__temp__` 目录（不进入附属区/控制区）。"""

    root = Path(project_root)
    if not root.is_dir() or root.is_symlink() or _is_reparse(root):
        return
    candidate = root / TEMP_DIR
    if candidate.is_dir() and not candidate.is_symlink() and not _is_reparse(candidate):
        yield candidate
    try:
        entries = sorted(os.scandir(root), key=lambda item: item.name)
    except OSError:
        return
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
            continue
        if entry.name in _WALK_SKIP or entry.name.startswith("."):
            continue
        if entry.name.startswith(layout.NON_PAGE_DIR_PREFIX) and entry.name.endswith(
            layout.NON_PAGE_DIR_SUFFIX
        ):
            continue
        if _is_reparse(entry.path):
            continue
        yield from iter_temp_dirs(Path(entry.path))


def clean_project_temp(
    project_root: str | Path, older_than: timedelta = DEFAULT_MAX_AGE
) -> dict:
    """清理项目根页与项目下各页的 `__temp__`。

    返回 `{removed: [项目相对路径…], bytes: int, errors: [str…]}`；
    单目录失败只记 `errors`，不中断其它目录（机会式调用不阻断主命令）。
    """

    project = Path(project_root)
    cutoff = time.time() - older_than.total_seconds()
    removed: list[str] = []
    total = 0
    errors: list[str] = []
    for temp_root in iter_temp_dirs(project):
        try:
            paths, size = _clean_children(temp_root, cutoff, project)
        except Exception as exc:  # noqa: BLE001 - 机会式清理，失败不阻断
            errors.append(f"{_relative(project, temp_root)}: {exc}")
            continue
        removed.extend(paths)
        total += size
    return {"removed": removed, "bytes": total, "errors": errors}


__all__ = [
    "CACHE_DIR",
    "DEFAULT_MAX_AGE",
    "TEMP_DIR",
    "clean_expired",
    "clean_expired_with_stats",
    "clean_project_temp",
    "is_cache_or_temp_path",
    "iter_temp_dirs",
    "page_cache_dir",
    "page_temp_dir",
    "project_temp_dir",
]
