"""Program-root discovery and workspace creation tests."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from study_arca.cli import main
from study_arca.program import init_program
from study_arca.project import ProjectError, resolve_workspace_root


class ProgramRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_explicit_program_root(self):
        program = init_program(self.root / "program", "prog-demo", "Demo", git=False)
        selected = resolve_workspace_root(program=program)
        self.assertEqual(selected.path, (program / "nodes").resolve())
        self.assertEqual(selected.program, program.resolve())
        self.assertEqual(selected.source, "explicit-program")

    def test_environment_program_root(self):
        program = init_program(self.root / "program", "prog-demo", "Demo", git=False)
        with patch.dict(os.environ, {"SA_PROGRAM_ROOT": str(program)}, clear=False):
            selected = resolve_workspace_root(cwd=self.root)
        self.assertEqual(selected.source, "environment")
        self.assertEqual(selected.program, program.resolve())

    def test_ancestor_program_root(self):
        program = init_program(self.root / "program", "prog-demo", "Demo", git=False)
        nested = program / "nodes" / "scratch" / "deeper"
        nested.mkdir(parents=True)
        selected = resolve_workspace_root(cwd=nested)
        self.assertEqual(selected.source, "ancestor")
        self.assertEqual(selected.program, program.resolve())

    def test_missing_program_is_actionable(self):
        product = self.root / "product"
        product.mkdir()
        with patch("study_arca.project.REPO_ROOT", product), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ProjectError, "sa program init"):
                resolve_workspace_root(cwd=self.root)

    def test_explicit_root_is_a_low_level_escape_hatch(self):
        program = init_program(self.root / "program", "prog-demo", "Demo", git=False)
        root = self.root / "manual-nodes"
        with patch.dict(os.environ, {"SA_PROGRAM_ROOT": str(program)}, clear=False):
            selected = resolve_workspace_root(root=root, cwd=program)
        self.assertEqual(selected.path, root.resolve())
        self.assertIsNone(selected.program)
        self.assertEqual(selected.source, "explicit-root")

    def test_root_and_program_are_mutually_exclusive(self):
        program = init_program(self.root / "program", "prog-demo", "Demo", git=False)
        with self.assertRaisesRegex(ProjectError, "不能同时使用"):
            resolve_workspace_root(root=self.root / "nodes", program=program)

    def test_invalid_program_is_rejected(self):
        program = self.root / "program"
        program.mkdir()
        (program / "program.json").write_text('{"schema": "wrong"}\n', encoding="utf-8")
        with self.assertRaisesRegex(ProjectError, "schema"):
            resolve_workspace_root(program=program)

    def test_legacy_product_program_is_supported_with_warning(self):
        product = self.root / "product"
        program = init_program(product / "work-root", "work-root", "Legacy", git=False)
        with patch("study_arca.project.REPO_ROOT", product), patch.dict(os.environ, {}, clear=True):
            selected = resolve_workspace_root(cwd=self.root / "elsewhere")
        self.assertEqual(selected.program, program.resolve())
        self.assertEqual(selected.source, "legacy-product-program")
        self.assertIn("建议迁移", selected.warning)

    # `sa new` 的 CLI 语义已迁移（P2.1：转发到 `sa project new`），
    # 转发/弃用行为测试在 tests/test_arca_cli.py::LegacyEntryTests。


if __name__ == "__main__":
    unittest.main()
