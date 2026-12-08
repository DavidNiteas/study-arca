"""A2b 验收：`sa app` CLI（run / start / stop / status / launcher / clean-cache）。

退出码口径：0 成功 / 1 执行失败（含安全拒绝）/ 2 契约非法或非 app session /
3 信任门或单实例。`run` 的退出码透传子进程。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from app_support import SLEEPER_MAIN, AppSession

from study_arca.app import runtime as runtime_mod
from study_arca.app import trust as trust_mod
from study_arca.cli import main


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.app = AppSession()
        self.addCleanup(self.app.cleanup)

    def run_cli(self, argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def single_json(self, text: str) -> dict:
        line = text.strip()
        self.assertEqual(line.count("\n"), 0, f"回执必须是单行 JSON：{line!r}")
        return json.loads(line)

    def app_argv(self, action: str, *extra: str) -> list[str]:
        return ["app", action, str(self.app.root), *extra]

    def stop_quietly(self):
        self.run_cli(self.app_argv("stop"))


class TrustGateTests(CliTestCase):
    def test_run_without_allow_exec_is_refused(self):
        code, out, err = self.run_cli(self.app_argv("run"))
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn("--allow-exec", err)
        self.assertIsNone(trust_mod.read_trust(self.app.root, self.app.session_id))

    def test_run_with_allow_exec_records_digest_then_trusted(self):
        code, _out, _err = self.run_cli(self.app_argv("run", "--allow-exec"))
        self.assertEqual(code, 0)
        record = trust_mod.read_trust(self.app.root, self.app.session_id)
        self.assertIsNotNone(record)
        self.assertEqual(len(record["digest"]), 64)

        # 摘要不变 → 不再需要 --allow-exec
        code, _out, _err = self.run_cli(self.app_argv("run"))
        self.assertEqual(code, 0)

    def test_changed_code_requires_reconfirm(self):
        self.assertEqual(self.run_cli(self.app_argv("run", "--allow-exec"))[0], 0)
        self.app.write_src("main.py", self.app.src.joinpath("main.py").read_text("utf-8") + "\n# edited\n")
        code, _out, err = self.run_cli(self.app_argv("run"))
        self.assertEqual(code, 3)
        self.assertIn("摘要已变化", err)
        # 重新确认后可跑
        self.assertEqual(self.run_cli(self.app_argv("run", "--allow-exec"))[0], 0)

    def test_status_launcher_and_clean_cache_do_not_touch_trust(self):
        self.assertEqual(self.run_cli(self.app_argv("status"))[0], 0)
        self.assertEqual(self.run_cli(self.app_argv("launcher"))[0], 0)
        self.assertEqual(self.run_cli(self.app_argv("clean-cache"))[0], 0)
        self.assertIsNone(trust_mod.read_trust(self.app.root, self.app.session_id))


class RunTests(CliTestCase):
    def test_exit_code_passthrough_and_json_on_stderr(self):
        with patch.dict(os.environ, {"SA_TEST_EXIT": "7"}):
            code, out, err = self.run_cli(self.app_argv("run", "--allow-exec", "--json"))
        self.assertEqual(code, 7)
        self.assertEqual(out, "", "run 的 stdout 属于 app，回执不得混入")
        receipt = self.single_json(err)
        self.assertEqual(receipt["command"], "app run")
        self.assertEqual(receipt["exit_code"], 7)
        self.assertEqual(receipt["app_id"], self.app.session_id)
        self.assertTrue(receipt["trust"]["confirmed"])

    def test_contract_invalid_is_exit_2(self):
        self.app.contract_path.write_text('{"schema": "sa.app/9"}', encoding="utf-8")
        code, _out, err = self.run_cli(self.app_argv("run", "--allow-exec"))
        self.assertEqual(code, 2)
        self.assertIn("契约非法", err)

    def test_missing_entry_command_is_exit_1(self):
        self.app.write_contract(command=["definitely-not-a-real-binary-xyz"])
        code, _out, err = self.run_cli(self.app_argv("run", "--allow-exec"))
        self.assertEqual(code, 1)
        self.assertIn("入口命令", err)

    def test_non_app_session_is_exit_2(self):
        other = AppSession(features=["view"])
        self.addCleanup(other.cleanup)
        code, _out, err = self.run_cli(["app", "run", str(other.root), "--allow-exec"])
        self.assertEqual(code, 2)
        self.assertIn("非 app session", err)


class StatusTests(CliTestCase):
    def test_status_fields(self):
        code, out, _err = self.run_cli(self.app_argv("status", "--json"))
        self.assertEqual(code, 0)
        report = self.single_json(out)
        self.assertEqual(report["command"], "app status")
        self.assertTrue(report["contract"]["ok"])
        self.assertEqual(report["contract"]["errors"], [])
        self.assertEqual(set(report["trust"]), {"digest", "confirmed", "stale", "confirmed_at", "files"})
        self.assertFalse(report["trust"]["confirmed"])
        self.assertEqual(
            set(report["instance"]),
            {"running", "pid", "alive", "port", "stale_runtime", "started_at", "host"},
        )
        self.assertFalse(report["instance"]["running"])
        self.assertEqual(set(report["build"]), {"exists", "dir", "artifacts"})
        self.assertEqual(set(report["cache"]), {"dir", "files", "bytes"})

    def test_status_invalid_contract_is_exit_2_but_still_reports(self):
        self.app.contract_path.write_text("{}", encoding="utf-8")
        code, out, _err = self.run_cli(self.app_argv("status", "--json"))
        self.assertEqual(code, 2)
        report = self.single_json(out)
        self.assertFalse(report["contract"]["ok"])
        self.assertTrue(report["contract"]["errors"])


class StartStopTests(CliTestCase):
    def setUp(self):
        self.app = AppSession(main_py=SLEEPER_MAIN)
        self.addCleanup(self.app.cleanup)
        self.addCleanup(self.stop_quietly)

    def test_start_status_stop(self):
        code, out, _err = self.run_cli(self.app_argv("start", "--allow-exec", "--json"))
        self.assertEqual(code, 0)
        started = self.single_json(out)
        self.assertEqual(started["status"], "started")
        self.assertGreater(started["pid"], 0)
        self.assertEqual(Path(started["runtime"]), self.app.runtime_path())
        self.assertTrue(runtime_mod.pid_alive(started["pid"]))

        code, out, _err = self.run_cli(self.app_argv("status", "--json"))
        self.assertEqual(code, 0)
        status = self.single_json(out)
        self.assertTrue(status["instance"]["running"])
        self.assertEqual(status["instance"]["pid"], started["pid"])

        code, out, _err = self.run_cli(self.app_argv("stop", "--json"))
        self.assertEqual(code, 0)
        stopped = self.single_json(out)
        self.assertTrue(stopped["stopped"])
        self.assertFalse(runtime_mod.pid_alive(started["pid"]))
        self.assertFalse(self.app.runtime_path().exists())

        code, out, _err = self.run_cli(self.app_argv("status", "--json"))
        self.assertEqual(code, 0)
        self.assertFalse(self.single_json(out)["instance"]["running"])

    def test_single_instance_refused(self):
        self.assertEqual(self.run_cli(self.app_argv("start", "--allow-exec", "--json"))[0], 0)
        code, out, err = self.run_cli(self.app_argv("start", "--allow-exec", "--json"))
        self.assertEqual(code, 3)
        receipt = self.single_json(out)
        self.assertEqual(receipt["reason"], "instance_running")
        self.assertIn("单实例", err)

    def test_stale_runtime_requires_force(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=30)
        runtime_mod.write_runtime(self.app.root, self.app.session_id, pid=dead.pid, port=5000)

        code, out, err = self.run_cli(self.app_argv("start", "--allow-exec", "--json"))
        self.assertEqual(code, 3)
        self.assertEqual(self.single_json(out)["reason"], "stale_runtime")
        self.assertIn("--force", err)

        code, out, _err = self.run_cli(
            self.app_argv("start", "--allow-exec", "--force", "--json")
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.single_json(out)["status"], "started")
        self.assertNotEqual(
            runtime_mod.read_runtime(self.app.root, self.app.session_id).pid, dead.pid
        )

    def test_stop_without_runtime_is_ok(self):
        code, out, _err = self.run_cli(self.app_argv("stop", "--json"))
        self.assertEqual(code, 0)
        receipt = self.single_json(out)
        self.assertFalse(receipt["stopped"])
        self.assertEqual(receipt["reason"], "not_running")
        self.assertFalse(receipt["stale_runtime_cleared"])

    def test_stop_clears_stale_runtime(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=30)
        runtime_mod.write_runtime(self.app.root, self.app.session_id, pid=dead.pid)
        code, out, err = self.run_cli(self.app_argv("stop"))
        self.assertEqual(code, 0)
        receipt = self.single_json(out)
        self.assertFalse(receipt["stopped"], "陈旧记录不算「本次停止」")
        self.assertEqual(receipt["reason"], "not_running")
        self.assertTrue(receipt["stale_runtime_cleared"])
        self.assertFalse(self.app.runtime_path().exists())
        self.assertIn("已清理陈旧记录", err)
        self.assertNotIn("已停止", err)

    def test_run_refused_when_instance_running(self):
        self.assertEqual(self.run_cli(self.app_argv("start", "--allow-exec"))[0], 0)
        pid = runtime_mod.read_runtime(self.app.root, self.app.session_id).pid
        code, out, err = self.run_cli(self.app_argv("run", "--json"))
        self.assertEqual(code, 3)
        self.assertEqual(out, "", "run 的 stdout 属于 app")
        receipt = self.single_json(err)
        self.assertEqual(receipt["command"], "app run")
        self.assertEqual(receipt["reason"], "instance_running")
        self.assertEqual(receipt["session_id"], self.app.session_id)
        self.assertEqual(runtime_mod.read_runtime(self.app.root, self.app.session_id).pid, pid)


class RunInstanceGateTests(CliTestCase):
    """P2-2：`run` 与 `start` 同口径的单实例门（用快退入口，避免跑满睡满）。"""

    def test_run_force_takes_over_stale_runtime(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=30)
        runtime_mod.write_runtime(self.app.root, self.app.session_id, pid=dead.pid)

        code, _out, err = self.run_cli(self.app_argv("run", "--allow-exec", "--json"))
        self.assertEqual(code, 3)
        self.assertEqual(self.single_json(err)["reason"], "stale_runtime")

        code, out, err = self.run_cli(
            self.app_argv("run", "--allow-exec", "--force", "--json")
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertTrue((self.app.cache / "report.json").is_file(), "接管后应真的执行了入口")
        self.assertFalse(self.app.runtime_path().exists(), "run 不接管陈旧记录")

    def test_force_does_not_clear_stale_runtime_on_trust_refusal(self):
        """P3-4：信任门拒绝时，`--force` 不得提前清陈旧记录（零写盘）。"""
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=30)
        runtime_mod.write_runtime(self.app.root, self.app.session_id, pid=dead.pid)
        before = self.app.runtime_path().read_bytes()

        code, _out, err = self.run_cli(self.app_argv("run", "--force", "--json"))
        self.assertEqual(code, 3)
        self.assertEqual(self.single_json(err)["reason"], "trust_missing")
        self.assertTrue(self.app.runtime_path().is_file(), "拒绝路径不得清写运行态")
        self.assertEqual(self.app.runtime_path().read_bytes(), before)


class TrustGateOrderTests(CliTestCase):
    """P2-1：拒绝路径不得写 trust（单实例检查前移）。"""

    def setUp(self):
        self.app = AppSession(main_py=SLEEPER_MAIN)
        self.addCleanup(self.app.cleanup)
        self.addCleanup(self.stop_quietly)

    def test_refused_start_does_not_write_trust(self):
        self.assertEqual(self.run_cli(self.app_argv("start", "--allow-exec"))[0], 0)
        trust_path = trust_mod.trust_path(self.app.root, self.app.session_id)
        before = trust_path.read_bytes()

        self.app.write_src(
            "main.py", (self.app.src / "main.py").read_text("utf-8") + "\n# edited\n"
        )
        code, out, err = self.run_cli(self.app_argv("start", "--allow-exec", "--json"))
        self.assertEqual(code, 3)
        receipt = self.single_json(out)
        self.assertEqual(receipt["reason"], "instance_running")
        self.assertEqual(receipt["session_id"], self.app.session_id)
        self.assertIn("单实例", err)
        self.assertEqual(trust_path.read_bytes(), before, "拒绝路径不得改写 trust.json")

        # 停掉实例后，未确认的新摘要仍必须被信任门拦住（证明摘要没被偷偷换成新值）
        self.assertEqual(self.run_cli(self.app_argv("stop"))[0], 0)
        code, out, err = self.run_cli(self.app_argv("run", "--json"))
        self.assertEqual(code, 3)
        self.assertEqual(self.single_json(err)["reason"], "trust_changed")
        self.assertEqual(trust_path.read_bytes(), before)


class RunRefusalJsonTests(CliTestCase):
    """P2-3：`run --json` 的拒绝路径也往 stderr 打**恰好一行** JSON。"""

    def test_trust_missing_refusal_json(self):
        code, out, err = self.run_cli(self.app_argv("run", "--json"))
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertEqual(len(err.strip().splitlines()), 1, "--json 只允许一行 JSON")
        receipt = self.single_json(err)
        self.assertEqual(receipt["command"], "app run")
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["reason"], "trust_missing")

    def test_contract_invalid_refusal_json_is_single_line(self):
        self.app.contract_path.write_text('{"schema": "sa.app/9"}', encoding="utf-8")
        code, out, err = self.run_cli(self.app_argv("run", "--allow-exec", "--json"))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(
            len(err.strip().splitlines()), 1, "--json 模式不得混入人读错误行"
        )
        receipt = self.single_json(err)
        self.assertEqual(receipt["reason"], "contract_invalid")
        self.assertTrue(receipt["errors"])

    def test_human_refusal_without_json(self):
        code, _out, err = self.run_cli(self.app_argv("run"))
        self.assertEqual(code, 3)
        self.assertIn("app run", err)
        self.assertIn("trust_missing", err)
        self.assertNotIn('"reason"', err)


class LauncherCliTests(CliTestCase):
    def test_launcher_creates_scripts(self):
        code, out, _err = self.run_cli(self.app_argv("launcher", "--json"))
        self.assertEqual(code, 0)
        report = self.single_json(out)
        self.assertEqual(
            Path(report["cmd"]).read_text(encoding="utf-8"),
            f"sa app run {self.app.session_id} --force\n",
        )
        sh_lines = Path(report["sh"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            sh_lines, ["#!/bin/sh", f"sa app run {self.app.session_id} --force"]
        )

    def test_launcher_double_click_still_refused_when_running(self):
        """启动器带 `--force` 只接管死 pid：活实例下再跑同一行仍被拒。"""
        self.app.write_src("main.py", SLEEPER_MAIN)
        self.assertEqual(
            self.run_cli(self.app_argv("start", "--allow-exec"))[0], 0
        )
        self.addCleanup(self.stop_quietly)
        self.assertEqual(
            self.run_cli(self.app_argv("launcher"))[0], 0
        )
        script = (self.app.cache / "launch.cmd").read_text(encoding="utf-8").strip()
        self.assertEqual(script, f"sa app run {self.app.session_id} --force")
        # 启动器正文用 session_id；按 id 解析需「在 v2 项目内」，属 A4 已记档前提。
        # 本用例用显式目录替换定位参数，只验证「活实例下同一行仍被拒」。
        args = script.split()[2:]
        args[1] = str(self.app.root)
        code, out, err = self.run_cli(["app", *args, "--json"])
        self.assertEqual(code, 3)
        self.assertEqual(self.single_json(err)["reason"], "instance_running")


class CacheGuardTests(CliTestCase):
    """P3-1：缓存重解析点守卫必须早于 trust 写盘（run/start/build/publish 共享）。"""

    def test_run_refuses_when_cache_is_junction_and_writes_nothing(self):
        outside = self.app.root.parent / "outside-cache"
        outside.mkdir()
        try:
            os.symlink(outside, self.app.root / "__cache__", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不能创建目录符号链接")
        code, _out, err = self.run_cli(self.app_argv("run", "--allow-exec", "--json"))
        self.assertEqual(code, 1)
        self.assertEqual(self.single_json(err)["reason"], "reparse_point")
        self.assertEqual(list(outside.iterdir()), [], "trust.json 不得写穿到外部目标")


class CleanCacheTests(CliTestCase):
    def test_clean_cache_removes_only_app_cache(self):
        self.assertEqual(self.run_cli(self.app_argv("run", "--allow-exec"))[0], 0)
        self.assertTrue(self.app.cache.is_dir())
        code, out, _err = self.run_cli(self.app_argv("clean-cache", "--json"))
        self.assertEqual(code, 0)
        report = self.single_json(out)
        self.assertTrue(report["removed"])
        self.assertGreater(report["files"], 0)
        self.assertFalse(self.app.cache.exists())
        self.assertTrue((self.app.src / "app.json").is_file(), "只删 __cache__，不碰 __src__")

        code, out, _err = self.run_cli(self.app_argv("clean-cache", "--json"))
        self.assertEqual(code, 0)
        second = self.single_json(out)
        self.assertFalse(second["removed"])
        self.assertEqual(second["reason"], "not_found")

    def test_clean_cache_refused_on_reparse_point(self):
        cache_parent = self.app.root / "__cache__"
        cache_parent.mkdir()
        outside = self.app.root.parent / "outside-cache"
        outside.mkdir()
        link = cache_parent / self.app.session_id
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不能创建目录符号链接")
        code, out, err = self.run_cli(self.app_argv("clean-cache", "--json"))
        self.assertEqual(code, 1)
        self.assertEqual(self.single_json(out)["reason"], "reparse_point")
        self.assertIn("重解析点", err)
        self.assertTrue(outside.is_dir(), "拒绝时不得删到链接目标")

    def test_clean_cache_refused_when_running(self):
        sleeper = AppSession(main_py=SLEEPER_MAIN)
        self.addCleanup(sleeper.cleanup)
        self.addCleanup(lambda: self.run_cli(["app", "stop", str(sleeper.root)]))
        self.assertEqual(self.run_cli(["app", "start", str(sleeper.root), "--allow-exec"])[0], 0)
        code, out, err = self.run_cli(["app", "clean-cache", str(sleeper.root), "--json"])
        self.assertEqual(code, 3)
        self.assertEqual(self.single_json(out)["reason"], "instance_running")
        self.assertIn("仍在运行", err)


if __name__ == "__main__":
    unittest.main()
