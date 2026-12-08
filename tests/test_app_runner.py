"""A2b 验收：`runner` 的 SDK 环境注入、cwd、退出码透传与后台派生。

口径：

- env 必含 `SA_APP_ID` / `SA_APP_SESSION` / `SA_APP_CACHE` / `SA_APP_READONLY=1` /
  `SA_APP_TOKEN` / `PYTHONDONTWRITEBYTECODE=1` / `PYTHONPYCACHEPREFIX=<cache>/pycache`；
- cwd = `<session>/__src__/<entry.cwd>`；
- 前台退出码透传；`__pycache__` 不落 `__src__`（落 `<cache>/pycache`）；
- 后台派生写 `runtime.json`、pid 存活，`terminate` 能杀掉。
"""

from __future__ import annotations

import ctypes
import dataclasses
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app_support import SLEEPER_MAIN, AppSession

from study_arca.app import contract as contract_mod
from study_arca.app import runner as runner_mod
from study_arca.app import runtime as runtime_mod


class RunnerTestCase(unittest.TestCase):
    def setUp(self):
        self.app = AppSession()
        self.addCleanup(self.app.cleanup)

    def contract(self):
        return contract_mod.load_contract(self.app.root)

    def run_app(self, **kwargs):
        kwargs.setdefault("token", "tok-run")
        return runner_mod.run_foreground(self.contract(), self.app.root, **kwargs)


class EnvironmentTests(RunnerTestCase):
    def test_env_injection(self):
        code = self.run_app(port=8123)
        self.assertEqual(code, 0)
        report = self.app.report()
        env = report["env"]
        self.assertEqual(env["SA_APP_ID"], self.app.session_id)
        self.assertEqual(Path(env["SA_APP_SESSION"]).resolve(), self.app.root.resolve())
        self.assertEqual(Path(env["SA_APP_CACHE"]).resolve(), self.app.cache.resolve())
        self.assertEqual(env["SA_APP_READONLY"], "1")
        self.assertEqual(env["SA_APP_TOKEN"], "tok-run")
        self.assertEqual(env["SA_APP_PORT"], "8123")
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(
            Path(env["PYTHONPYCACHEPREFIX"]).resolve(),
            (self.app.cache / "pycache").resolve(),
        )

    def test_port_absent_when_not_requested(self):
        self.run_app()
        env = self.app.report()["env"]
        self.assertIsNone(env["SA_APP_PORT"])

    def test_pycache_does_not_land_in_src(self):
        self.run_app()
        self.assertFalse(
            (self.app.src / "__pycache__").exists(),
            "__src__ 是只读旁区：字节码不得落 __src__",
        )
        stray = [path for path in self.app.src.rglob("__pycache__")]
        self.assertEqual(stray, [])


