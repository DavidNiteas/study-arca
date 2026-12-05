"""P3.1R 新范式内置模板：定义有效性 + 组合展开 + 组件挂载 + 旧模板存证。

护栏（对应 02 P3.1R 验收）：

- 仓内定义源文件逐个 `parse_template` 通过（角色/标签/前缀互锁 + 段落契约）；
- 文件名与内容身份一致（`<id>.<version>.json`）；
- 十个模板按 arca 级注册无 warning；`features` 展开顺序 = 入口骨架在前、特征段落追加；
- 话题模板实例化：`ses-` 前缀、全 inline 单页、`features=["topic"]`；
- 组合索引（话题⊕调查⊕材料）实例化：卡 `features` 记展开标签、页内有 `{#survey}`/`{#materials}` 锚点；
- 任务组合：id 前缀变 `task-`，`goal/progress/conclusions` 锚点在页；
- 特征模板/组件模板**不能**作为业务入口直接实例化；
- 组件 `cmp-materials`：卡无 `lifecycle_inputs`、状态派生自宿主、lifecycle 操作报错引导宿主；
- 旧 7 模板在 `templates/archive/`、不被注册表加载，且按旧骨架强行注册会被拒（存证不复用）。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from session_support import FIXED_DATE, SessionWorkspaceTest

from study_arca import refs
from study_arca.entity import check as check_mod
from study_arca.entity import instantiate as entity_instantiate
from study_arca.entity import lifecycle as entity_lifecycle
from study_arca.entity.errors import NarrativeError, SessionError
from study_arca.templates import template as template_mod

#: 定义源文件目录（P5.3 起只存在于包内 resources；仓根副本已删除）
BUILTIN_DIR = Path(__file__).resolve().parents[1] / "src" / "study_arca" / "resources" / "templates" / "builtin"
#: 旧范式 7 模板存证目录（P3.1 退役，移出注册面）
ARCHIVE_DIR = Path(__file__).resolve().parents[1] / "src" / "study_arca" / "resources" / "templates" / "archive"
#: 产品根（skills 随包位置：src/study_arca/resources/skills）
PRODUCT = Path(__file__).resolve().parents[1]

#: 注册顺序：先特征后入口（features 目标先注册；未注册只 warning，实例化硬拒）
REGISTER_ORDER = (
    "ftl-interactive",
    "ftl-survey",
    "ftl-material",
    "tst-task",
    "stp-topic",
    "vtl-view",
    "stp-topic-interactive",
    "stp-topic-survey",
    "stp-task-survey-material",
    "cmp-materials",
)

#: 模板声明的角色与标签
EXPECTED_ROLE_TAG = {
    "stp-topic": ("entry", "topic"),
    "vtl-view": ("entry", "view"),
    "stp-topic-interactive": ("entry", "topic"),
    "stp-topic-survey": ("entry", "topic"),
    "stp-task-survey-material": ("entry", "task"),
    "tst-task": ("feature", "task"),
    "ftl-interactive": ("feature", "interactive"),
    "ftl-survey": ("feature", "survey"),
    "ftl-material": ("feature", "material"),
    "cmp-materials": ("component", None),
}

#: 生效 sections（组合展开前，parse 后的**自身** sections）
EXPECTED_SECTIONS = {
    "stp-topic": ["abstract", "body", "archive"],
    "vtl-view": [
        "abstract",
        "body",
        "view-definition",
        "view-outputs",
        "materials",
        "archive",
    ],
    "stp-topic-interactive": ["abstract", "body", "archive"],
    "stp-topic-survey": ["abstract", "body", "archive"],
    "stp-task-survey-material": ["abstract", "body", "archive"],
    "tst-task": ["goal", "progress", "conclusions"],
    "ftl-interactive": ["participants"],
    "ftl-survey": ["survey"],
    "ftl-material": ["materials"],
    "cmp-materials": ["abstract", "body"],
}

#: 注册回执的生效 sections（组合已展开：入口骨架在前、特征段落按声明序追加）
EXPECTED_EFFECTIVE_SECTIONS = {
    **EXPECTED_SECTIONS,
    "stp-topic-interactive": ["abstract", "body", "archive", "participants"],
    "stp-topic-survey": ["abstract", "body", "archive", "survey"],
    "stp-task-survey-material": [
        "abstract",
        "body",
        "archive",
        "goal",
        "progress",
        "conclusions",
        "survey",
        "materials",
    ],
}

#: 旧范式 7 模板（存证）
LEGACY_TEMPLATES = (
    "stl-base.1.json",
    "stl-minutes.1.json",
    "stl-research-round.1.json",
    "stl-consolidation.1.json",
    "ntl-report-section.1.json",
    "ntl-report-chapter.1.json",
    "ntl-report-book.1.json",
)

#: 组合索引（测试用）：话题 ⊕ 调查 ⊕ 材料
COMBO_DATA = {
    "schema": "arca.session-template/1",
    "id": "stp-topic-survey-material",
    "name": "带料调研话题",
    "description": "话题 ⊕ 调查 ⊕ 材料：一次取证型讨论。",
    "version": "1",
    "entity_kind": "session",
    "role": "entry",
    "tag": "topic",
    "features": ["ftl-survey@1", "ftl-material@1"],
    "sections": [
        {"part": "abstract", "required": True, "page_policy": "inline"},
        {"part": "body", "required": True, "page_policy": "inline"},
    ],
}

#: 任务组合（测试用）：话题 ⊕ 任务
TASK_COMBO_DATA = {
    "schema": "arca.session-template/1",
    "id": "stp-task-session",
    "name": "任务会话",
    "description": "话题 ⊕ 任务：一个被追踪的工作。",
    "version": "1",
    "entity_kind": "session",
    "role": "entry",
    "tag": "topic",
    "features": ["tst-task@1"],
    "sections": [
        {"part": "abstract", "required": True, "page_policy": "inline"},
        {"part": "body", "required": True, "page_policy": "inline"},
    ],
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
            file_id, file_version = template_mod.parse_filename(path.name) or ("", "")
            self.assertEqual(
                (template.template_id, template.version),
                (file_id, file_version),
                f"{path.name} 文件名与内容身份不一致",
            )
            self.assertNotIn(template.template_id, parsed, "模板 id 重复")
            parsed[template.template_id] = template
        self.assertEqual(set(parsed), set(REGISTER_ORDER))

    def test_names_match_source_documents(self):
        """P8.1 回归：`skills[]` 解析不得覆盖模板 name（旧实现用 `name` 作循环变量）。"""

        for path in builtin_files():
            data = builtin_payload(path)
            template = template_mod.parse_template(data)
            self.assertEqual(template.name, data["name"], path.name)
            self.assertEqual(list(template.skills), data.get("skills") or [], path.name)

    def test_role_tag_and_prefix_are_locked(self):
        for template_id, template in builtin_templates().items():
            with self.subTest(template_id=template_id):
                self.assertEqual(
                    (template.role, template.tag), EXPECTED_ROLE_TAG[template_id]
                )
                self.assertEqual(template.entity_kind, "session")
                self.assertEqual(
                    [section.part for section in template.sections],
                    EXPECTED_SECTIONS[template_id],
                )
        # cmp- 前缀 → component:true
        component = builtin_templates()["cmp-materials"]
        self.assertTrue(component.component)

    def test_feature_templates_cover_their_contract_sections(self):
        from study_arca.entity.features import FEATURE_SECTIONS

        for template in builtin_templates().values():
            if template.role != "feature":
                continue
            parts = {section.part for section in template.sections}
            for part in FEATURE_SECTIONS[template.tag]:
                self.assertIn(part, parts, f"{template.template_id} 缺段落 {part}")

    def test_prefix_role_mismatch_is_rejected(self):
        # stp- 必须是 entry；ftl- 必须是 feature；cmp- 必须 component:true
        bad_entry = dict(COMBO_DATA, id="stp-bad", role="feature", tag="interactive")
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad_entry)
        bad_feature = dict(
            COMBO_DATA,
            id="ftl-bad",
            role="entry",
        )
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad_feature)
        bad_component = dict(COMBO_DATA, id="cmp-bad", role="entry")
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad_component)
        bad_view = dict(COMBO_DATA, id="vtl-bad", role="feature", tag="view")
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad_view)

    def test_docs_list_every_template(self):
        sources = (BUILTIN_DIR / "SOURCES.md").read_text(encoding="utf-8")
        readme = (BUILTIN_DIR / "README.md").read_text(encoding="utf-8")
        for template_id in REGISTER_ORDER:
            self.assertIn(f"`{template_id}`", sources, f"SOURCES.md 漏列 {template_id}")
            self.assertIn(f"{template_id}.1.json", readme, f"README.md 漏列 {template_id}")


class BuiltinRegistryTests(SessionWorkspaceTest):
    """arca 级注册：组合展开、入口/特征/组件角色。"""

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
            with self.subTest(template_id=template_id):
                self.assertEqual(receipt["source"], "arca")
                self.assertEqual(receipt["warnings"], [])
                self.assertEqual(
                    receipt["sections"], EXPECTED_EFFECTIVE_SECTIONS[template_id]
                )

    def test_combo_index_expands_feature_sections_in_order(self):
        self.register(COMBO_DATA, level="arca")
        loaded = self.registry().load("stp-topic-survey-material").template
        # 入口骨架在前，特征段落按 features 声明顺序追加
        self.assertEqual(
            [section.part for section in loaded.sections],
            ["abstract", "body", "survey", "materials"],
        )
        self.assertEqual(loaded.feature_tags, ("topic", "survey", "material"))

    def test_task_combo_expands_task_sections(self):
        self.register(TASK_COMBO_DATA, level="arca")
        loaded = self.registry().load("stp-task-session").template
        self.assertEqual(
            [section.part for section in loaded.sections],
            ["abstract", "body", "goal", "progress", "conclusions"],
        )

    def test_unresolved_feature_warns_at_registration_but_instantiation_rejects(self):
        data = dict(
            COMBO_DATA,
            id="stp-forward",
            features=["ftl-ghost@1"],
        )
        receipt = self.register(data, level="arca")
        self.assertTrue(
            any("ftl-ghost" in warning for warning in receipt["warnings"]),
            receipt["warnings"],
        )
        with self.assertRaises(SessionError):
            self.instantiate(template_id="stp-forward", title="前向声明", slug="forward")


class BuiltinInstantiateTests(SessionWorkspaceTest):
    """真跑 instantiate：话题 / 组合 / 任务 / 组件。"""

    def setUp(self) -> None:
        super().setUp()
        for template_id in REGISTER_ORDER:
            self.register(builtin_payload(BUILTIN_DIR / f"{template_id}.1.json"), level="arca")
        self.register(COMBO_DATA, level="arca")
        self.register(TASK_COMBO_DATA, level="arca")

    def test_topic_template_is_single_inline_page(self):
        payload = self.instantiate(
            template_id="stp-topic", title="话题：选底座", slug="topic-one"
        )
        root = Path(payload["entity_ref"])
        self.assertEqual(payload["session_id"], "ses-20261130-topic-one")
        self.assertEqual(payload["features"], ["topic"])
        self.assertEqual(
            [child.name for child in root.iterdir() if child.is_dir()], ["files"]
        )
        body = (root / "index.md").read_text(encoding="utf-8")
        for title in ("摘要", "正文", "归档"):
            self.assertIn(f"## {title}", body)
        self.assertEqual(set(payload["parts"]), {"abstract", "body", "archive"})

    def test_combo_session_carries_features_and_anchors(self):
        payload = self.instantiate(
            template_id="stp-topic-survey-material", title="带料调研", slug="combo"
        )
        self.assertEqual(payload["features"], ["topic", "survey", "material"])
        body = (Path(payload["entity_ref"]) / "index.md").read_text(encoding="utf-8")
        self.assertIn("{#survey}", body)
        self.assertIn("{#materials}", body)
        from study_arca.entity import query

        shown = query.show_entity(self.session_ref(payload))
        self.assertEqual(shown["features"], ["topic", "survey", "material"])
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_task_combo_with_topic_root_keeps_ses_prefix(self):
        # P3-2 收紧：根标签 topic ⇒ ses-（features 含 tst-task 不派生前缀），段落契约照旧
        payload = self.instantiate(
            template_id="stp-task-session", title="做一件事", slug="job"
        )
        self.assertEqual(payload["session_id"], "ses-20261130-job")
        self.assertEqual(payload["features"], ["topic", "task"])
        body = (Path(payload["entity_ref"]) / "index.md").read_text(encoding="utf-8")
        for anchor in ("goal", "progress", "conclusions"):
            self.assertIn(f"{{#{anchor}}}", body)
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_feature_and_component_templates_are_not_entries(self):
        for template_id in ("tst-task", "ftl-survey", "cmp-materials"):
            with self.subTest(template_id=template_id):
                with self.assertRaises(NarrativeError) as ctx:
                    self.instantiate(template_id=template_id, title="不该建", slug="nope")
                self.assertIn("不能", str(ctx.exception))

    def test_component_is_created_under_host_without_lifecycle(self):
        host = self.instantiate(template_id="stp-topic", title="宿主", slug="host")
        host_ref = self.session_ref(host)
        component = entity_instantiate.add_component(
            host_ref,
            template_id="cmp-materials",
            title="材料库",
            slug="library",
            date=FIXED_DATE,
        )
        comp_ref = refs.resolve_entity(str(Path(component["entity_ref"])))
        self.assertTrue(component["component"])
        card = component["card"]
        self.assertNotIn("lifecycle_inputs", card)
        self.assertEqual(card["parent"], {"session_id": host["session_id"], "mode": "direct"})
        # 派生式：宿主状态就是组件状态
        self.assertEqual(entity_lifecycle.derive_entity(comp_ref), "active")
        entity_lifecycle.suspend(host_ref, note="暂停")
        self.assertEqual(entity_lifecycle.derive_entity(comp_ref), "suspended")
        # 铁律：组件不能直接改生命周期
        with self.assertRaises(SessionError) as ctx:
            entity_lifecycle.suspend(comp_ref)
        self.assertIn("宿主", str(ctx.exception))
        # 透明：组件不进 session 清单
        from study_arca.entity import query

        listed = query.list_sessions(self.project)
        self.assertEqual([row["session_id"] for row in listed["sessions"]], [host["session_id"]])

    def test_component_card_with_lifecycle_inputs_is_fail(self):
        host = self.instantiate(template_id="stp-topic", title="宿主", slug="host2")
        component = entity_instantiate.add_component(
            self.session_ref(host),
            template_id="cmp-materials",
            title="材料库",
            slug="lib2",
            date=FIXED_DATE,
        )
        comp_ref = refs.resolve_entity(str(Path(component["entity_ref"])))
        card = dict(component["card"])
        card["lifecycle_inputs"] = {"suspended_at": None, "archived_at": None}
        comp_ref.card_path.write_text(
            json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        report = check_mod.check_entity(comp_ref)
        statuses = {item["name"]: item["status"] for item in report["checks"]}
        self.assertEqual(statuses["component_lifecycle"], "fail")


class ComboEntryTests(SessionWorkspaceTest):
    """P3.3 W5：三个常用组合入口开箱即用（entry + features，不引入新类型）。"""

    def setUp(self) -> None:
        super().setUp()
        for template_id in REGISTER_ORDER:
            self.register(builtin_payload(BUILTIN_DIR / f"{template_id}.1.json"), level="arca")

    def _instantiate(self, template_id: str, slug: str) -> dict:
        return self.instantiate(template_id=template_id, title=f"组合 {slug}", slug=slug)

    def test_topic_interactive_combo(self):
        payload = self._instantiate("stp-topic-interactive", "talk")
        self.assertEqual(payload["session_id"], "ses-20261130-talk")
        self.assertEqual(payload["features"], ["topic", "interactive"])
        body = (Path(payload["entity_ref"]) / "index.md").read_text(encoding="utf-8")
        self.assertIn("{#participants}", body)
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_topic_survey_combo(self):
        payload = self._instantiate("stp-topic-survey", "probe")
        self.assertEqual(payload["session_id"], "ses-20261130-probe")
        self.assertEqual(payload["features"], ["topic", "survey"])
        body = (Path(payload["entity_ref"]) / "index.md").read_text(encoding="utf-8")
        self.assertIn("{#survey}", body)
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_task_survey_material_combo_uses_task_prefix(self):
        payload = self._instantiate("stp-task-survey-material", "migrate")
        self.assertEqual(payload["session_id"], "task-20261130-migrate")
        self.assertEqual(payload["features"], ["task", "survey", "material"])
        body = (Path(payload["entity_ref"]) / "index.md").read_text(encoding="utf-8")
        for anchor in ("goal", "progress", "conclusions", "survey", "materials"):
            self.assertIn(f"{{#{anchor}}}", body)
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_combo_entries_declare_skills(self):
        # P3.3 W10：模板 skills[] 是机器可读的 skill 钩子（与 description 双写）
        expected = {
            "stp-topic-interactive": ["interactive-writing"],
            "stp-topic-survey": ["survey-log"],
            "stp-task-survey-material": ["survey-log", "material-mount"],
        }
        for template_id, skills in expected.items():
            with self.subTest(template_id=template_id):
                template = self.registry().load(template_id).template
                self.assertEqual(list(template.skills), skills)


class BuiltinSkillsFieldTests(unittest.TestCase):
    """P3.3 W10：`skills[]` 字段解析 + 引用必须落在随包 skill 上（格式校验在模板层）。"""

    def test_skills_field_parses_and_rejects_bad_shape(self):
        payload = dict(COMBO_DATA, id="stp-skill-demo", features=[], skills=["survey-log"])
        template = template_mod.parse_template(payload)
        self.assertEqual(template.skills, ("survey-log",))
        bad = dict(COMBO_DATA, id="stp-skill-bad", features=[], skills=["Bad_Skill"])
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad)
        duplicate = dict(
            COMBO_DATA, id="stp-skill-dup", features=[], skills=["survey-log", "survey-log"]
        )
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(duplicate)

    def test_builtin_skills_reference_shipped_skills(self):
        shipped = {
            path.name
            for path in (PRODUCT / "src" / "study_arca" / "resources" / "skills").iterdir()
            if path.is_dir()
        }
        for path in sorted(BUILTIN_DIR.glob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            for name in payload.get("skills") or ():
                self.assertIn(name, shipped, f"{path.name} 引用了未随包的 skill：{name}")


class LegacyArchiveTests(unittest.TestCase):
    """旧 7 模板退役存证：文件在、注册面不在、按旧骨架注册会被拒。"""

    def test_legacy_files_are_archived_not_builtin(self):
        self.assertEqual(sorted(path.name for path in ARCHIVE_DIR.glob("*.json")), sorted(LEGACY_TEMPLATES))
        for name in LEGACY_TEMPLATES:
            self.assertFalse((BUILTIN_DIR / name).exists(), name)
        self.assertTrue((ARCHIVE_DIR / "README.md").is_file())

    def test_legacy_templates_do_not_register_under_new_skeleton(self):
        data = json.loads((ARCHIVE_DIR / "stl-base.1.json").read_text(encoding="utf-8"))
        with self.assertRaises(template_mod.TemplateError) as ctx:
            template_mod.parse_template(data)
        self.assertIn("骨架", str(ctx.exception))

    def test_archive_dir_is_not_scanned_by_registry(self):
        # 注册表只看 <arca>/templates 与 <project>/.templates；仓内 archive 不在其中
        self.assertFalse((BUILTIN_DIR / "stl-base.1.json").exists())
        self.assertTrue((ARCHIVE_DIR / "stl-base.1.json").is_file())


if __name__ == "__main__":
    unittest.main()
