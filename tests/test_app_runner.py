"""A2b 验收：`runner` 的 SDK 环境注入、cwd、退出码透传与后台派生。

口径：

- env 必含 `SA_APP_ID` / `SA_APP_SESSION` / `SA_APP_CACHE` / `SA_APP_READONLY=1` /
  `SA_APP_TOKEN` / `PYTHONDONTWRITEBYTECODE=1` / `PYTHONPYCACHEPREFIX=<cache>/pycache`；
- cwd = `<session>/__src__/<entry.cwd>`；
- 前台退出码透传；`__pycache__` 不落 `__src__`（落 `<cache>/pycache`）；
- 后台派生写 `runtime.json`、pid 存活，`terminate` 能杀掉。
"""

from __future__ import annotations

import dataclasses
import os
import sys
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


if __name__ == "__main__":
    unittest.main()
