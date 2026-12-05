"""P5.1 包数据化：``src/study_arca/resources/`` 落位与读取路径验收。

验收点：

- ``importlib.resources.files("study_arca")`` 能枚举 templates/docs/skills（wheel 前置）；
- 中文名文档完整、按 UTF-8 可读；
- 源码里的模板定位全部指向包内 resources（仓根副本仅作过渡，不再被产品代码读取）；
- 仓根副本仍存在时，逐字节与 resources 相同（防复制遗漏）。
"""

from __future__ import annotations

import importlib
import unittest
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from study_arca.resources_io import resource_dir, resource_path, resource_text

PRODUCT = Path(__file__).resolve().parents[1]
RESOURCES = PRODUCT / "src" / "study_arca" / "resources"

TEMPLATE_SUBDIRS = {
    "archive",
    "builtin",
    "dialect",
    "output",
    "ppt",
    "program",
    "project",
    "report",
    "research",
    "synthesis",
}

EXPECTED_TEMPLATE_FILES = 78
EXPECTED_DOC_FILES = 47
EXPECTED_SKILLS = {
    "interactive-writing",
    "material-mount",
    "minutes-thread",
    "presentation-design",
    "research-cycle",
    "survey-log",
    "workspace-system",
}


def _walk(node: Traversable) -> list[tuple[str, bytes]]:
    """递归枚举 Traversable，返回 ``(posix_relpath, bytes)``。"""

    items: list[tuple[str, bytes]] = []

    def visit(current: Traversable, prefix: str) -> None:
        for child in sorted(current.iterdir(), key=lambda item: item.name):
            rel = f"{prefix}/{child.name}" if prefix else child.name
            if child.is_dir():
                visit(child, rel)
            else:
                items.append((rel, child.read_bytes()))

    visit(node, "")
    return items


class PackageResourcesTests(unittest.TestCase):
    def setUp(self):
        self.root = files("study_arca").joinpath("resources")

    def test_resources_root_has_three_data_areas(self):
        names = sorted(child.name for child in self.root.iterdir() if child.is_dir())
        self.assertEqual(names, ["docs", "skills", "templates"])

    def test_templates_complete(self):
        template_root = self.root.joinpath("templates")
        subdirs = {child.name for child in template_root.iterdir() if child.is_dir()}
        self.assertEqual(subdirs, TEMPLATE_SUBDIRS)
        entries = _walk(template_root)
        self.assertEqual(len(entries), EXPECTED_TEMPLATE_FILES)
        # 中文名与关键内置模板都在
        rels = {rel for rel, _ in entries}
        self.assertIn("builtin/stp-task-survey-material.1.json", rels)
        self.assertIn("project/analysis/findings/结论草案.md", rels)
        self.assertIn("dialect/dialect.json", rels)

    def test_docs_complete_with_chinese_names(self):
        docs_root = self.root.joinpath("docs")
        entries = _walk(docs_root)
        self.assertEqual(len(entries), EXPECTED_DOC_FILES)
        rels = {rel for rel, _ in entries}
        self.assertIn("00-使用指南.md", rels)
        self.assertIn("en/README.md", rels)
        self.assertIn("presentation/README.md", rels)
        self.assertIn("legacy/01-调研治理.md", rels)
        text = resource_text("docs", "00-使用指南.md")
        self.assertIn("Study Arca", text)

    def test_skills_complete(self):
        skill_root = self.root.joinpath("skills")
        names = {child.name for child in skill_root.iterdir() if child.is_dir()}
        self.assertEqual(names, EXPECTED_SKILLS)
        for name in ("interactive-writing", "survey-log"):
            self.assertTrue(skill_root.joinpath(name, "skill-index.json").is_file())


class ProductCodeReadsResourcesTests(unittest.TestCase):
    def test_project_template_points_into_resources(self):
        from study_arca import project

        self.assertEqual(Path(project.PROJECT_TEMPLATE), resource_path("templates", "project"))
        self.assertTrue(Path(project.PROJECT_TEMPLATE).is_dir())

    def test_program_bin_comes_from_resources(self):
        self.assertEqual(
            resource_dir("templates", "program", "bin"),
            resource_path("templates", "program", "bin"),
        )
        self.assertTrue((resource_path("templates", "program", "bin") / "program.sh").is_file())

    def test_dialect_template_comes_from_resources(self):
        self.assertTrue((resource_dir("templates", "dialect") / "dialect.json").is_file())

    def test_migrate_builtin_dir_prefers_resources(self):
        apply_mod = importlib.import_module("study_arca.migrate.apply")
        self.assertEqual(apply_mod._builtin_dir(), resource_path("templates", "builtin"))


class RepoRootCopyTests(unittest.TestCase):
    """仓根副本（过渡期）与 resources 逐字节一致；根目录删除后自动跳过。"""

    def _compare(self, source: Path, target: Path) -> None:
        if not source.is_dir():
            self.skipTest(f"仓根副本已移除：{source}")
        source_files = {
            path.relative_to(source).as_posix(): path.read_bytes()
            for path in sorted(source.rglob("*"))
            if path.is_file()
        }
        target_files = {
            path.relative_to(target).as_posix(): path.read_bytes()
            for path in sorted(target.rglob("*"))
            if path.is_file()
        }
        self.assertEqual(source_files, target_files)

    def test_templates_copy_matches(self):
        self._compare(PRODUCT / "templates", RESOURCES / "templates")

    def test_docs_copy_matches(self):
        self._compare(PRODUCT / "docs", RESOURCES / "docs")

    def test_agent_skills_copy_matches(self):
        for name in ("presentation-design", "research-cycle", "workspace-system"):
            with self.subTest(skill=name):
                self._compare(
                    PRODUCT / ".agents" / "skills" / name, RESOURCES / "skills" / name
                )


if __name__ == "__main__":
    unittest.main()
