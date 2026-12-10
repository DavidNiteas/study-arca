"""A2a 验收：`__src__` 工作树摘要（git / 非 git）与 trust.json。"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from study_arca.app import trust as trust_mod

GIT = shutil.which("git")


def run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


class TrustWorkspace:
    def __init__(self, *, git: bool):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.project = self.root / "project"
        self.session_id = "app-20261208-demo"
        self.session = self.project / self.session_id
        self.src = self.session / "__src__"
        self.src.mkdir(parents=True)
        if git:
            self.git_init()

    def git_init(self) -> None:
        run_git(self.project, "init", "-q")
        run_git(self.project, "config", "user.email", "t@example.com")
        run_git(self.project, "config", "user.name", "t")
        run_git(self.project, "config", "core.autocrlf", "false")

    def write(self, relative: str, text: str) -> Path:
        target = self.src / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        return target

    def git_add_all(self) -> None:
        run_git(self.project, "add", "-A")

    def digest(self):
        return trust_mod.src_digest(self.session, self.project)

    def paths(self, pairs) -> list[str]:
        return [path for path, _sha in pairs]

    def cleanup(self) -> None:
        self._tmp.cleanup()


class GitDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        if GIT is None:
            self.skipTest("git 不可用")
        self.ws = TrustWorkspace(git=True)
        self.addCleanup(self.ws.cleanup)

    def test_tracked_files_digest(self):
        self.ws.write("main.py", "print(1)\n")
        self.ws.write("lib/util.py", "x = 1\n")
        self.ws.git_add_all()
        digest, files = self.ws.digest()
        self.assertEqual(
            self.ws.paths(files), ["__src__/lib/util.py", "__src__/main.py"]
        )
        # 摘要 = 排序后的 path\0blob_sha 的 sha256
        expected = hashlib.sha256(
            "\n".join(f"{path}\0{sha}" for path, sha in files).encode("utf-8")
        ).hexdigest()
        self.assertEqual(digest, expected)

    def test_untracked_file_changes_digest(self):
        self.ws.write("main.py", "print(1)\n")
        self.ws.git_add_all()
        base, _ = self.ws.digest()
        self.ws.write("extra.py", "y = 2\n")
        added, files = self.ws.digest()
        self.assertNotEqual(added, base)
        self.assertIn("__src__/extra.py", self.ws.paths(files))

    def test_modified_file_changes_digest(self):
        self.ws.write("main.py", "print(1)\n")
        self.ws.git_add_all()
        base, _ = self.ws.digest()
        self.ws.write("main.py", "print(2)\n")
        changed, _ = self.ws.digest()
        self.assertNotEqual(changed, base)

    def test_blob_sha_matches_git_identity(self):
        payload = b"hello\n"
        expected = hashlib.sha1(b"blob " + str(len(payload)).encode() + b"\0" + payload)
        self.assertEqual(trust_mod.blob_sha(payload), expected.hexdigest())

    def test_gitignore_excludes_node_modules_and_dist(self):
        self.ws.write(".gitignore", "node_modules/\ndist/\n")
        self.ws.write("main.py", "print(1)\n")
        self.ws.git_add_all()
        base, base_files = self.ws.digest()
        self.ws.write("node_modules/pkg/index.js", "module.exports = 1\n")
        self.ws.write("dist/out.js", "console.log(1)\n")
        ignored, ignored_files = self.ws.digest()
        self.assertEqual(ignored, base)
        self.assertNotIn("__src__/node_modules/pkg/index.js", self.ws.paths(ignored_files))
        self.assertNotIn("__src__/dist/out.js", self.ws.paths(ignored_files))

    def test_untracked_not_ignored_still_counts(self):
        self.ws.write(".gitignore", "node_modules/\n")
        self.ws.write("main.py", "print(1)\n")
        self.ws.git_add_all()
        base, _ = self.ws.digest()
        self.ws.write("fresh.txt", "new\n")
        fresh, files = self.ws.digest()
        self.assertNotEqual(fresh, base)
        self.assertIn("__src__/fresh.txt", self.ws.paths(files))

    def test_missing_src_dir_is_empty_digest(self):
        shutil.rmtree(self.ws.src)
        digest, files = self.ws.digest()
        self.assertEqual(files, [])
        self.assertEqual(digest, hashlib.sha256(b"").hexdigest())


class FallbackDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = TrustWorkspace(git=False)
        self.addCleanup(self.ws.cleanup)

    def test_non_git_traversal_with_fixed_ignore_set(self):
        self.ws.write("main.py", "print(1)\n")
        self.ws.write("keep.js", "let a = 1;\n")
        self.ws.write("__pycache__/main.cpython-311.pyc", "bytecode")
        self.ws.write("top.pyc", "bytecode")
        self.ws.write("node_modules/pkg/index.js", "x")
        self.ws.write("dist/out.js", "x")
        self.ws.write("build/out.js", "x")
        self.ws.write("target/debug/app", "x")
        self.ws.write(".venv/lib/python/site.py", "x")
        digest, files = self.ws.digest()
        paths = self.ws.paths(files)
        self.assertEqual(paths, ["__src__/keep.js", "__src__/main.py"])
        self.assertEqual(
            digest,
            hashlib.sha256(
                "\n".join(f"{path}\0{sha}" for path, sha in files).encode("utf-8")
            ).hexdigest(),
        )

    def test_nested_vcs_directories_are_skipped(self):
        self.ws.write("main.py", "print(1)\n")
        self.ws.write(".git/config", "[core]\n")
        self.ws.write(".git/HEAD", "ref: refs/heads/main\n")
        self.ws.write(".hg/hgrc", "[ui]\n")
        self.ws.write(".svn/entries", "12\n")
        _digest, files = self.ws.digest()
        self.assertEqual(self.ws.paths(files), ["__src__/main.py"])

    def test_symlink_is_skipped(self):
        self.ws.write("main.py", "print(1)\n")
        self.ws.write("real.txt", "real\n")
        link = self.ws.src / "link.txt"
        try:
            os.symlink(self.ws.src / "real.txt", link)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境不能创建符号链接")
        _digest, files = self.ws.digest()
        self.assertNotIn("__src__/link.txt", self.ws.paths(files))
        self.assertIn("__src__/real.txt", self.ws.paths(files))


class TrustRecordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = TrustWorkspace(git=False)
        self.addCleanup(self.ws.cleanup)
        self.app_id = self.ws.session_id

    def test_confirm_writes_and_is_trusted(self):
        digest = "a" * 64
        record = trust_mod.confirm(self.ws.session, self.app_id, digest, confirmed_at="2026-12-08T00:00:00+00:00")
        self.assertEqual(record["schema"], trust_mod.TRUST_SCHEMA)
        self.assertEqual(record["digest"], digest)
        path = trust_mod.trust_path(self.ws.session, self.app_id)
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent.name, self.app_id)
        self.assertEqual(path.parent.parent.name, "__cache__")

        stored = trust_mod.read_trust(self.ws.session, self.app_id)
        self.assertEqual(stored, record)
        self.assertTrue(trust_mod.is_trusted(self.ws.session, self.app_id, digest))
        self.assertFalse(trust_mod.is_trusted(self.ws.session, self.app_id, "b" * 64))

    def test_write_then_read(self):
        trust_mod.write_trust(self.ws.session, self.app_id, "c" * 64, "2026-12-08T01:00:00+00:00")
        stored = trust_mod.read_trust(self.ws.session, self.app_id)
        self.assertIsNotNone(stored)
        self.assertEqual(stored["digest"], "c" * 64)
        self.assertEqual(stored["confirmed_at"], "2026-12-08T01:00:00+00:00")

    def test_missing_trust_is_none(self):
        self.assertIsNone(trust_mod.read_trust(self.ws.session, self.app_id))
        self.assertFalse(trust_mod.is_trusted(self.ws.session, self.app_id, "a" * 64))

    def test_corrupt_trust_is_none(self):
        path = trust_mod.trust_path(self.ws.session, self.app_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{bad json", encoding="utf-8")
        self.assertIsNone(trust_mod.read_trust(self.ws.session, self.app_id))

    def test_wrong_schema_is_none(self):
        path = trust_mod.trust_path(self.ws.session, self.app_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"schema": "other/1", "digest": "x"}', encoding="utf-8")
        self.assertIsNone(trust_mod.read_trust(self.ws.session, self.app_id))


if __name__ == "__main__":
    unittest.main()
