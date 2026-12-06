"""session-like 模板与两级注册表测试（P2.2 任务③）。

护栏：
- 模板 schema 与 §5.1 草案对齐（含本批新增的可选字段）；
- 骨架缺失/骨架部分 required=false → **注册即拒**；
- 两级查找近优先（项目级遮蔽 arca 级同名 id），版本取最高、可显式钉版本；
- 同 id 多版本共存，文件名 `<id>.<version>.json` 可互推；
- 注册 = 写对目录；重复注册需 `--force`。
"""

from __future__ import annotations

import json
import unittest

from narrative_support import narrative_template
from session_support import SessionWorkspaceTest, section, template_data

from study_arca.session import registry as registry_mod
from study_arca.session import template as template_mod
from study_arca.session.errors import TemplateError


class TemplateParseTests(unittest.TestCase):
    """模板文档 → 值对象（纯解析，不碰文件系统）。"""
    def test_draft_example_from_research_doc_parses(self):
        """research/p2-session-design.md §5.1 草案形态可直接解析。"""

        data = {
            "schema": "arca.session-template/1",
            "id": "stl-investigation",
            "name": "调研会话",
            "description": "围绕一个信息需求的系统调研流程",
            "sections": [
                {"part": "abstract", "required": True, "page_policy": "inline"},
                {"part": "body", "required": True, "page_policy": "inline"},
                {"part": "body.goal", "required": True, "page_policy": "inline"},
                {
                    "part": "body.progress",
                    "required": True,
                    "page_policy": "sub-pages",
                    "sub_template": "stl-investigation-round",
                },
                {"part": "body.conclusions", "required": True, "page_policy": "own-page"},
                {"part": "archive", "required": False, "page_policy": "own-page", "versioned": True},
            ],
            "allowed_child_templates": ["stl-investigation-round", "stl-conversation"],
            "constraints": ["evidence.required", "citation.format:[^st-]"],
            "version": "1",
        }
        template = template_mod.parse_template(data)
        self.assertEqual(template.template_id, "stl-investigation")
        self.assertEqual(template.version, "1")
        self.assertEqual(
            [item.part for item in template.sections],
            ["abstract", "body", "body.goal", "body.progress", "body.conclusions", "archive"],
        )
        self.assertEqual(template.allowed_child_templates, ("stl-investigation-round", "stl-conversation"))
        self.assertEqual(template.constraints, ("evidence.required", "citation.format:[^st-]"))
        self.assertTrue(template.section("archive").versioned)
        self.assertFalse(template.section("body.goal").versioned)

    def test_narrative_template_rejects_features_and_tag(self):
        """P3-1：features/tag 是 session 层机制——section 性质由持有拓扑决定（A19 §2.10.5）。"""

        for extra in ({"tag": "topic"}, {"features": ["ftl-survey@1"]}):
            with self.subTest(extra=extra):
                data = narrative_template("section")
                data.update(extra)
                with self.assertRaises(TemplateError) as ctx:
                    template_mod.parse_template(data)
                self.assertIn("session 层机制", str(ctx.exception))

    def test_skeleton_must_be_complete(self):
        for missing in ("abstract", "body"):
            with self.subTest(missing=missing):
                sections = [
                    item
                    for item in template_data()["sections"]
                    if item["part"] != missing
                ]
                with self.assertRaises(TemplateError) as ctx:
                    template_mod.parse_template(template_data(sections=sections))
                self.assertIn("骨架", str(ctx.exception))

    def test_skeleton_sections_must_be_required(self):
        sections = template_data()["sections"]
        sections[0] = dict(sections[0], required=False)
        with self.assertRaises(TemplateError):
            template_mod.parse_template(template_data(sections=sections))

    def test_template_may_extend_with_extra_sections(self):
        sections = template_data()["sections"] + [
            section("body.method", "inline", title="方法"),
            section("extra.risk", "own-page"),
        ]
        template = template_mod.parse_template(template_data(sections=sections))
        self.assertEqual(template.section("body.method").display_title, "方法")
        self.assertEqual(template.section("extra.risk").page_policy, "own-page")

    def test_duplicate_part_rejected(self):
        sections = template_data()["sections"] + [section("body.goal", "own-page")]
        with self.assertRaises(TemplateError):
            template_mod.parse_template(template_data(sections=sections))

    def test_page_policy_vocabulary(self):
        sections = template_data()["sections"]
        sections[1] = dict(sections[1], page_policy="subpage")
        with self.assertRaises(TemplateError):
            template_mod.parse_template(template_data(sections=sections))

    def test_sub_template_only_on_sub_pages(self):
        sections = template_data()["sections"]
        sections[1] = dict(sections[1], sub_template="stl-round")
        with self.assertRaises(TemplateError):
            template_mod.parse_template(template_data(sections=sections))
        sections = [
            section("abstract", "inline"),
            section("body", "inline"),
            section("body.goal", "inline"),
            section("body.progress", "sub-pages", sub_template="stl-round"),
        ]
        template = template_mod.parse_template(template_data(sections=sections))
        self.assertEqual(template.section("body.progress").sub_template, "stl-round")

    def test_unknown_fields_rejected(self):
        data = template_data()
        data["kind"] = "research"
        with self.assertRaises(TemplateError):
            template_mod.parse_template(data)
        data = template_data()
        data["sections"][0]["style"] = "compact"
        with self.assertRaises(TemplateError):
            template_mod.parse_template(data)

    def test_id_and_version_shapes(self):
        for bad in ("demo", "stl-", "stl-Abc", "STL-x"):
            with self.subTest(bad=bad):
                with self.assertRaises(TemplateError):
                    template_mod.parse_template(template_data(bad))
        for bad in ("", "v 1", "1/2"):
            with self.subTest(bad=bad):
                with self.assertRaises(TemplateError):
                    template_mod.parse_template(template_data(version=bad))

    def test_roundtrip_to_dict(self):
        template = template_mod.parse_template(template_data())
        again = template_mod.parse_template(template.to_dict())
        self.assertEqual(again, template)

    def test_version_ordering_and_latest(self):
        self.assertEqual(template_mod.latest_version(["1", "2", "10"]), "10")
        self.assertEqual(template_mod.latest_version(["1.1", "1.2", "1.10"]), "1.10")
        self.assertLess(template_mod.version_key("1"), template_mod.version_key("2"))
        self.assertLess(template_mod.version_key("1.9"), template_mod.version_key("1.10"))

    def test_filename_roundtrip(self):
        self.assertEqual(template_mod.filename_for("stl-demo", "1"), "stl-demo.1.json")
        self.assertEqual(template_mod.filename_for("stl-demo", "1.2"), "stl-demo.1.2.json")
        self.assertEqual(template_mod.parse_filename("stl-demo.1.2.json"), ("stl-demo", "1.2"))
        self.assertIsNone(template_mod.parse_filename("stl-demo.json"))
        self.assertIsNone(template_mod.parse_filename("notes.txt"))
        self.assertIsNone(template_mod.parse_filename("demo.1.json"))


