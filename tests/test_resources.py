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

from study_arca.resources_io import resource_dir, resource_path

PRODUCT = Path(__file__).resolve().parents[1]
RESOURCES = PRODUCT / "src" / "study_arca" / "resources"

TEMPLATE_SUBDIRS = {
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

EXPECTED_TEMPLATE_FILES = 70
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
        # P8.3 批 2：docs 资源区随文档重建回归（6 篇 + README）
        names = sorted(child.name for child in self.root.iterdir() if child.is_dir())
        self.assertEqual(names, ["docs", "skills", "templates"])

    def test_docs_rebuilt_v1_narrative(self):
        docs_root = self.root.joinpath("docs")
        names = {child.name for child in docs_root.iterdir() if child.is_file()}
        self.assertEqual(
            names,
            {
                "README.md",
                "00-安装与起步.md",
                "01-核心概念.md",
                "02-项目布局.md",
                "03-工作流.md",
                "04-旧工作区导入.md",
                "05-blob分发.md",
            },
        )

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

    def test_docs_v1_no_legacy_narrative(self):
        # P8.3 批 2：重建后的 docs 为 zh/en 两个平面，无 legacy 子树
        docs_root = self.root.joinpath("docs")
        self.assertFalse((docs_root / "legacy").exists())
        self.assertTrue((docs_root / "en").exists())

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


if __name__ == "__main__":
    unittest.main()
