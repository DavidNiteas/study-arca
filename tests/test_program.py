"""Behavioral tests for fact-free program repositories."""
import subprocess
import shutil
import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from study_arca.program import (
    _resolve_remote_url,
    attach_node,
    bundle_program,
    check_program,
    clone_program,
    init_program,
    program_index,
    program_status,
    set_distribution,
)
from study_arca.project import ProjectError, new_project


def _repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)


def _commit(path: Path, message: str = "update") -> None:
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=path, check=True)


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_program_attaches_workspace_and_builds_index(self):
        workspace = new_project("child", root=self.root, git=False, workflow="cycle")
        _repo(workspace)
        program = init_program(self.root / "program", "prog-main", "Main")
        self.assertTrue((program / "bin" / "program.ps1").is_file())
        self.assertTrue((program / "bin" / "program.sh").is_file())
        attached = attach_node(program, workspace)
        self.assertEqual(attached, program / "nodes" / workspace.name)
        self.assertFalse((program / "nodes" / ".gitkeep").exists())
        _commit(program)
        status = program_status(program)
        self.assertEqual(len(status["submodules"]), 1)
        self.assertEqual(status["submodules"][0]["path"], f"nodes/{workspace.name}")
        errors, warnings = check_program(program)
        self.assertFalse(errors)
        self.assertFalse(warnings)
        index = program_index(program)
        self.assertEqual(index["program"], "prog-main")
        self.assertEqual(len(index["nodes"]), 1)

    def test_cloneable_requires_remote_and_reachable_pin(self):
        workspace = new_project("child", root=self.root, git=False, workflow="cycle")
        _repo(workspace)
        program = init_program(self.root / "program", "prog-main", "Main")
        attach_node(program, workspace)
        _commit(program)
        with self.assertRaisesRegex(ProjectError, "origin"):
            set_distribution(program, "cloneable")
        remote = self.root / "program-remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=program, check=True)
        with mock.patch("study_arca.program._portable_remote_url", return_value=True):
            with self.assertRaisesRegex(ProjectError, "不可取得|不可访问"):
                set_distribution(program, "cloneable")
        subprocess.run(
            ["git", "push", str(remote), "HEAD:refs/heads/master"],
            cwd=program,
            check=True,
            capture_output=True,
        )
        with mock.patch("study_arca.program._portable_remote_url", return_value=True):
            meta = set_distribution(program, "cloneable")
        self.assertEqual(meta["distribution"], "cloneable")

        subprocess.run(
            ["git", "remote", "set-url", "origin", str(remote)],
            cwd=program,
            check=True,
        )
        with self.assertRaisesRegex(ProjectError, "可移植"):
            set_distribution(program, "cloneable")

    def test_clone_and_bundle_materialize_committed_tree(self):
        workspace = new_project("child", root=self.root, git=False, workflow="cycle")
        _repo(workspace)
        program = init_program(self.root / "program", "prog-main", "Main")
        attach_node(program, workspace)
        _commit(program)

        cloned = clone_program(str(program), self.root / "cloned", verify_cloneable=False)
        self.assertEqual(program_status(cloned)["id"], "prog-main")
        self.assertTrue((cloned / "nodes" / workspace.name / "project.json").is_file())

        archive = bundle_program(program, self.root / "program.zip")
        self.assertTrue(archive.is_file())
        self.assertGreater(archive.stat().st_size, 100)

    def test_attach_rejects_path_outside_nodes(self):
        workspace = new_project("child", root=self.root, git=False, workflow="cycle")
        _repo(workspace)
        program = init_program(self.root / "program", "prog-main", "Main")
        with self.assertRaisesRegex(ProjectError, "nodes"):
            attach_node(program, workspace, "outside/child")

    def test_existing_node_can_be_registered_without_recloning(self):
        workspace = new_project("child", root=self.root, git=False, workflow="cycle")
        _repo(workspace)
        program = init_program(self.root / "program", "prog-main", "Main")
        target = program / "nodes" / workspace.name
        shutil.move(str(workspace), target)
        attach_node(program, target)
        status = program_status(program)
        self.assertEqual(status["submodules"][0]["path"], f"nodes/{target.name}")

    def test_check_reports_orphan_gitlink(self):
        program = init_program(self.root / "program", "prog-main", "Main")
        _commit(program)
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=program,
            check=True,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        ).stdout.strip()
        subprocess.run(
            ["git", "update-index", "--add", "--cacheinfo", f"160000,{commit},nodes/orphan"],
            cwd=program,
            check=True,
        )
        errors, _ = check_program(program)
        self.assertTrue(any("gitlink" in error for error in errors))

    def test_relative_remote_url_resolves_against_program_origin(self):
        self.assertEqual(
            _resolve_remote_url(
                "https://example.com/group/program.git",
                "../child.git",
            ),
            "https://example.com/group/child.git",
        )
        self.assertEqual(
            _resolve_remote_url("git@example.com:group/program.git", "../child.git"),
            "git@example.com:group/child.git",
        )

    def test_child_dirty_warning_is_not_duplicated_as_root_dirty(self):
        workspace = new_project("child", root=self.root, git=False, workflow="cycle")
        _repo(workspace)
        program = init_program(self.root / "program", "prog-main", "Main")
        attach_node(program, workspace)
        _commit(program)
        (program / "nodes" / workspace.name / "dirty.txt").write_text("dirty", encoding="utf-8")
        status = program_status(program)
        self.assertFalse(status["working_tree_dirty"])
        errors, warnings = check_program(program)
        self.assertFalse(errors)
        self.assertEqual(sum("未提交修改" in message for message in warnings), 1)

    def test_bundle_rejects_symlink(self):
        program = init_program(self.root / "program", "prog-main", "Main")
        outside = self.root / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        link = program / "linked-secret"
        try:
            os.symlink(outside, link)
        except OSError as exc:
            self.skipTest(f"当前环境不支持创建符号链接：{exc}")
        subprocess.run(["git", "config", "core.symlinks", "true"], cwd=program, check=True)
        _commit(program)
        with self.assertRaisesRegex(ProjectError, "符号链接"):
            bundle_program(program, self.root / "program.zip")

    def test_duplicate_workspace_id_in_tree_is_rejected(self):
        first = new_project("first", root=self.root, git=False, workflow="cycle")
        second = new_project("second", root=self.root, git=False, workflow="cycle")
        first_meta = json.loads((first / "project.json").read_text(encoding="utf-8"))
        second_meta = json.loads((second / "project.json").read_text(encoding="utf-8"))
        second_meta["id"] = first_meta["id"]
        (second / "project.json").write_text(json.dumps(second_meta), encoding="utf-8")
        _repo(first)
        _repo(second)
        program = init_program(self.root / "program", "prog-main", "Main")
        attach_node(program, first, f"nodes/{first.name}")
        attach_node(program, second, "nodes/second")
        _commit(program)
        errors, _ = check_program(program)
        self.assertTrue(any("重复节点 ID" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