class ReservedDirnameTests(unittest.TestCase):
    """P1-1 终修：需要物理目录的部分，末段名不得撞底座保留名（注册即拒）。"""

    def _with_section(self, part: str, policy: str) -> dict:
        sections = template_data()["sections"] + [section(part, policy)]
        return template_data(sections=sections)

    def test_own_page_part_with_reserved_dirname_is_rejected(self):
        with self.assertRaises(TemplateError) as ctx:
            template_mod.parse_template(self._with_section("extra.files", "own-page"))
        message = str(ctx.exception)
        self.assertIn("保留名", message)
        self.assertIn("files", message)

    def test_sub_pages_part_with_reserved_dirname_is_rejected(self):
        with self.assertRaises(TemplateError) as ctx:
            template_mod.parse_template(self._with_section("extra.files", "sub-pages"))
        self.assertIn("保留名", str(ctx.exception))

    def test_inline_part_with_reserved_dirname_is_allowed(self):
        # inline 不生成独立目录，保留名约束不适用
        template = template_mod.parse_template(self._with_section("extra.files", "inline"))
        self.assertEqual(template.section("extra.files").page_policy, "inline")

    def test_dotted_segment_takes_last_segment_only(self):
        # 目录基名取末段：`extra.page.json` → `json`（不撞底座页级产物，放行）
        self.assertEqual(template_mod.part_dirname("extra.page.json"), "json")
        template = template_mod.parse_template(self._with_section("extra.page.json", "own-page"))
        self.assertEqual(template.section("extra.page.json").page_policy, "own-page")

    def test_reserved_entry_names_cover_layout_constants(self):
        """漂移护栏：保留名集合必须覆盖承载层 layout 的页级条目常量。"""

        from arca_wiki.adapters.filesystem import layout as wiki_layout

        required = {
            wiki_layout.FILES_DIR,
            wiki_layout.SPACE_DIR,
            wiki_layout.PAGE_META_NAME,
            wiki_layout.PLAIN_BODY_NAME,
            wiki_layout.RICH_BODY_NAME,
            wiki_layout.MANUAL_ARCHIVE_NAME,
        }
        self.assertEqual(required - template_mod.RESERVED_PAGE_ENTRY_NAMES, set())

    def test_instantiate_guard_uses_same_dirname_source(self):
        # 校验与落目录同源：instantiate 的目录名生成器就是 template.part_dirname
        from study_arca.session import instantiate as instantiate_mod

        used: set[str] = set()
        self.assertEqual(
            instantiate_mod._part_dirname("body.progress", used),
            template_mod.part_dirname("body.progress"),
        )
        self.assertEqual(instantiate_mod._part_dirname("body.progress", used), "progress-2")


