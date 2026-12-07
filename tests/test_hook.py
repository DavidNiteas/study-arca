"""M2-B · pre-commit hook 真 git 验证（Windows git-for-windows / sh 执行）。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from session_support import SessionWorkspaceTest


class HookTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.git = shutil.which("git")
        assert self.git, "测试需要 git"
        self.identity = ["-c", "user.name=hook-test", "-c", "user.email=hook-test@localhost"]

    # -- helpers -----------------------------------------------------------

    def _git(self, *args: str, env: dict | None = None, check: bool = False):
        return subprocess.run(
            [self.git, "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

    def _commit(self, message: str, env: dict | None = None):
        return self._git(*self.identity, "commit", "-q", "-m", message, env=env)

    def _reset(self) -> None:
        self._git("reset", "-q")

    def _write(self, relative: str, data: bytes) -> Path:
        path = self.project_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _stage(self, relative: str, *, force: bool = False) -> None:
        args = ["add"]
        if force:
            args.append("-f")
        args.append(relative)
        self._git(*args)

    # -- 安装 --------------------------------------------------------------

    def test_hook_files_installed_and_tracked(self):
        hooks = self.project_root / ".arca" / "hooks"
        runner = json.loads((hooks / "_runner.json").read_text(encoding="utf-8"))
        self.assertEqual(runner["schema"], "sa.hook-runner/1")
        self.assertEqual(runner["module"], "study_arca.hooks.pre_commit")
        self.assertTrue(Path(runner["python"]).is_file())
        self.assertTrue((hooks / "pre-commit").is_file())
        tracked = self._git("ls-files").stdout.splitlines()
        # 机制（pre-commit）进 git；本机安装记录（_runner.json）不进
        self.assertIn(".arca/hooks/pre-commit", tracked)
        self.assertNotIn(".arca/hooks/_runner.json", tracked)
        self.assertEqual(
            self._git(
                "check-ignore", "-q", ".arca/hooks/_runner.json"
            ).returncode,
            0,
        )
        self.assertEqual(
            self._git("config", "core.hooksPath").stdout.strip(), ".arca/hooks"
        )

    def test_existing_tracked_runner_is_untracked_on_ensure(self):
        from study_arca import version_control

        runner_rel = ".arca/hooks/_runner.json"
        self._git("add", "-f", runner_rel)
        result = self._commit("track runner by force", env=dict(os.environ, SA_SKIP_HOOKS="1"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(runner_rel, self._git("ls-files").stdout.splitlines())

        version_control.ensure_project_git(
            self.project_root, message="re-ensure untracks runner"
        )
        tracked = self._git("ls-files").stdout.splitlines()
        self.assertNotIn(runner_rel, tracked)
        self.assertTrue((self.project_root / runner_rel).is_file())
        self.assertEqual(self._git("check-ignore", "-q", runner_rel).returncode, 0)

    # -- 四类拒绝 ----------------------------------------------------------

    def test_blob_extension_is_rejected(self):
        self._write("manual.pdf", b"%PDF-1.7 hello")
        self._stage("manual.pdf")
        result = self._commit("add pdf")
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("二进制/blob", combined)
        self.assertIn("objects", combined)
        self._reset()

    def test_unregistered_large_text_is_rejected(self):
        self._write("huge.txt", b"x" * ((1 << 20) + 128))
        self._stage("huge.txt")
        result = self._commit("add huge text")
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("large-text", combined)
        self.assertIn("sa project large-text", combined)
        self._reset()

    def test_normal_text_commits(self):
        self._write("notes.md", "普通文本\n".encode("utf-8"))
        self._stage("notes.md")
        result = self._commit("add notes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_objects_path_is_rejected_even_forced(self):
        target = "__files__/objects/ab/cd/" + "a" * 64
        self._write(target, b"object-bytes")
        self._stage(target, force=True)
        result = self._commit("force add object")
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("__files__/objects/", combined)
        self.assertIn("永不进 git", combined)
        self._reset()

    def test_uppercase_objects_path_is_rejected_even_forced(self):
        # Windows 大小写不敏感：`__FILES__/Objects/...` 同样属于对象区
        target = "__FILES__/Objects/AB/CD/" + "c" * 64
        self._write(target, b"plain text\n")
        self._stage(target, force=True)
        result = self._commit("force add uppercase object")
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("__FILES__/Objects/", combined)
        self.assertIn("永不进 git", combined)
        self._reset()

    def test_skip_env_passes_and_writes_log(self):
        self._write("manual.pdf", b"%PDF-1.7 skip")
        self._stage("manual.pdf")
        env = dict(os.environ, SA_SKIP_HOOKS="1")
        result = self._commit("skip hook", env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        log = self.project_root / ".arca" / "logs" / "hook-skips.log"
        self.assertTrue(log.is_file())
        self.assertIn("SA_SKIP_HOOKS=1", log.read_text(encoding="utf-8"))

    # -- fail-closed / 无 PATH sa ------------------------------------------

    def test_caller_pythonpath_does_not_break_hook(self):
        # 调用方环境里残留 PYTHONPATH（Windows 用 ';'，误用 ':' 拼会毁掉包路径）
        self._write("notes.md", b"text\n")
        self._stage("notes.md")
        env = dict(os.environ, PYTHONPATH="src")
        result = self._commit("caller pythonpath", env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_crlf_large_text_registered_is_not_rejected_by_hook(self):
        from study_arca import large_text as LT

        payload = (b"x" * 80 + b"\r\n") * ((1 << 20) // 82 + 2)
        source = self._write("crlf-big.md", payload)
        LT.register(
            source,
            reason="M4 行尾一致性回归",
            project=self.project_root,
            sha256=__import__("hashlib").sha256(payload).hexdigest(),
            size=len(payload),
        )
        self._stage("crlf-big.md")
        self._stage(".arca/large-text.json")
        result = self._commit("crlf big text")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_interpreter_fails_closed(self):
        self._write("notes.md", b"text\n")
        self._stage("notes.md")
        runner_path = self.project_root / ".arca" / "hooks" / "_runner.json"
        original = runner_path.read_text(encoding="utf-8")
        runner = json.loads(original)
        runner["python"] = "C:/definitely-not-a-python/python.exe"
        runner_path.write_text(json.dumps(runner), encoding="utf-8")
        try:
            result = self._commit("should fail closed")
        finally:
            runner_path.write_text(original, encoding="utf-8")
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("解释器不可用", combined)
        self.assertIn("sa verify --install-hooks", combined)
        self._reset()

    def test_hook_works_without_sa_on_path(self):
        # 仅保留 git 自带 sh/sed 与 System32；venv Scripts（含 sa）不在 PATH。
        git_root = Path(self.git).resolve().parent.parent
        parts = [
            str(git_root / "cmd"),
            str(git_root / "mingw64" / "bin"),
            str(git_root / "usr" / "bin"),
            str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"),
        ]
        # 构建一个不含 venv Scripts 的最小环境
        env = dict(os.environ)
        env["PATH"] = ";".join(parts)
        env.setdefault("TEMP", os.environ.get("TEMP", str(self.root)))
        env.setdefault("TMP", env["TEMP"])
        self.assertNotIn("Scripts", env["PATH"])
        self._write("plain.md", b"plain text\n")
        self._stage("plain.md")
        result = self._commit("no sa on path", env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
