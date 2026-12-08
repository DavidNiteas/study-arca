"""执行 app 入口命令：SDK 环境注入、前台运行、后台派生与终止。

**本包唯一允许 import `subprocess` 的模块**（架构约束，`:mod:`tests.test_architecture`
守卫）：app 代码执行（`run_foreground` / `run_command` / `spawn_background`）、进程终止
（`terminate` 的 `taskkill` 回退）与只读子进程查询（`capture`，`trust` 的
`git ls-files` 走这里）都经此单一出口。

SDK 环境（用户裁定 6.1 / 经理裁定 6.2）：

| 变量 | 值 |
|---|---|
| `SA_APP_ID` | `app.json` 的 `app_id` |
| `SA_APP_SESSION` | session 根（**只读**） |
| `SA_APP_CACHE` | `__cache__/<app_id>/`（**唯一可写**） |
| `SA_APP_READONLY` | `1` |
| `SA_APP_TOKEN` | 运行 token（`runtime.new_token()`） |
| `SA_APP_PORT` | 绑定端口（未指定则不注入） |
| `PYTHONDONTWRITEBYTECODE` | `1`（蓝图 R1：不往 `__src__` 落 `__pycache__`） |
| `PYTHONPYCACHEPREFIX` | `<cache>/pycache` |

执行口径：

- cwd = `<session>/__src__/<entry.cwd>`，且解析后必须仍在 `__src__` 内；
- argv 直接执行（不经 shell），stdout/stderr 透传；
- 前台**退出码透传**（POSIX 被信号杀死时为 `-signo`）；
- 后台 `spawn_background` 派生**无窗口、独立进程组**的后台进程（Windows：
  `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`，**不用**会新建可见控制台窗口的
  `DETACHED_PROCESS`；POSIX：`start_new_session=True`），stdout/stderr 落
  `__cache__/<app_id>/run.log`，并写 `runtime.json`。
"""

from __future__ import annotations

import io
import os
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import runtime
from .contract import SRC_DIR, AppContract

__all__ = [
    "AppRunError",
    "build_env",
    "capture",
    "entry_cwd",
    "run_command",
    "run_foreground",
    "spawn_background",
    "terminate",
]


class AppRunError(RuntimeError):
    """入口命令无法执行（cwd 逃逸 / 目录不存在 / 可执行文件缺失）。"""


def _root(session: Any) -> Path:
    return runtime.session_root(session)


def _guard_cache(cache: Path) -> None:
    """写面守卫：`__cache__` 与 `<app_id>` 不得是重解析点（防写穿到 session 外）。"""

    parent = cache.parent
    if parent.exists() and runtime.is_reparse_link(parent):
        raise AppRunError(f"拒绝把 app 输出写入重解析点（symlink/junction）：{parent}")
    if (cache.exists() or cache.is_symlink()) and runtime.is_reparse_link(cache):
        raise AppRunError(f"拒绝把 app 输出写入重解析点（symlink/junction）：{cache}")


def entry_cwd(contract: AppContract, session: Any) -> Path:
    """入口工作目录：`<session>/__src__/<entry.cwd>`（必须存在且不逃出 `__src__`）。"""

    src = (_root(session) / SRC_DIR).resolve()
    target = (src / contract.entry.cwd).resolve()
    try:
        target.relative_to(src)
    except ValueError as exc:
        raise AppRunError(
            f"entry.cwd 逃出 __src__：{contract.entry.cwd!r}（解析为 {target}）"
        ) from exc
    if not target.is_dir():
        raise AppRunError(f"entry.cwd 目录不存在：{target}")
    return target


