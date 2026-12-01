"""P3.1 首批内置模板：定义有效性 + 继承结构 + 实例化冒烟。

护栏（对应 02 P3.1 验收「每模板实例化冒烟；来源对照表」）：

- 仓内定义源文件逐个 `parse_template` + 骨架校验通过（模板 JSON 改坏 → 测试红）；
- 文件名与内容身份一致（`<id>.<version>.json`，P2.2 终修 P2-1 口径）；
- `extends` 必须显式钉版本，且目标是本批内置模板（防止指向不存在/项目级模板）；
- 注册顺序覆盖全部源文件，没有游离模板；
- 按 arca 级注册（先父后子、先被引用后引用）：全部无 warning，继承深度 = 1，
  `inherited_sha256` = `stl-base` 文件摘要，生效 sections = 父骨架保序 + 子覆盖 + 子新增；
- `sub_template` 目标在 arca 层可解析，方向 = 直接持有下一级（book→chapter→section→session 族同构）；
- 四个 `entity_kind` 各至少一个模板真跑 instantiate，Page 树与卡 parts 与模板声明一致；
- `SOURCES.md` / `README.md` 列全所有模板（防文档漂移）。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from session_support import FIXED_DATE, SessionWorkspaceTest

from study_arca.entity import instantiate as entity_instantiate
from study_arca.entity import kinds as kind_mod
from study_arca.templates import template as template_mod

#: 定义源文件目录（仓内交付物；不在任何 arca 里 = 未注册状态）
BUILTIN_DIR = Path(__file__).resolve().parents[1] / "templates" / "builtin"

#: 注册顺序：先父后子（extends）+ 先被引用后引用（sub_template）
REGISTER_ORDER = (
    "stl-base",
    "stl-minutes",
    "stl-research-round",
    "stl-consolidation",
    "ntl-report-section",
    "ntl-report-chapter",
    "ntl-report-book",
)

#: 模板声明的实体级别
EXPECTED_KIND = {
    "stl-base": "session",
    "stl-minutes": "session",
    "stl-research-round": "session",
    "stl-consolidation": "session",
    "ntl-report-section": "section",
    "ntl-report-chapter": "chapter",
    "ntl-report-book": "book",
}

#: 继承合并后的**生效** section 序列（父保序 → 子覆盖原地 → 子新增追加）
EXPECTED_EFFECTIVE_PARTS = {
    "stl-base": ["abstract", "body.goal", "body.progress", "body.conclusions", "archive"],
    "stl-minutes": [
        "abstract",
        "body.goal",
        "body.progress",
        "body.conclusions",
        "archive",
        "extra.actions",
        "extra.open_issues",
    ],
    "stl-research-round": [
        "abstract",
        "body.goal",
        "body.progress",
        "body.conclusions",
        "archive",
        "extra.inputs",
    ],
    "stl-consolidation": [
        "abstract",
        "body.goal",
        "body.progress",
        "body.conclusions",
        "archive",
        "extra.snapshots",
    ],
    "ntl-report-section": ["abstract", "body", "extra.sources", "archive"],
    "ntl-report-chapter": ["abstract", "body", "extra.sections", "extra.sources", "archive"],
    "ntl-report-book": [
        "abstract",
        "body",
        "extra.brief",
        "extra.sources",
        "extra.assumptions",
        "archive",
    ],
}

#: 实例化后实体目录下的子目录集合（files 恒在；其余 = 需要物理目录的 part 末段）
EXPECTED_SUBDIRS = {
    "stl-base": {"files", "progress", "conclusions", "archive"},
    "stl-minutes": {"files", "progress", "conclusions", "archive", "actions", "open-issues"},
    "stl-research-round": {"files", "progress", "conclusions", "archive", "inputs"},
    "stl-consolidation": {"files", "progress", "conclusions", "archive", "snapshots"},
    "ntl-report-section": {"files", "archive"},
    "ntl-report-chapter": {"files", "body", "sections", "archive"},
    "ntl-report-book": {"files", "body", "brief", "sources", "archive"},
}


def builtin_files() -> list[Path]:
    return sorted(BUILTIN_DIR.glob("*.json"))


def builtin_payload(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def builtin_templates() -> dict[str, template_mod.Template]:
    return {
        payload["id"]: template_mod.parse_template(payload)
        for payload in (builtin_payload(path) for path in builtin_files())
    }


class BuiltinSourceTests(unittest.TestCase):
    """仓内定义源文件本身的有效性（不依赖注册表）。"""

    def test_every_builtin_source_parses_and_validates(self):
        files = builtin_files()
        self.assertTrue(files, f"没有找到内置模板定义：{BUILTIN_DIR}")
        parsed: dict[str, template_mod.Template] = {}
        for path in files:
            data = builtin_payload(path)
            template = template_mod.parse_template(data)
            template_mod.validate_template(template)
            # 文件名与内容身份一致（注册表 _read_template_file 同款校验）
            file_id, file_version = template_mod.parse_filename(path.name) or ("", "")
            self.assertEqual(
                (template.template_id, template.version),
                (file_id, file_version),
                f"{path.name} 文件名与内容身份不一致",
            )
            self.assertNotIn(template.template_id, parsed, "模板 id 重复")
            parsed[template.template_id] = template
        self.assertEqual(set(parsed), set(REGISTER_ORDER))

    def test_entity_kind_matches_declaration(self):
        for template_id, template in builtin_templates().items():
            self.assertEqual(
                template.entity_kind,
                EXPECTED_KIND[template_id],
                f"{template_id} 的 entity_kind 与登记表不符",
            )
            # 前缀 ↔ 级别（stl- = session / ntl- = 叙事级）
            if template_id.startswith("stl-"):
                self.assertEqual(template.entity_kind, "session")
            else:
                self.assertEqual(template_id.split("-")[0], "ntl")
                self.assertIn(template.entity_kind, {"section", "chapter", "book"})

    def test_extends_targets_are_explicit_versions_of_builtin_sources(self):
        templates = builtin_templates()
        known = {(item.template_id, item.version) for item in templates.values()}
        inherited = []
        for template in templates.values():
            if template.extends is None:
                continue
            parent_id, parent_version = template_mod.parse_extends(template.extends)
            self.assertIn(
                (parent_id, parent_version),
                known,
                f"{template.template_id} 的 extends 目标不在本批内置模板里",
            )
            inherited.append(template.template_id)
        # 继承只用在这三个 session 业务模板上（P3.0 继承机器首次实战）
        self.assertEqual(
            sorted(inherited),
            ["stl-consolidation", "stl-minutes", "stl-research-round"],
        )

    def test_register_order_covers_every_source_file(self):
        self.assertEqual(len(REGISTER_ORDER), len(set(REGISTER_ORDER)), "注册顺序有重复")
        on_disk = {
            path.name[: -len(".json")].partition(".")[0] for path in builtin_files()
        }
        self.assertEqual(on_disk, set(REGISTER_ORDER))
        self.assertEqual(set(EXPECTED_EFFECTIVE_PARTS), set(REGISTER_ORDER))
        self.assertEqual(set(EXPECTED_SUBDIRS), set(REGISTER_ORDER))

    def test_sources_doc_lists_every_template(self):
        text = (BUILTIN_DIR / "SOURCES.md").read_text(encoding="utf-8")
        for template_id in REGISTER_ORDER:
            self.assertIn(f"`{template_id}`", text, f"SOURCES.md 漏列 {template_id}")

    def test_readme_lists_every_template_and_register_order(self):
        text = (BUILTIN_DIR / "README.md").read_text(encoding="utf-8")
        for template_id in REGISTER_ORDER:
            self.assertIn(
                f"{template_id}.1.json", text, f"README.md 漏列 {template_id}.1.json"
            )


class BuiltinRegistryTests(SessionWorkspaceTest):
    """arca 级注册：继承合并、跨级依赖自足性、组合方向。"""

    def setUp(self) -> None:
        super().setUp()
        self.receipts = {
            template_id: self.register(
                builtin_payload(BUILTIN_DIR / f"{template_id}.1.json"), level="arca"
            )
            for template_id in REGISTER_ORDER
        }

    def test_all_templates_register_at_arca_level_without_warnings(self):
        for template_id, receipt in self.receipts.items():
            self.assertEqual(receipt["source"], "arca", template_id)
            self.assertEqual(receipt["warnings"], [], f"{template_id} 注册有警告")
            self.assertEqual(
                receipt["sections"],
                EXPECTED_EFFECTIVE_PARTS[template_id],
                f"{template_id} 生效 sections 不符",
            )

    def test_session_templates_inherit_base_and_merge(self):
        base_sha = self.receipts["stl-base"]["sha256"]
        for template_id in ("stl-minutes", "stl-research-round", "stl-consolidation"):
            receipt = self.receipts[template_id]
            self.assertEqual(receipt["extends"], "stl-base@1", template_id)
            self.assertEqual(receipt["depth"], 1, template_id)
            self.assertEqual(receipt["inherited_sha256"], base_sha, template_id)
            # 有继承时生效摘要 ≠ 本文件摘要（P3.0 口径）
            self.assertNotEqual(receipt["effective_sha256"], receipt["sha256"], template_id)

    def test_child_overrides_land_in_place_and_extras_append(self):
        load = self.registry().load
        minutes = load("stl-minutes").template
        # 子覆盖：摘要段描述改为纪要口径（page_policy 也由子决定）
        self.assertIn("会议纪要摘要", minutes.section("abstract").description)
        self.assertEqual(minutes.section("body.goal").page_policy, "inline")
        # 父骨架保序：archive 仍在 extras 之前
        parts = [section.part for section in minutes.sections]
        self.assertLess(parts.index("archive"), parts.index("extra.actions"))
        # 归档继承父的 versioned=true / required=false
        archive = minutes.section("archive")
        self.assertTrue(archive.versioned)
        self.assertFalse(archive.required)
        # 另外两个子模板也各自带自己的扩展页
        self.assertIsNotNone(load("stl-research-round").template.section("extra.inputs"))
        self.assertIsNotNone(load("stl-consolidation").template.section("extra.snapshots"))

    def test_every_dependency_resolves_at_arca_level(self):
        registry = self.registry()
        for template_id in REGISTER_ORDER:
            self.assertEqual(registry.load(template_id).level, "arca", template_id)
        # sub_template 目标也必须是 arca 级（arca 级模板自足性）
        self.assertEqual(registry.load("ntl-report-section").level, "arca")
        self.assertEqual(registry.load("ntl-report-chapter").level, "arca")

    def test_sub_template_direction_is_strictly_downward(self):
        registry = self.registry()
        book = registry.load("ntl-report-book").template
        chapter = registry.load("ntl-report-chapter").template
        section = registry.load("ntl-report-section").template
        # book 的正文容器直接持有 chapter ✓
        self.assertEqual(book.section("body").page_policy, "sub-pages")
        self.assertEqual(book.section("body").sub_template, "ntl-report-chapter")
        template_mod.validate_sub_template_direction(book, chapter)
        # chapter 的小节容器直接持有 section ✓
        self.assertEqual(chapter.section("extra.sections").sub_template, "ntl-report-section")
        template_mod.validate_sub_template_direction(chapter, section)
        # 越级/反向 ✗（book 不能直接持有 section；chapter 不能持有 session）
        with self.assertRaises(template_mod.TemplateError):
            template_mod.validate_sub_template_direction(book, section)
        session_template = registry.load("stl-base").template
        with self.assertRaises(template_mod.TemplateError):
            template_mod.validate_sub_template_direction(chapter, session_template)


class BuiltinInstantiateTests(SessionWorkspaceTest):
    """逐模板真跑 instantiate（四个 entity_kind 全覆盖）。"""

    def setUp(self) -> None:
        super().setUp()
        for template_id in REGISTER_ORDER:
            self.register(builtin_payload(BUILTIN_DIR / f"{template_id}.1.json"), level="arca")
        self.payloads: dict[str, dict] = {}
        for template_id in REGISTER_ORDER:
            self.payloads[template_id] = entity_instantiate.instantiate(
                self.project,
                kind=kind_mod.KINDS[EXPECTED_KIND[template_id]],
                template_id=template_id,
                title=f"Smoke {template_id}",
                slug=f"smoke-{template_id}",
                date=FIXED_DATE,
            )

    def test_session_templates_instantiate_with_expected_page_tree(self):
        for template_id in ("stl-base", "stl-minutes", "stl-research-round", "stl-consolidation"):
            root = Path(self.payloads[template_id]["entity_ref"])
            self.assertTrue((root / "page.json").is_file(), template_id)
            self.assertTrue((root / "index.md").is_file(), template_id)
            self.assertTrue((root / "files" / "session.json").is_file(), template_id)
            dirs = {child.name for child in root.iterdir() if child.is_dir()}
            self.assertEqual(dirs, EXPECTED_SUBDIRS[template_id], template_id)

    def test_narrative_templates_instantiate_with_expected_page_tree(self):
        for template_id in ("ntl-report-section", "ntl-report-chapter", "ntl-report-book"):
            root = Path(self.payloads[template_id]["entity_ref"])
            self.assertTrue((root / "page.json").is_file(), template_id)
            self.assertTrue((root / "index.md").is_file(), template_id)
            dirs = {child.name for child in root.iterdir() if child.is_dir()}
            self.assertEqual(dirs, EXPECTED_SUBDIRS[template_id], template_id)

    def test_card_parts_cover_every_effective_section(self):
        for template_id, payload in self.payloads.items():
            self.assertEqual(
                list(payload["parts"]),
                EXPECTED_EFFECTIVE_PARTS[template_id],
                f"{template_id} 卡 parts 与模板生效 sections 不符",
            )
            for part, descriptor in payload["parts"].items():
                self.assertIn("page_id", descriptor, f"{template_id}/{part}")
                self.assertIn("path", descriptor, f"{template_id}/{part}")
                self.assertTrue(descriptor["path"], f"{template_id}/{part} 落点路径为空")

    def test_book_container_page_points_at_chapter_template(self):
        book = self.payloads["ntl-report-book"]
        container = Path(book["entity_ref"]) / "body"
        self.assertTrue((container / "page.json").is_file())
        text = (container / "index.md").read_text(encoding="utf-8")
        self.assertIn("ntl-report-chapter", text)
        # chapter 的小节容器同理
        chapter = self.payloads["ntl-report-chapter"]
        sections_dir = Path(chapter["entity_ref"]) / "sections"
        self.assertIn("ntl-report-section", (sections_dir / "index.md").read_text(encoding="utf-8"))

    def test_every_entity_kind_has_a_smoked_template(self):
        smoked = {EXPECTED_KIND[template_id] for template_id in self.payloads}
        self.assertEqual(smoked, {"session", "section", "chapter", "book"})
        # 实例卡的 kind 与模板声明一致
        for template_id, payload in self.payloads.items():
            self.assertEqual(payload["kind"], EXPECTED_KIND[template_id], template_id)
            self.assertEqual(payload["template_source"], "arca", template_id)


if __name__ == "__main__":
    unittest.main()
