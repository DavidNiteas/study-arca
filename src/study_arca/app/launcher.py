"""启动器脚本：`launch.cmd` / `launch.sh`（派生，落 `__cache__/<app_id>/`）。

语义只在 `app.json` 里，启动器只是壳：正文只有一行
`sa app run <session_id> --force`，CWD/命令/token 全部由 `sa` 在运行时解析
（蓝图 §3.2）。

`--force` 只接管**死 pid** 留下的陈旧 `runtime.json`（崩溃自愈）；活实例仍被单实例门
拒绝——所以双击两次不会起两份。

- `launch.cmd`：一行（Windows 批处理不依赖扩展名/编码，纯 ASCII 正文）；
- `launch.sh`：`#!/bin/sh` + 同一行（POSIX 下置可执行位）。

安全守卫（复用 portal 的范式）：落点目录链与两个文件叶子都拒绝**重解析点**
（symlink / junction），文件叶子另拒**硬链接**——避免把脚本写到 `__cache__` 之外。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

from . import runtime
from .contract import AppContract

LAUNCH_CMD_NAME = "launch.cmd"
LAUNCH_SH_NAME = "launch.sh"

_CMD_BODY = "sa app run {session_id} --force"
_SH_SHEBANG = "#!/bin/sh"


class AppLauncherError(RuntimeError):
    """启动器落点不安全（重解析点 / 硬链接）或写入失败。"""


def launcher_body(session_id: str) -> str:
    """启动器正文（不含 shebang、不含行尾换行）。"""

    return _CMD_BODY.format(session_id=session_id)


def launcher_paths(session: Any, app_id: str) -> dict[str, Path]:
    cache = runtime.cache_dir(session, app_id)
    return {"cmd": cache / LAUNCH_CMD_NAME, "sh": cache / LAUNCH_SH_NAME}


def _is_reparse_link(path: Path) -> bool:
    """symlink / junction / 其它 reparse 点（`runtime.is_reparse_link` 同口径）。"""

    return runtime.is_reparse_link(path)


def _is_hardlink(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and getattr(info, "st_nlink", 1) > 1


def is_reparse_link(path: Path) -> bool:
    """公开口径：路径是否是重解析点（供 CLI 的 `clean-cache` 守卫复用）。"""

    return _is_reparse_link(path)


def _guard_dir(path: Path) -> None:
    if path.exists() and _is_reparse_link(path):
        raise AppLauncherError(f"拒绝在重解析点（symlink/junction）下写启动器：{path}")


def _guard_leaf(path: Path) -> None:
    if not path.exists():
        if path.is_symlink():  # 悬空链接
            raise AppLauncherError(f"拒绝覆盖重解析点：{path}")
        return
    if _is_reparse_link(path) or _is_hardlink(path):
        raise AppLauncherError(f"拒绝覆盖重解析点/硬链接：{path}")


def write_launcher(contract: AppContract, session: Any) -> dict[str, Any]:
    """写两个启动器脚本，返回回执 payload（写面仅 `__cache__/<app_id>/`）。"""

    session_id = contract.app_id
    cache = runtime.cache_dir(session, session_id)
    _guard_dir(cache.parent)  # <session>/__cache__ 本身不得是重解析点
    _guard_dir(cache)
    paths = launcher_paths(session, session_id)
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AppLauncherError(f"无法创建启动器目录：{cache}（{exc}）") from exc
    if _is_reparse_link(cache):
        raise AppLauncherError(f"拒绝在重解析点下写启动器：{cache}")

    body = launcher_body(session_id)
    payloads = {
        paths["cmd"]: f"{body}\n",
        paths["sh"]: f"{_SH_SHEBANG}\n{body}\n",
    }
    for path, text in payloads.items():
        _guard_leaf(path)
        try:
            path.write_bytes(text.encode("utf-8"))
        except OSError as exc:
            raise AppLauncherError(f"启动器写入失败：{path}（{exc}）") from exc
    try:
        mode = paths["sh"].stat().st_mode
        os.chmod(paths["sh"], mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:  # pragma: no cover - Windows 上 chmod 语义有限，不影响正文
        pass

    return {
        "status": "ok",
        "command": "app launcher",
        "session_id": session_id,
        "app_id": session_id,
        "script": body,
        "cmd": str(paths["cmd"]),
        "sh": str(paths["sh"]),
        "files": [str(paths["cmd"]), str(paths["sh"])],
    }


__all__ = [
    "AppLauncherError",
    "LAUNCH_CMD_NAME",
    "LAUNCH_SH_NAME",
    "is_reparse_link",
    "launcher_body",
    "launcher_paths",
    "write_launcher",
]
