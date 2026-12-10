"""A3 验收：`sa app build`（执行 build.command、产物校验、--clean、能力/信任门）。

退出码口径沿用 A2b：0 成功 / 1 执行或产物失败 / 2 契约非法或无 capability /
3 信任门。构建只写 `__cache__/<app_id>/`。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from app_support import BUILD_SCRIPT, BUILD_SCRIPT_EMPTY, BUILD_SCRIPT_FAIL, AppSession

from study_arca.app import build as build_mod
from study_arca.app import runtime as runtime_mod
from study_arca.app import trust as trust_mod
from study_arca.app.contract import (
    AppContract,
    ArtifactSpec,
    BuildSpec,
    EntrySpec,
)
from study_arca.cli import main


def make_junction(link: Path, target: Path) -> bool:
    """目录符号链接 / junction（环境不支持时返回 False，由测试 skip）。"""

    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        return completed.returncode == 0
    return False


class BuildTestCase(unittest.TestCase):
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

    def prepare(
        self,
        *,
        script: str = BUILD_SCRIPT,
        capabilities=("build", "publish"),
        artifacts=None,
        build_command=None,
    ):
        self.app.write_src("build.py", script)
        if artifacts is None:
            artifacts = [
                {
                    "path": "dist/app.svg",
                    "publish": True,
                    "media_type": "image/svg+xml",
                    "publish_as": "app.svg",
                },
                {
                    "path": "dist/report.md",
                    "publish": True,
                    "media_type": "text/markdown",
                    "publish_as": "report.md",
                },
            ]
        kwargs = {"capabilities": list(capabilities), "artifacts": artifacts}
        if "build" in capabilities:
            kwargs["build"] = {
                "command": build_command or [sys.executable, "build.py"]
            }
        self.app.write_contract(**kwargs)

    def by_path(self, receipt: dict) -> dict:
        return {item["path"]: item for item in receipt["artifacts"]}


class BuildSuccessTests(BuildTestCase):
    def test_build_lands_artifacts_and_receipt_hashes(self):
        self.prepare()
        code, out, _err = self.run_cli(self.app_argv("build", "--allow-exec", "--json"))
        self.assertEqual(code, 0)
        receipt = self.single_json(out)
        self.assertEqual(receipt["command"], "app build")
        self.assertEqual(receipt["status"], "ok")
        self.assertEqual(receipt["exit_code"], 0)
        self.assertEqual(receipt["app_id"], self.app.session_id)
        self.assertGreaterEqual(receipt["duration_ms"], 0)
        self.assertEqual(Path(receipt["cache_dir"]), self.app.cache)

        svg = self.app.cache / "dist" / "app.svg"
        md = self.app.cache / "dist" / "report.md"
        self.assertTrue(svg.is_file())
        self.assertTrue(md.is_file())
        artifacts = self.by_path(receipt)
        expected_svg = hashlib.sha256(svg.read_bytes()).hexdigest()
        self.assertEqual(artifacts["dist/app.svg"]["sha256"], expected_svg)
        self.assertEqual(artifacts["dist/app.svg"]["size"], svg.stat().st_size)
        self.assertTrue(artifacts["dist/app.svg"]["exists"])
        self.assertTrue(artifacts["dist/report.md"]["exists"])

    def test_build_records_trust(self):
        self.prepare()
        self.assertIsNone(trust_mod.read_trust(self.app.root, self.app.session_id))
        self.assertEqual(
            self.run_cli(self.app_argv("build", "--allow-exec"))[0], 0
        )
        record = trust_mod.read_trust(self.app.root, self.app.session_id)
        self.assertIsNotNone(record)
        self.assertEqual(len(record["digest"]), 64)


class BuildFailureTests(BuildTestCase):
    def test_nonzero_command_is_exit_1(self):
        self.prepare(script=BUILD_SCRIPT_FAIL)
        with patch.dict(os.environ, {"SA_TEST_EXIT": "3"}):
            code, out, _err = self.run_cli(
                self.app_argv("build", "--allow-exec", "--json")
            )
        self.assertEqual(code, 1)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "fail")
        self.assertEqual(receipt["exit_code"], 3)

    def test_missing_artifact_is_exit_1(self):
        self.prepare(script=BUILD_SCRIPT_EMPTY)
        code, out, _err = self.run_cli(self.app_argv("build", "--allow-exec", "--json"))
        self.assertEqual(code, 1)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "fail")
        self.assertEqual(receipt["exit_code"], 0)
        self.assertTrue(receipt["errors"])
        for item in receipt["artifacts"]:
            self.assertFalse(item["exists"])
            self.assertIsNone(item["sha256"])

    def test_missing_toolchain_is_exit_1(self):
        self.prepare(build_command=["definitely-not-a-real-build-tool-xyz"])
        code, out, err = self.run_cli(
            self.app_argv("build", "--allow-exec", "--json")
        )
        self.assertEqual(code, 1)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "fail")
        self.assertIsNone(receipt["exit_code"])
        self.assertIn("不管理工具链", receipt["errors"][0])

    @unittest.skipUnless(os.name == "nt" or os.name == "posix", "需要符号链接支持")
    def test_artifact_symlink_escape_is_exit_1_and_outside_untouched(self):
        outside = self.app.root.parent / "outside-dist"
        outside.mkdir()
        payload = b"<svg>outside</svg>\n"
        (outside / "app.svg").write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()

        self.prepare(
            script=(
                "import os, sys\n"
                "from pathlib import Path\n"
                'cache = Path(os.environ["SA_APP_CACHE"])\n'
                'outside = Path(os.environ["SA_TEST_OUTSIDE"])\n'
                "try:\n"
                '    os.symlink(outside, cache / "dist", target_is_directory=True)\n'
                "except OSError as exc:\n"
                '    print("no-symlink", exc)\n'
                "    sys.exit(4)\n"
            )
        )
        with patch.dict(os.environ, {"SA_TEST_OUTSIDE": str(outside)}):
            code, out, _err = self.run_cli(
                self.app_argv("build", "--allow-exec", "--json")
            )
        self.assertEqual(code, 1)
        receipt = self.single_json(out)
        if receipt["exit_code"] == 4:
            self.skipTest("当前环境不能创建目录符号链接")
        self.assertEqual(receipt["status"], "fail")
        svg = self.by_path(receipt)["dist/app.svg"]
        self.assertFalse(svg["exists"])
        self.assertIn("逃逸", svg["error"])
        # 外部字节未被读改/改写
        self.assertEqual(
            hashlib.sha256((outside / "app.svg").read_bytes()).hexdigest(), digest
        )

    @unittest.skipUnless(os.name == "nt" or os.name == "posix", "需要符号链接支持")
    def test_preexisting_product_junction_is_refused_before_exec(self):
        outside = self.app.root.parent / "outside-pre"
        outside.mkdir()
        payload = b"<svg>outside</svg>\n"
        (outside / "app.svg").write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()

        self.prepare(script=BUILD_SCRIPT_EMPTY)
        self.app.cache.mkdir(parents=True, exist_ok=True)
        if not make_junction(self.app.cache / "dist", outside):
            self.skipTest("当前环境不能创建目录符号链接/junction")

        code, out, err = self.run_cli(self.app_argv("build", "--allow-exec", "--json"))
        self.assertEqual(code, 1)
        self.assertEqual(out, "", "构建前守卫拒绝时不产出构建回执")
        self.assertIn("逃出缓存目录", err)
        self.assertEqual(
            hashlib.sha256((outside / "app.svg").read_bytes()).hexdigest(), digest
        )


class BuildCleanTests(BuildTestCase):
    def test_clean_clears_products_and_run_log_but_keeps_trust_and_runtime(self):
        self.prepare()
        self.assertEqual(self.run_cli(self.app_argv("build", "--allow-exec"))[0], 0)
        trust_before = trust_mod.read_trust(self.app.root, self.app.session_id)
        record = runtime_mod.write_runtime(
            self.app.root, self.app.session_id, pid=os.getpid()
        )

        cache = self.app.cache
        (cache / "run.log").write_text("old log\n", encoding="utf-8")
        (cache / "app-state.json").write_text("{}\n", encoding="utf-8")

        code, out, _err = self.run_cli(
            self.app_argv("build", "--clean", "--json")
        )
        self.assertEqual(code, 0)
        receipt = self.single_json(out)
        self.assertTrue(receipt["cleaned"])
        self.assertIn("dist/app.svg", receipt["cleaned"])
        self.assertIn("run.log", receipt["cleaned"])
        self.assertEqual(receipt["status"], "ok")

        # trust / runtime 保留且内容不变
        trust_after = trust_mod.read_trust(self.app.root, self.app.session_id)
        self.assertEqual(trust_after["digest"], trust_before["digest"])
        runtime_after = runtime_mod.read_runtime(self.app.root, self.app.session_id)
        self.assertEqual(runtime_after.pid, record.pid)
        # 构建产物重新生成；run.log 被清掉，非构建产物（app 自留状态）保留
        self.assertTrue((cache / "dist" / "app.svg").is_file())
        self.assertFalse((cache / "run.log").exists())
        self.assertTrue((cache / "app-state.json").is_file())

    def test_clean_refuses_product_path_through_junction(self):
        self.prepare()
        self.assertEqual(self.run_cli(self.app_argv("build", "--allow-exec"))[0], 0)
        outside = self.app.root.parent / "outside-clean"
        outside.mkdir()
        (outside / "keep.txt").write_text("do not delete\n", encoding="utf-8")
        shutil.rmtree(self.app.cache / "dist")
        if not make_junction(self.app.cache / "dist", outside):
            self.skipTest("当前环境不能创建目录符号链接/junction")

        code, _out, err = self.run_cli(self.app_argv("build", "--clean", "--json"))
        self.assertEqual(code, 1)
        self.assertIn("逃出缓存目录", err)
        # 外部目录内容不被 --clean 穿透删除
        self.assertEqual((outside / "keep.txt").read_text(encoding="utf-8"), "do not delete\n")


class BuildGateTests(BuildTestCase):
    def test_missing_capability_is_exit_2(self):
        self.prepare(capabilities=())
        code, out, _err = self.run_cli(
            self.app_argv("build", "--allow-exec", "--json")
        )
        self.assertEqual(code, 2)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["reason"], "capability_missing")

    def test_trust_gate_is_exit_3(self):
        self.prepare()
        code, _out, err = self.run_cli(self.app_argv("build"))
        self.assertEqual(code, 3)
        self.assertIn("--allow-exec", err)
        self.assertIsNone(trust_mod.read_trust(self.app.root, self.app.session_id))
        self.assertFalse(self.app.cache.exists())

    def test_invalid_contract_is_exit_2(self):
        self.app.contract_path.write_text('{"schema": "sa.app/9"}', encoding="utf-8")
        code, _out, _err = self.run_cli(self.app_argv("build", "--allow-exec"))
        self.assertEqual(code, 2)

    def test_junction_cache_refused_before_trust_write(self):
        self.prepare()
        outside = self.app.root.parent / "outside-cache"
        outside.mkdir()
        if not make_junction(self.app.root / "__cache__", outside):
            self.skipTest("当前环境不能创建目录符号链接/junction")

        code, out, err = self.run_cli(
            self.app_argv("build", "--allow-exec", "--json")
        )
        self.assertEqual(code, 1)
        receipt = self.single_json(out)
        self.assertEqual(receipt["reason"], "reparse_point")
        self.assertIn("重解析点", err)
        # trust.json 不得写穿到外部目标（P3-1）
        self.assertEqual(list(outside.iterdir()), [])


class CleanContainmentTests(BuildTestCase):
    """P2：库层直调 `clean_cache` 也必须做包含性校验（不能靠契约层 `..` 拦截）。"""

    def _contract(self, path: str) -> AppContract:
        return AppContract(
            app_id=self.app.session_id,
            capabilities=("build",),
            entry=EntrySpec(kind="python", command=(sys.executable, "main.py"), cwd="."),
            build=BuildSpec(command=(sys.executable, "build.py")),
            artifacts=(
                ArtifactSpec(
                    path=path, publish=False, media_type=None, publish_as=None
                ),
            ),
            write_scope="cache-only",
        )

    def test_parent_escape_is_refused_and_outside_kept(self):
        outside = self.app.root / "outside.txt"
        outside.write_text("keep me\n", encoding="utf-8")
        self.app.cache.mkdir(parents=True)
        with self.assertRaises(build_mod.AppBuildError):
            build_mod.clean_cache(self._contract("../../outside.txt"), self.app.cache)
        self.assertTrue(outside.is_file(), "缓存外文件不得被清理")

    def test_project_escape_is_refused_and_outside_kept(self):
        outside = self.app.root.parent / "outer.txt"
        outside.write_text("keep me too\n", encoding="utf-8")
        self.app.cache.mkdir(parents=True)
        with self.assertRaises(build_mod.AppBuildError):
            build_mod.clean_cache(self._contract("../../../outer.txt"), self.app.cache)
        self.assertTrue(outside.is_file())

    def test_cache_root_via_dotdot_is_refused_and_cache_kept(self):
        """P3-1′：`dist/..` 字符串上 ≠ 缓存根，resolve() 后恰是缓存根 → 整体拒绝。"""

        cache = self.app.cache
        (cache / "dist").mkdir(parents=True)
        (cache / "dist" / "app.svg").write_text("<svg/>\n", encoding="utf-8")
        trust_mod.write_trust(self.app.root, self.app.session_id, "0" * 64)
        with self.assertRaises(build_mod.AppBuildError) as ctx:
            build_mod.clean_cache(self._contract("dist/.."), cache)
        self.assertIn("拒绝清空整个缓存", str(ctx.exception))
        # 缓存内容分毫未动：trust.json、产物、目录全在
        self.assertTrue((cache / "trust.json").is_file(), "trust.json 不得被清掉")
        self.assertTrue((cache / "dist" / "app.svg").is_file())
        self.assertTrue((cache / "dist").is_dir())

    def test_normal_path_still_cleaned_within_cache(self):
        cache = self.app.cache
        (cache / "dist").mkdir(parents=True)
        (cache / "dist" / "app.svg").write_text("<svg/>\n", encoding="utf-8")
        trust_mod.write_trust(self.app.root, self.app.session_id, "0" * 64)
        removed = build_mod.clean_cache(self._contract("dist/app.svg"), cache)
        self.assertIn("dist/app.svg", removed)
        self.assertFalse((cache / "dist" / "app.svg").exists())
        self.assertTrue((cache / "trust.json").is_file(), "trust.json 不在清理范围")


if __name__ == "__main__":
    unittest.main()