def build_env(
    contract: AppContract,
    session: Any,
    *,
    token: str,
    port: int | None = None,
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """构造 app 进程环境：继承当前环境 + 注入 SDK 变量。"""

    root = _root(session)
    cache = runtime.cache_dir(root, contract.app_id)
    _guard_cache(cache)
    cache.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update(
        {
            "SA_APP_ID": contract.app_id,
            "SA_APP_SESSION": str(root.resolve()),
            "SA_APP_CACHE": str(cache.resolve()),
            "SA_APP_READONLY": "1",
            "SA_APP_TOKEN": token,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPYCACHEPREFIX": str((cache / "pycache").resolve()),
        }
    )
    if port is not None:
        env["SA_APP_PORT"] = str(port)
    else:
        env.pop("SA_APP_PORT", None)
    if extra:
        env.update({str(key): str(value) for key, value in extra.items()})
    return env


def capture(
    argv: Sequence[str], *, cwd: str | Path | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess:
    """只读子进程查询（capture_output，二进制）。

    调用方（如 `trust` 的 `git ls-files`）自行处理非零退出与 `OSError`。
    """

    return subprocess.run(
        [str(item) for item in argv],
        cwd=str(cwd) if cwd is not None else None,
        capture_output=True,
        timeout=timeout,
    )


def _argv(contract: AppContract) -> list[str]:
    argv = [str(item) for item in contract.entry.command]
    if not argv:
        raise AppRunError("entry.command 为空：无法执行")
    return argv


def run_foreground(
    contract: AppContract,
    session: Any,
    *,
    token: str,
    port: int | None = None,
    stdout: Any = None,
    stderr: Any = None,
    stdin: Any = None,
) -> int:
    """前台执行入口命令，返回子进程退出码（透传）。"""

    cwd = entry_cwd(contract, session)
    env = build_env(contract, session, token=token, port=port)
    argv = _argv(contract)
    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd),
            env=env,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
        )
    except FileNotFoundError as exc:
        raise AppRunError(
            f"入口命令不存在或不可执行：{argv[0]!r}"
            f"（{contract.entry.kind or 'kind 未声明'}；不管理工具链，缺什么报什么）"
        ) from exc
    except OSError as exc:
        raise AppRunError(f"入口命令执行失败：{argv[0]!r}（{exc}）") from exc
    return completed.returncode


def _stream_target(stream: Any) -> tuple[Any, bool]:
    """子进程输出目标：有真实 fd 就直接写；无 fd（StringIO 等）→ PIPE 后回填。"""

    if stream is None:
        return None, False
    try:
        stream.fileno()
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        return subprocess.PIPE, True
    return stream, False


def run_command(
    contract: AppContract,
    session: Any,
    command: Sequence[str],
    *,
    token: str,
    stdout: Any = None,
    stderr: Any = None,
    stdin: Any = None,
) -> int:
    """执行契约里的任意命令（当前用于 `build.command`），cwd/SDK 环境同入口。

    与 :func:`run_foreground` 的差别只有 argv 来源：本函数执行调用方给定的命令数组
    （`build.command`），工作目录仍钉在 `<session>/__src__/<entry.cwd>`。退出码透传；
    可执行文件缺失 → :class:`AppRunError`（不静默降级、不猜工具链）。
    """

    argv = [str(item) for item in command]
    if not argv:
        raise AppRunError("命令为空：无法执行")
    cwd = entry_cwd(contract, session)
    env = build_env(contract, session, token=token)
    out_target, out_piped = _stream_target(stdout)
    err_target, err_piped = _stream_target(stderr)
    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd),
            env=env,
            stdin=stdin,
            stdout=out_target,
            stderr=err_target,
        )
    except FileNotFoundError as exc:
        raise AppRunError(
            f"命令不存在或不可执行：{argv[0]!r}（不管理工具链，缺什么报什么）"
        ) from exc
    except OSError as exc:
        raise AppRunError(f"命令执行失败：{argv[0]!r}（{exc}）") from exc
    if out_piped and completed.stdout:
        stdout.write(completed.stdout.decode("utf-8", "replace"))
    if err_piped and completed.stderr:
        stderr.write(completed.stderr.decode("utf-8", "replace"))
    return completed.returncode


def _spawn_kwargs() -> dict[str, Any]:
    """后台进程创建口径：脱离父控制台、独立 Ctrl+C 组，且**不建窗口**。

    为什么不用 `DETACHED_PROCESS`：父进程本身没有控制台时（harness / pytest 即如此：
    `GetConsoleWindow()=0`、stdout 不是 tty），Windows 会为该控制台程序新建一个**可见**
    控制台窗口（Win11 默认终端下窗口类 `CASCADIA_HOSTING_WINDOW_CLASS`、`visible=True`、
    标题为命令行；经典 conhost 下为 `ConsoleWindowClass`）。测试期每派生一个后台 app
    就多一个黑窗，且用例活着（sleeper）窗口就不消失；窗口终端里还会报
    `0x800700e8`（虚拟内存不足）。

    `CREATE_NO_WINDOW` 语义上覆盖了我们需要的两点——"不继承父控制台 / 不共用父的
    Ctrl+C 组（配 `CREATE_NEW_PROCESS_GROUP`）"——但**不创建窗口**；后台 app 的
    stdout/stderr 本来就重定向到 `run.log`，不需要控制台。

    其余派生点保持无 flags：`run_foreground` / `run_command`（`subprocess.run`）与
    `capture` 的 std 句柄是继承/管道，父进程无控制台时子进程也不会建窗（实测无窗口），
    **不要**给这三处补 `DETACHED_PROCESS`，否则会复现本 SF-6 的弹窗。
    """

    if os.name == "nt":
        return {
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        }
    return {"start_new_session": True}