class RegistryTests(SessionWorkspaceTest):
    """项目级 `.templates/` + arca 级 `templates/`，近优先。"""

    def test_filename_content_mismatch_is_rejected_by_load(self):
        """P2-1 终修：文件名 `<id>.<version>.json` 与内容 id/version 不一致即拒。"""

        directory = self.project_root / ".templates"
        directory.mkdir(parents=True)
        mismatched = template_data(template_id="stl-b", version="7")
        (directory / "stl-a.1.json").write_text(
            json.dumps(mismatched, ensure_ascii=False), encoding="utf-8"
        )
        with self.assertRaises(TemplateError) as ctx:
            self.registry().load("stl-a", "1")
        message = str(ctx.exception)
        self.assertIn("文件名与内容不一致", message)
        self.assertIn("stl-a@1", message)
        self.assertIn("stl-b@7", message)
        # 按内容 id 也查不到（不是「换个名字就能用」）
        with self.assertRaises(TemplateError):
            self.registry().load("stl-b")

    def test_filename_content_mismatch_listed_as_invalid_by_rows(self):
        directory = self.project_root / ".templates"
        directory.mkdir(parents=True)
        (directory / "stl-a.1.json").write_text(
            json.dumps(template_data(template_id="stl-b", version="7"), ensure_ascii=False),
            encoding="utf-8",
        )
        payload = self.registry().rows()
        self.assertEqual(payload["templates"], [])
        self.assertEqual(len(payload["invalid"]), 1)
        self.assertIn("文件名与内容不一致", payload["invalid"][0]["error"])

    def test_shadowed_version_hint_points_at_farther_level(self):
        """P3-2：请求被近层遮蔽的版本时，报错要说明远层其实有。"""

        self.register(template_data(version="2"), level="arca")
        self.register(template_data(version="1"))
        with self.assertRaises(TemplateError) as ctx:
            self.registry().load("stl-demo", "2")
        message = str(ctx.exception)
        self.assertIn("arca", message)
        self.assertIn("遮蔽", message)
        # 未被遮蔽时不该出现误导性提示
        with self.assertRaises(TemplateError) as ctx2:
            self.registry().load("stl-demo", "9")
        self.assertNotIn("遮蔽", str(ctx2.exception))

    def test_project_register_writes_hidden_sidecar_dir(self):
        row = self.register()
        path = self.project_root / ".templates" / "stl-demo.1.json"
        self.assertEqual(row["source"], "project")
        self.assertTrue(path.is_file())
        self.assertEqual(
            template_mod.parse_template(json.loads(path.read_text(encoding="utf-8"))).template_id,
            "stl-demo",
        )
        # 点目录不进底座 Page 扫描，故 Space 仍可用（这是项目级模板能落在这里的前提）
        from study_arca.session import _substrate
        from study_arca import refs

        model, _paths = _substrate.load_model(refs.resolve_space(str(self.space_root)))
        self.assertIsNotNone(model)

    def test_arca_register_writes_arca_templates_dir(self):
        row = self.register(level="arca")
        self.assertEqual(row["source"], "arca")
        self.assertTrue((self.arca_root / "templates" / "stl-demo.1.json").is_file())

    def test_project_level_shadows_arca_level(self):
        self.register(template_data(version="2"), level="arca")
        self.register(template_data(version="1"), level="project")
        found = self.registry().load("stl-demo")
        self.assertEqual(found.level, "project")
        self.assertEqual(found.template.version, "1")

    def test_arca_level_is_fallback(self):
        self.register(template_data(name="arca 级模板"), level="arca")
        found = self.registry().load("stl-demo")
        self.assertEqual(found.level, "arca")
        self.assertEqual(found.template.name, "arca 级模板")

    def test_latest_version_default_and_explicit_pin(self):
        self.register(template_data(version="1"))
        self.register(template_data(version="2"))
        self.assertEqual(self.registry().load("stl-demo").template.version, "2")
        self.assertEqual(self.registry().load("stl-demo", "1").template.version, "1")
        with self.assertRaises(TemplateError):
            self.registry().load("stl-demo", "9")

    def test_multiple_versions_coexist_on_disk(self):
        self.register(template_data(version="1"))
        self.register(template_data(version="2"))
        names = sorted(path.name for path in (self.project_root / ".templates").glob("*.json"))
        self.assertEqual(names, ["stl-demo.1.json", "stl-demo.2.json"])

    def test_unregistered_template_is_refused(self):
        with self.assertRaises(TemplateError) as ctx:
            self.registry().load("stl-missing")
        self.assertIn("未注册", str(ctx.exception))

    def test_duplicate_registration_requires_force(self):
        self.register()
        with self.assertRaises(TemplateError):
            self.register()
        self.register(force=True)

    def test_rows_merges_levels_with_source_and_shadow_flag(self):
        self.register(template_data(version="1"))
        self.register(template_data(version="2"), level="arca")
        self.register(template_data(template_id="stl-only-arca", name="仅 arca"), level="arca")
        payload = self.registry().rows()
        self.assertEqual(payload["levels"], ["project", "arca"])
        self.assertEqual(payload["invalid"], [])
        by_key = {(row["template_id"], row["version"], row["source"]): row for row in payload["templates"]}
        self.assertFalse(by_key[("stl-demo", "1", "project")]["shadowed"])
        self.assertTrue(by_key[("stl-demo", "2", "arca")]["shadowed"])
        self.assertFalse(by_key[("stl-only-arca", "1", "arca")]["shadowed"])

    def test_rows_reports_invalid_files(self):
        directory = self.project_root / ".templates"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "broken.json").write_text("{not json", encoding="utf-8")
        (directory / "wrong-name.json").write_text("{}", encoding="utf-8")
        payload = self.registry().rows()
        self.assertEqual(payload["templates"], [])
        self.assertEqual(len(payload["invalid"]), 2)

    def test_skeleton_gap_is_rejected_at_registration(self):
        sections = [item for item in template_data()["sections"] if item["part"] != "body"]
        with self.assertRaises(TemplateError):
            self.register(template_data(sections=sections))
        self.assertFalse((self.project_root / ".templates" / "stl-demo.1.json").exists())

    def test_registry_requires_at_least_one_level(self):
        with self.assertRaises(TemplateError):
            registry_mod.TemplateRegistry()
        with self.assertRaises(TemplateError):
            self.registry().dir_for("space")

    def test_arca_level_is_auto_discovered_from_project(self):
        self.assertIsNotNone(self.registry().arca)
        self.assertEqual(self.registry().arca.arca_id, "arca_demo")


if __name__ == "__main__":
    unittest.main()
