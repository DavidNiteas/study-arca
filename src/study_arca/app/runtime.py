"""app 运行态：`runtime.json`（`sa.app-runtime/1`）与 pid 存活探测。

落点：`<session>/__cache__/<app_id>/runtime.json`（派生文件，可重建、不进 git）：

```json
{"schema": "sa.app-runtime/1", "app_id": "app-20261208-demo", "pid": 1234,
 "port": 49213, "token": "…", "started_at": "<UTC ISO8601>", "host": "127.0.0.1"}
```

`host` 固定 `127.0.0.1`（经理裁定：本地 HTTP 只绑回环）；`token` 强制用于任何写入口。

pid 存活判定（蓝图 R3，**不引 psutil**）：

- Windows：`ctypes` `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` +
  `GetExitCodeProcess == STILL_ACTIVE`；
- POSIX：`os.kill(pid, 0)`；
- 身份无法复核（权限不足 / OS 调用失败）→ 按**存活**保守处理：宁可拒绝 `start`，
  也不误接管一个可能正在运行的实例。PID 复用无法从 pid 单独证伪，故 `runtime.json`
  同时记 `started_at` 供人读核对。

本模块只做记录与探测，**不执行进程**（spawn / 终止在 :mod:`study_arca.app.runner`）。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import secrets
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RUNTIME_SCHEMA = "sa.app-runtime/1"
RUNTIME_NAME = "runtime.json"
CACHE_DIR = "__cache__"
DEFAULT_HOST = "127.0.0.1"

#: 后台实例日志（`spawn_background` 的 stdout/stderr 落点，同目录，派生）
RUN_LOG_NAME = "run.log"

#: token 字节数（`secrets.token_urlsafe` 入参）；24 字节 → 32 字符
TOKEN_BYTES = 24

_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_ACCESS_DENIED = 5
_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def is_reparse_link(path: Any) -> bool:
    """路径是否是重解析点（symlink / junction / 其它 reparse）。

    与 `trust` 的跳过口径同法：`os.lstat` 的 `st_file_attributes` 覆盖 Windows
    junction（`is_symlink()` 对 junction 为 `False`），`S_ISLNK` 覆盖 POSIX symlink。
    路径不存在 → `False`；探测失败（权限/竞态等非「不存在」错误）→ `True`：
    写类操作宁可拒绝。
    """

    try:
        info = os.lstat(Path(path))
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_ATTR)


def session_root(session: Any) -> Path:
    """把 `SessionRef` / 路径统一成 session 根目录。"""

    from ..refs import is_entity_ref

    if is_entity_ref(session):
        return Path(session.root)
    return Path(session)


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def new_token() -> str:
    """运行 token：`secrets.token_urlsafe(24)`。"""

    return secrets.token_urlsafe(TOKEN_BYTES)


def cache_dir(session: Any, app_id: str) -> Path:
    """`<session>/__cache__/<app_id>/`（app 唯一可写区）。"""

    return session_root(session) / CACHE_DIR / app_id


@dataclass(frozen=True)
class RuntimeRecord:
    """一份 `runtime.json` 的只读视图。"""

    app_id: str
    pid: int
    token: str
    started_at: str
    port: int | None = None
    host: str = DEFAULT_HOST

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": RUNTIME_SCHEMA,
            "app_id": self.app_id,
            "pid": self.pid,
            "port": self.port,
            "token": self.token,
            "started_at": self.started_at,
            "host": self.host,
        }


def runtime_path(session: Any, app_id: str) -> Path:
    return cache_dir(session, app_id) / RUNTIME_NAME


def read_runtime(session: Any, app_id: str) -> RuntimeRecord | None:
    """读运行态；缺失 / 损坏 / schema 不符 / app_id 不符都返回 `None`（派生可重建）。"""

    path = runtime_path(session, app_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema") != RUNTIME_SCHEMA:
        return None
    if data.get("app_id") != app_id:
        return None
    pid = data.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    token = data.get("token")
    if not isinstance(token, str):
        return None
    started_at = data.get("started_at")
    if not isinstance(started_at, str):
        return None
    port = data.get("port")
    if port is not None and (not isinstance(port, int) or isinstance(port, bool)):
        return None
    host = data.get("host")
    if not isinstance(host, str):
        host = DEFAULT_HOST
    return RuntimeRecord(
        app_id=app_id,
        pid=pid,
        token=token,
        started_at=started_at,
        port=port,
        host=host,
    )


def write_runtime(
    session: Any,
    app_id: str,
    *,
    pid: int,
    port: int | None = None,
    token: str | None = None,
    started_at: str | None = None,
) -> RuntimeRecord:
    """整文件写运行态（`__cache__` 内，UTF-8 + LF）。"""

    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise ValueError(f"pid 必须是正整数：{pid!r}")
    record = RuntimeRecord(
        app_id=app_id,
        pid=pid,
        token=token or new_token(),
        started_at=started_at or _now(),
        port=port,
    )
    path = runtime_path(session, app_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (json.dumps(record.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(body)
    return record


def clear_runtime(session: Any, app_id: str) -> bool:
    """删除运行态；返回是否真的删了（缺失即幂等）。"""

    path = runtime_path(session, app_id)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# pid 存活
# ---------------------------------------------------------------------------

_KERNEL32_CACHE = None


def kernel32_api():
    """配置好 argtypes/restype 的 kernel32（HANDLE 在 64 位上必须按指针处理）。"""

    global _KERNEL32_CACHE
    if _KERNEL32_CACHE is not None:
        return _KERNEL32_CACHE
    import ctypes

    # use_last_error=True 才能让 get_last_error 取到 OpenProcess 的错误码。
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _KERNEL32_CACHE = kernel32
    return kernel32


def _windows_pid_alive(pid: int) -> bool:
    import ctypes

    kernel32 = kernel32_api()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
    if not handle:
        # 5 = ERROR_ACCESS_DENIED：进程存在但当前用户无权查询 → 保守按存活处理。
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_uint32(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _posix_pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def pid_alive(pid: Any) -> bool:
    """pid 是否存活。非法 pid（非正整数）→ `False`。"""

    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        if os.name == "nt":
            return _windows_pid_alive(pid)
        return _posix_pid_alive(pid)
    except Exception:  # noqa: BLE001 - 探测本身失败时保守按存活处理
        return True


def wait_for_exit(pid: int, timeout: float, *, interval: float = 0.05) -> bool:
    """在 `timeout` 秒内等 pid 消失；返回是否已退出。"""

    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(interval)
    return not pid_alive(pid)


def instance_state(session: Any, app_id: str) -> dict[str, Any]:
    """运行态摘要：`{running, pid, alive, port, stale_runtime, started_at, host, record}`。

    - 没有 runtime.json → 全部空（`stale_runtime=False`）；
    - 有记录且 pid 存活 → `running=True`；
    - 有记录但 pid 不存活 → `running=False`、`stale_runtime=True`（可 `--force` 接管）。
    """

    record = read_runtime(session, app_id)
    if record is None:
        return {
            "running": False,
            "pid": None,
            "alive": None,
            "port": None,
            "stale_runtime": False,
            "started_at": None,
            "host": None,
            "record": None,
        }
    alive = pid_alive(record.pid)
    return {
        "running": alive,
        "pid": record.pid,
        "alive": alive,
        "port": record.port,
        "stale_runtime": not alive,
        "started_at": record.started_at,
        "host": record.host,
        "record": record,
    }


__all__ = [
    "CACHE_DIR",
    "DEFAULT_HOST",
    "RUN_LOG_NAME",
    "RUNTIME_NAME",
    "RUNTIME_SCHEMA",
    "TOKEN_BYTES",
    "RuntimeRecord",
    "cache_dir",
    "clear_runtime",
    "instance_state",
    "is_reparse_link",
    "kernel32_api",
    "new_token",
    "pid_alive",
    "read_runtime",
    "runtime_path",
    "session_root",
    "wait_for_exit",
    "write_runtime",
]