def spawn_background(
    contract: AppContract,
    session: Any,
    *,
    token: str | None = None,
    port: int | None = None,
    env_extra: Mapping[str, str] | None = None,
) -> runtime.RuntimeRecord:
    """派生**无窗口**后台进程 → 写 `runtime.json` → 返回运行态记录。"""

    cwd = entry_cwd(contract, session)
    token = token or runtime.new_token()
    env = build_env(contract, session, token=token, port=port, extra=env_extra)
    argv = _argv(contract)
    cache = runtime.cache_dir(session, contract.app_id)
    cache.mkdir(parents=True, exist_ok=True)
    log_path = cache / runtime.RUN_LOG_NAME
    try:
        with open(log_path, "ab") as log:
            process = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                **_spawn_kwargs(),
            )
    except FileNotFoundError as exc:
        raise AppRunError(
            f"入口命令不存在或不可执行：{argv[0]!r}"
            f"（{contract.entry.kind or 'kind 未声明'}；不管理工具链，缺什么报什么）"
        ) from exc
    except OSError as exc:
        raise AppRunError(f"入口命令执行失败：{argv[0]!r}（{exc}）") from exc
    return runtime.write_runtime(
        session, contract.app_id, pid=process.pid, port=port, token=token
    )


# ---------------------------------------------------------------------------
# 终止
# ---------------------------------------------------------------------------

_TERMINATE = 0x0001


def _windows_terminate(pid: int) -> bool:
    kernel32 = runtime.kernel32_api()
    handle = kernel32.OpenProcess(_TERMINATE, 0, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def _taskkill(pid: int, *, force: bool, tree: bool = True) -> bool:
    argv = ["taskkill", "/PID", str(pid)]
    if tree:
        argv.append("/T")
    if force:
        argv.append("/F")
    try:
        completed = capture(argv)
    except (OSError, FileNotFoundError):
        return False
    return completed.returncode == 0


def terminate(pid: int, *, timeout: float = 5.0) -> str:
    """终止实例：先礼后兵。

    返回口径：`not-running`（本来就不在）/ `exited`（自行退出）/ `terminated`
    （graceful 或 `taskkill /T`）/ `killed`（`taskkill /F /T` 或 `TerminateProcess`）/
    `unknown`（无法终止）。

    Windows 无 POSIX 信号：先 `taskkill /PID <pid> /T`（不带 `/F`，给 GUI 程序
    WM_CLOSE 的机会）；若信号发不出去（无控制台/无窗口的进程）则立即转强杀；
    若已发出但超时未退，同样转 `taskkill /F /T`，再不行 `TerminateProcess`。
    POSIX：`SIGTERM` → 超时后 `SIGKILL`。
    """

    if not runtime.pid_alive(pid):
        return "not-running"
    if os.name != "nt":
        import signal

        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            return "not-running" if not runtime.pid_alive(pid) else "unknown"
        if runtime.wait_for_exit(pid, timeout):
            return "terminated"
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            return "unknown"
        runtime.wait_for_exit(pid, 5.0)
        return "killed"

    if _taskkill(pid, force=False):
        # 优雅信号已发出：给它 `timeout` 秒自行退出。
        if runtime.wait_for_exit(pid, timeout):
            return "terminated"
    if not runtime.pid_alive(pid):
        return "exited"
    # 无控制台/无窗口的进程不接受 WM_CLOSE：taskkill 立即失败，直接进强杀。
    if _taskkill(pid, force=True):
        runtime.wait_for_exit(pid, 5.0)
        return "killed"
    if _windows_terminate(pid):
        runtime.wait_for_exit(pid, 5.0)
        return "killed"
    return "unknown"