class CwdTests(RunnerTestCase):
    def test_default_cwd_is_src(self):
        self.run_app()
        self.assertEqual(Path(self.app.report()["cwd"]).resolve(), self.app.src.resolve())

    def test_entry_cwd_relative_to_src(self):
        sub = self.app.src / "sub"
        sub.mkdir()
        (sub / "main.py").write_text(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "cache = Path(os.environ['SA_APP_CACHE'])\n"
            "cache.mkdir(parents=True, exist_ok=True)\n"
            "(cache / 'cwd.json').write_text(json.dumps(os.getcwd()), encoding='utf-8')\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        self.app.write_contract(cwd="sub")
        self.run_app()
        import json

        recorded = json.loads((self.app.cache / "cwd.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(recorded).resolve(), sub.resolve())

    def test_missing_cwd_raises(self):
        self.app.write_contract(cwd="nope")
        with self.assertRaises(runner_mod.AppRunError):
            self.run_app()

    def test_cwd_escape_is_rejected(self):
        contract = self.contract()
        escaped = dataclasses.replace(
            contract, entry=dataclasses.replace(contract.entry, cwd="..")
        )
        with self.assertRaises(runner_mod.AppRunError):
            runner_mod.entry_cwd(escaped, self.app.root)


class ExitCodeTests(RunnerTestCase):
    def test_exit_code_passthrough(self):
        with patch.dict(os.environ, {"SA_TEST_EXIT": "7"}):
            self.assertEqual(self.run_app(), 7)

    def test_missing_command_raises(self):
        self.app.write_contract(command=["definitely-not-a-real-binary-xyz"])
        with self.assertRaises(runner_mod.AppRunError):
            self.run_app()

    def test_reparse_cache_is_refused(self):
        outside = self.app.root.parent / "outside-cache"
        outside.mkdir()
        cache_parent = self.app.root / "__cache__"
        cache_parent.mkdir()
        link = cache_parent / self.app.session_id
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不能创建目录符号链接")
        with self.assertRaises(runner_mod.AppRunError):
            self.run_app()
        self.assertFalse((outside / "report.json").exists())


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.app = AppSession(main_py=SLEEPER_MAIN)
        self.addCleanup(self.app.cleanup)

    def test_spawn_writes_runtime_and_terminate(self):
        contract = contract_mod.load_contract(self.app.root)
        record = runner_mod.spawn_background(contract, self.app.root, token="tok-bg")
        self.addCleanup(lambda: runner_mod.terminate(record.pid, timeout=1.0))
        self.assertTrue(self.app.runtime_path().is_file())
        self.assertTrue(runtime_mod.pid_alive(record.pid))
        self.assertEqual(record.token, "tok-bg")
        log = self.app.cache / runtime_mod.RUN_LOG_NAME
        self.assertTrue(log.is_file())

        method = runner_mod.terminate(record.pid, timeout=1.0)
        self.assertIn(method, {"terminated", "killed"})
        self.assertFalse(runtime_mod.pid_alive(record.pid))
        self.assertTrue(runtime_mod.wait_for_exit(record.pid, 5.0))

    def test_terminate_not_running(self):
        import subprocess

        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait(timeout=30)
        self.assertEqual(runner_mod.terminate(process.pid), "not-running")


# ---------------------------------------------------------------------------
# SF-6：后台派生不得弹出可见控制台窗口
# ---------------------------------------------------------------------------

#: 控制台窗口类名：经典 conhost = `ConsoleWindowClass`，Windows Terminal 宿主 =
#: `CASCADIA_HOSTING_WINDOW_CLASS`（Win11 默认终端把控制台窗口交给它）。
_CONSOLE_CLASSES = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")

#: 探针入口：把子进程自己的 `GetConsoleWindow()` 写进 `__cache__/console.json`，然后长驻。
CONSOLE_PROBE_MAIN = """\
import ctypes
import os
import time
from pathlib import Path

cache = Path(os.environ["SA_APP_CACHE"])
cache.mkdir(parents=True, exist_ok=True)
(cache / "console.json").write_text(
    str(ctypes.windll.kernel32.GetConsoleWindow()), encoding="utf-8"
)
time.sleep(120)
"""


def _console_windows() -> list[dict]:
    """枚举当前桌面的控制台类窗口（hwnd / pid / class / visible / title）。"""

    user32 = ctypes.windll.user32
    windows: list[dict] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _visit(hwnd, _lparam):
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, 256)
        if name.value in _CONSOLE_CLASSES:
            pid = ctypes.c_uint32(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, 512)
            windows.append(
                {
                    "hwnd": int(hwnd or 0),
                    "pid": pid.value,
                    "class": name.value,
                    "visible": bool(user32.IsWindowVisible(hwnd)),
                    "title": title.value,
                }
            )
        return True

    user32.EnumWindows(callback_type(_visit), None)
    return windows


class BackgroundNoWindowTests(unittest.TestCase):
    """`spawn_background` 的进程创建口径：不建控制台窗口、子进程无控制台。

    口径（SF-6）：

    - 传 `DETACHED_PROCESS` 在父进程没有控制台时（harness / pytest）会为该控制台
      程序**新建一个可见窗口**；后台 app 的 stdout/stderr 本就重定向到 `run.log`，
      不需要控制台，因此改用 `CREATE_NO_WINDOW`（同样"不继承父控制台 + 不进同一
      Ctrl+C 组"，但不建窗口）。
    - 窗口归属说明：`DETACHED_PROCESS` 下弹出的可见窗口由终端宿主（conhost /
      Windows Terminal）持有，`GetWindowThreadProcessId` 拿到的是宿主 pid，**不等于**
      子进程 pid（实测：子进程 pid 78512 / 窗口 pid 67984）。故窗口检查按
      "派生前后可见控制台窗口的**新增**集合"判定，不按 pid 归属判定。
    """

    def setUp(self):
        if os.name != "nt":
            self.skipTest("仅 Windows：EnumWindows 控制台窗口检查")
        self.app = AppSession(main_py=SLEEPER_MAIN)
        self.addCleanup(self.app.cleanup)

    def spawn(self):
        contract = contract_mod.load_contract(self.app.root)
        record = runner_mod.spawn_background(contract, self.app.root, token="tok-win")
        self.addCleanup(lambda: runner_mod.terminate(record.pid, timeout=1.0))
        return record

    def test_spawn_flags_use_create_no_window(self):
        flags = runner_mod._spawn_kwargs()["creationflags"]
        self.assertFalse(
            flags & getattr(subprocess, "DETACHED_PROCESS", 0x00000008),
            "DETACHED_PROCESS 会在父进程无控制台时新建可见控制台窗口",
        )
        self.assertTrue(
            flags & getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            "需要 CREATE_NO_WINDOW：不继承父控制台且不建窗口",
        )
        self.assertTrue(
            flags & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200),
            "需要独立进程组：不与父共享 Ctrl+C 组",
        )

    def test_spawn_leaves_no_visible_console_window(self):
        before = {window["hwnd"] for window in _console_windows() if window["visible"]}
        record = self.spawn()
        deadline = time.monotonic() + 3.0
        offending: list[dict] = []
        while True:
            offending = [
                window
                for window in _console_windows()
                if window["visible"] and window["hwnd"] not in before
            ]
            if offending or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        self.assertEqual(
            offending,
            [],
            f"后台派生后出现可见控制台窗口（子进程 pid={record.pid}）：{offending}",
        )

    def test_child_process_has_no_console(self):
        self.app.write_src("main.py", CONSOLE_PROBE_MAIN)
        self.spawn()
        target = self.app.cache / "console.json"
        for _ in range(100):
            if target.exists():
                break
            time.sleep(0.05)
        self.assertTrue(target.exists(), "探针未写出 console.json：子进程没起来？")
        self.assertEqual(
            target.read_text(encoding="utf-8").strip(),
            "0",
            "后台子进程不应有控制台（GetConsoleWindow 应为 0）",
        )


if __name__ == "__main__":
    unittest.main()
