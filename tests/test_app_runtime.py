"""A2b 验收：运行态 `runtime.json`（`sa.app-runtime/1`）与 pid 存活探测。

覆盖（真起 `python -c sleep` 判存活，不做 mock）：

- pid 存活 / 不存活 / 非法 pid；
- runtime 写入→读取→清理（落 `__cache__/<app_id>/runtime.json`）；
- 陈旧 runtime（pid 不存活）判定 `stale_runtime`；
- token 唯一（`secrets.token_urlsafe(24)`）；
- 损坏 / app_id 不符的 runtime 按缺失处理。
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest

from app_support import AppSession

from study_arca.app import runtime as runtime_mod


class PidAliveTests(unittest.TestCase):
    def test_live_pid_is_alive(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(lambda: process.poll() is None and process.kill())
        try:
            self.assertTrue(runtime_mod.pid_alive(process.pid))
        finally:
            process.kill()
            process.wait(timeout=10)

    def test_exited_pid_is_not_alive(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait(timeout=30)
        self.assertFalse(runtime_mod.pid_alive(process.pid))

    def test_invalid_pid_is_not_alive(self):
        for value in (0, -1, None, "123", True):
            with self.subTest(value=value):
                self.assertFalse(runtime_mod.pid_alive(value))

    def test_wait_for_exit(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self.assertFalse(runtime_mod.wait_for_exit(process.pid, 0.2))
        finally:
            process.kill()
            process.wait(timeout=10)
        self.assertTrue(runtime_mod.wait_for_exit(process.pid, 5.0))


class RuntimeRecordTests(unittest.TestCase):
    def setUp(self):
        self.app = AppSession()
        self.addCleanup(self.app.cleanup)

    def test_write_read_clear_round_trip(self):
        record = runtime_mod.write_runtime(
            self.app.root,
            self.app.session_id,
            pid=4321,
            port=49213,
            token="tok-abc",
            started_at="2026-12-08T00:00:00+00:00",
        )
        self.assertEqual(record.pid, 4321)
        path = runtime_mod.runtime_path(self.app.root, self.app.session_id)
        self.assertEqual(path.name, "runtime.json")
        self.assertEqual(path.parent.name, self.app.session_id)
        self.assertEqual(path.parent.parent.name, "__cache__")
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], runtime_mod.RUNTIME_SCHEMA)
        self.assertEqual(stored["host"], "127.0.0.1")
        self.assertEqual(stored["port"], 49213)

        loaded = runtime_mod.read_runtime(self.app.root, self.app.session_id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.pid, 4321)
        self.assertEqual(loaded.token, "tok-abc")
        self.assertEqual(loaded.started_at, "2026-12-08T00:00:00+00:00")

        self.assertTrue(runtime_mod.clear_runtime(self.app.root, self.app.session_id))
        self.assertFalse(runtime_mod.clear_runtime(self.app.root, self.app.session_id))
        self.assertIsNone(runtime_mod.read_runtime(self.app.root, self.app.session_id))

    def test_missing_runtime_is_none(self):
        self.assertIsNone(runtime_mod.read_runtime(self.app.root, self.app.session_id))

    def test_corrupt_runtime_is_none(self):
        path = runtime_mod.runtime_path(self.app.root, self.app.session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{bad json", encoding="utf-8")
        self.assertIsNone(runtime_mod.read_runtime(self.app.root, self.app.session_id))

    def test_runtime_with_wrong_app_id_is_none(self):
        path = runtime_mod.runtime_path(self.app.root, self.app.session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "schema": runtime_mod.RUNTIME_SCHEMA,
                    "app_id": "app-20260101-other",
                    "pid": 10,
                    "token": "t",
                    "started_at": "2026-12-08T00:00:00+00:00",
                }
            ),
            encoding="utf-8",
        )
        self.assertIsNone(runtime_mod.read_runtime(self.app.root, self.app.session_id))

    def test_write_rejects_invalid_pid(self):
        with self.assertRaises(ValueError):
            runtime_mod.write_runtime(self.app.root, self.app.session_id, pid=0)

    def test_token_is_unique(self):
        first = runtime_mod.new_token()
        second = runtime_mod.new_token()
        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 32)
        self.assertNotIn(" ", first)

    def test_instance_state_running(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            runtime_mod.write_runtime(
                self.app.root, self.app.session_id, pid=process.pid, port=5000
            )
            state = runtime_mod.instance_state(self.app.root, self.app.session_id)
            self.assertTrue(state["running"])
            self.assertTrue(state["alive"])
            self.assertFalse(state["stale_runtime"])
            self.assertEqual(state["pid"], process.pid)
            self.assertEqual(state["port"], 5000)
        finally:
            process.kill()
            process.wait(timeout=10)

    def test_instance_state_stale_runtime(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait(timeout=30)
        runtime_mod.write_runtime(self.app.root, self.app.session_id, pid=process.pid)
        state = runtime_mod.instance_state(self.app.root, self.app.session_id)
        self.assertFalse(state["running"])
        self.assertTrue(state["stale_runtime"])
        self.assertFalse(state["alive"])

    def test_instance_state_without_runtime(self):
        state = runtime_mod.instance_state(self.app.root, self.app.session_id)
        self.assertFalse(state["running"])
        self.assertFalse(state["stale_runtime"])
        self.assertIsNone(state["pid"])


if __name__ == "__main__":
    unittest.main()
