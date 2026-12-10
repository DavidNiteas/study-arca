"""A2b 验收：启动器脚本（`__cache__/<app_id>/launch.cmd|sh`）。

口径：正文严格「一行 `sa app run <session_id> --force`」（sh 另带 `#!/bin/sh` 行；
`--force` 只接管崩溃留下的陈旧 runtime，活实例仍被单实例门拒绝）；落 `__cache__` 内；
目录链/文件叶子的重解析点（symlink/junction/硬链接）一律拒绝且不触碰外部目标。
"""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from app_support import AppSession

from study_arca.app import contract as contract_mod
from study_arca.app import launcher as launcher_mod


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.app = AppSession()
        self.addCleanup(self.app.cleanup)
        self.contract = contract_mod.load_contract(self.app.root)

    def test_cmd_is_exactly_one_line(self):
        report = launcher_mod.write_launcher(self.contract, self.app.root)
        cmd = Path(report["cmd"])
        self.assertEqual(cmd.parent.name, self.app.session_id)
        self.assertEqual(cmd.parent.parent.name, "__cache__")
        text = cmd.read_text(encoding="utf-8")
        self.assertEqual(text, f"sa app run {self.app.session_id} --force\n")
        lines = text.splitlines()
        self.assertEqual(lines, [f"sa app run {self.app.session_id} --force"])
        self.assertEqual(report["script"], f"sa app run {self.app.session_id} --force")
        self.assertTrue(report["script"].endswith(" --force"), "启动器需自愈崩溃后的陈旧 runtime")

    def test_sh_is_shebang_plus_one_line(self):
        report = launcher_mod.write_launcher(self.contract, self.app.root)
        sh = Path(report["sh"])
        lines = sh.read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            lines, ["#!/bin/sh", f"sa app run {self.app.session_id} --force"]
        )
        self.assertFalse(lines[0].startswith("sa app run"))

    def test_launcher_write_is_idempotent(self):
        first = launcher_mod.write_launcher(self.contract, self.app.root)
        second = launcher_mod.write_launcher(self.contract, self.app.root)
        self.assertEqual(first["files"], second["files"])
        self.assertEqual(
            Path(second["cmd"]).read_text(encoding="utf-8"),
            f"sa app run {self.app.session_id} --force\n",
        )

    def _symlink_dir(self, target: Path, link: Path) -> bool:
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
        return True

    def test_reparse_cache_dir_is_rejected(self):
        outside = self.app.root.parent / "outside"
        outside.mkdir()
        cache_parent = self.app.root / "__cache__"
        cache_parent.mkdir()
        link = cache_parent / self.app.session_id
        if not self._symlink_dir(outside, link):
            self.skipTest("当前环境不能创建目录符号链接")
        with self.assertRaises(launcher_mod.AppLauncherError):
            launcher_mod.write_launcher(self.contract, self.app.root)
        self.assertFalse((outside / launcher_mod.LAUNCH_CMD_NAME).exists())

    def test_reparse_leaf_is_rejected(self):
        cache = self.app.cache
        cache.mkdir(parents=True)
        outside = self.app.root.parent / "outside.cmd"
        outside.write_text("pwned\n", encoding="utf-8")
        target = cache / launcher_mod.LAUNCH_CMD_NAME
        try:
            os.symlink(outside, target)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不能创建符号链接")
        with self.assertRaises(launcher_mod.AppLauncherError):
            launcher_mod.write_launcher(self.contract, self.app.root)
        self.assertEqual(outside.read_text(encoding="utf-8"), "pwned\n")

    @unittest.skipUnless(os.name == "nt", "junction 仅 Windows")
    def test_junction_cache_dir_is_rejected(self):
        outside = self.app.root.parent / "outside-junction"
        outside.mkdir()
        cache_parent = self.app.root / "__cache__"
        cache_parent.mkdir()
        link = cache_parent / self.app.session_id
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        if completed.returncode != 0:
            self.skipTest(f"当前环境不能创建 junction：{completed.stderr.strip()}")
        with self.assertRaises(launcher_mod.AppLauncherError):
            launcher_mod.write_launcher(self.contract, self.app.root)
        self.assertFalse((outside / launcher_mod.LAUNCH_CMD_NAME).exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_hardlink_leaf_is_rejected(self):
        cache = self.app.cache
        cache.mkdir(parents=True)
        outside = self.app.root.parent / "outside-hard.cmd"
        outside.write_text("pwned\n", encoding="utf-8")
        target = cache / launcher_mod.LAUNCH_CMD_NAME
        try:
            os.link(outside, target)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("当前环境不能创建硬链接")
        with self.assertRaises(launcher_mod.AppLauncherError):
            launcher_mod.write_launcher(self.contract, self.app.root)
        self.assertEqual(outside.read_text(encoding="utf-8"), "pwned\n")


if __name__ == "__main__":
    unittest.main()
