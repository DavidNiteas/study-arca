"""P8.1 视图谱系落地：view- 前缀 / 入口模板 / 输出格式标签族 / 依据链 / 多版本归档。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.10.2（三支谱系）、§2.10.4
（版本化材料库）、§2.10.8（视图入口模板）。

护栏（本批新增）：

- 受控词汇：`view` 是第三支谱系根（无依赖），段落契约 = `view-definition` + `view-outputs`；
  `lineage_prefix("view") == "view"`；
- builtin `vtl-view`：entry / tag=view，骨架含视图定义 + IR 正文 + 输出标签段；
  `constraints` 的输出格式词汇与 `output_registry.FORMATS` 同源（pptx/html/docx）；
- 实例化：id 前缀 `view-`、卡 `features=["view"]`、页内 `{#view-definition}`/`{#view-outputs}`
  锚点齐全、`check` ok；
- view 是 session：`--parent` 嵌套（直接持有）可用；卡无 `cites` 字段（依据走归档切片 fork）；
- 依据链：view 网络 `cite` 上游归档切片 → `forked_from` 钉住 source session/version；
- 多输出多版本：同一 view session 两次 archive = v1/v2；部分归档不改 lifecycle，整归档置 archived；
- rank：叙事级 `section` 的卡级 `cites[]` 指向 view session 合法（view 解析为 session）；
- 版本化材料库：`cmp-materials` 可挂到 view 下（机制免费获得，不新造）。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest
from session_support import FIXED_DATE

from study_arca import refs
from study_arca.entity import archive as archive_mod
from study_arca.entity import check as check_mod
from study_arca.entity import features as features_mod
from study_arca.entity import instantiate as entity_instantiate
from study_arca.entity import lifecycle as entity_lifecycle
from study_arca.entity import query as query_mod
from study_arca.network import ops as network_ops
from study_arca.output_registry import FORMATS
from study_arca.templates import template as template_mod

BUILTIN_DIR = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "study_arca"
    / "resources"
    / "templates"
    / "builtin"
)


def builtin_payload(template_id: str = "vtl-view") -> dict:
    path = BUILTIN_DIR / f"{template_id}.1.json"
    return json.loads(path.read_text(encoding="utf-8"))


class ViewVocabularyTests(unittest.TestCase):
    """view 作为第三支谱系根的受控词汇口径（代码常量）。"""

    def test_view_is_third_lineage_root(self):
        self.assertEqual(
            features_mod.FEATURE_ORDER,
            ("topic", "task", "view", "interactive", "survey", "material"),
        )
        self.assertEqual(
            features_mod.contracted_sections(["view"]),
            ("view-definition", "view-outputs"),
        )
        self.assertEqual(features_mod.FEATURE_DEPENDS["view"], ())
        self.assertEqual(features_mod.dependency_issues(["view"]), [])
        self.assertEqual(features_mod.lineage_prefix("view"), "view")
        # 输出格式不是根标签：不参与前缀派生
        for label in sorted(FORMATS):
            self.assertNotIn(label, features_mod.FEATURE_ORDER)

    def test_anchor_parts_are_single_sourced(self):
        """预铺（instantiate）与改写（page.write_body）的锚点集合必须同源。"""

        from study_arca.entity import instantiate as entity_instantiate
        from study_arca.entity import page as page_mod

        expected = frozenset(features_mod.anchored_parts())
        self.assertIn("view-definition", expected)
        self.assertIn("view-outputs", expected)
        self.assertEqual(entity_instantiate.ANCHOR_PARTS, expected)
        self.assertEqual(page_mod.ANCHOR_PARTS, expected)


class ViewBuiltinTemplateTests(unittest.TestCase):
    """builtin `vtl-view` 的定义有效性（不依赖注册表）。"""

    def setUp(self) -> None:
        self.data = builtin_payload()
        self.template = template_mod.parse_template(self.data)

    def test_role_tag_sections_and_skill_hook(self):
        self.assertEqual(self.template.role, "entry")
        self.assertEqual(self.template.tag, "view")
        self.assertEqual(self.template.entity_kind, "session")
        self.assertEqual(
            [section.part for section in self.template.sections],
            ["abstract", "body", "view-definition", "view-outputs", "materials", "archive"],
        )
        self.assertEqual(list(self.template.skills), ["presentation-design"])
        # 骨架部分必须 required；输出标签段是视图的形式后果
        self.assertTrue(self.template.section("abstract").required)
        self.assertTrue(self.template.section("body").required)
        self.assertTrue(self.template.section("view-definition").required)
        self.assertTrue(self.template.section("view-outputs").required)
        self.assertFalse(self.template.section("materials").required)
        self.assertTrue(self.template.section("archive").versioned)

    def test_output_format_labels_match_output_registry(self):
        text = "\n".join(self.data["constraints"])
        for output_format in FORMATS:
            self.assertIn(output_format, text, f"约束未声明输出格式 {output_format}")
        # 人读名（PPT/HTML/Word）也显式出现，避免只剩机器短名
        for label in ("PPT", "HTML", "Word"):
            self.assertIn(label, text)

    def test_view_skeleton_mentions_versioned_material_library(self):
        materials = self.template.section("materials")
        self.assertIn("cmp-materials", materials.description)
        self.assertIn("add-component", materials.description)


class ViewSessionTests(NarrativeWorkspaceTest):
    """真跑 instantiate / archive / cite / rank：view 是 session，机制免费获得。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(builtin_payload("vtl-view"), level="arca")
        self.register(builtin_payload("cmp-materials"), level="arca")

    def new_view(self, *, title: str = "视图：机制入门", slug: str = "mech-primer", parent=None) -> dict:
        return self.instantiate(
            template_id="vtl-view",
            title=title,
            slug=slug,
            parent=parent,
        )

    def test_view_session_prefix_features_and_anchors(self):
        payload = self.new_view()
        self.assertEqual(payload["session_id"], "view-20261130-mech-primer")
        self.assertEqual(payload["features"], ["view"])
        self.assertNotIn("cites", payload["card"])
        body = (Path(payload["entity_ref"]) / "index.md").read_text(encoding="utf-8")
        for anchor in ("view-definition", "view-outputs"):
            self.assertIn(f"{{#{anchor}}}", body)
        # 版本化材料库是可选指引段，不构建组件
        self.assertIn("materials", payload["parts"])
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_view_can_be_nested_under_parent_session(self):
        parent = self.instantiate(template_id="stl-demo", title="父话题", slug="parent-topic")
        child = self.new_view(title="视图：子交付", slug="child-view", parent=self.session_ref(parent))
        parent_dir = Path(parent["entity_ref"])
        child_dir = Path(child["entity_ref"])
        self.assertIn(parent_dir, child_dir.parents)
        self.assertEqual(
            child["card"]["parent"],
            {"session_id": parent["session_id"], "mode": "direct"},
        )

    def test_view_cites_upstream_archive_slice(self):
        # 上游知识 session：一个结论节点 + 归档 v1
        upstream = self.instantiate(template_id="stl-demo", title="上游结论", slug="upstream")
        upstream_ref = self.session_ref(upstream)
        network_ops.init_network(upstream_ref)
        node = network_ops.add_node(
            upstream_ref, type="structured", label="结论：QoI 与 SDHI 是两条主线"
        )["node"]
        archived = archive_mod.publish(upstream_ref, note="上游结论可被引用")
        self.assertEqual(archived["version"], "v1")

        view = self.new_view()
        view_ref = self.session_ref(view)
        network_ops.init_network(view_ref)
        cited = archive_mod.cite(
            view_ref, refs.ArchiveRef(upstream_ref, "v1"), [node["node_id"]]
        )
        self.assertEqual(cited["source_version"], "v1")
        self.assertEqual(cited["source_session_id"], upstream["session_id"])
        view_network = json.loads(view_ref.network_path.read_text(encoding="utf-8"))
        fork = next(
            item
            for item in view_network["nodes"]
            if (item.get("forked_from") or {}).get("node_id") == node["node_id"]
        )
        self.assertEqual(fork["forked_from"]["archive_version"], "v1")
        self.assertEqual(fork["forked_from"]["session_id"], upstream["session_id"])
        report = check_mod.check_entity(view_ref)
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_view_multi_archive_is_one_session_evolution(self):
        view = self.new_view()
        view_ref = self.session_ref(view)

        v1 = write_view_definition(view_ref, "目标：入门者理解机制脉络。\n")
        first = archive_mod.publish(view_ref, parts=["view-definition"], note="v1 部分发布")
        self.assertEqual(first["version"], "v1")

        # 同受众迭代：视图定义演进后整归档 v2
        v2 = write_view_definition(view_ref, "目标：入门者理解机制脉络（补抗性）。\n")
        second = archive_mod.publish(view_ref, note="v2 整归档（同受众迭代）")
        self.assertEqual(second["version"], "v2")

        listed = archive_mod.versions(view_ref)
        self.assertEqual(listed["versions"], ["v1", "v2"])
        self.assertEqual(listed["parts"], {"v1": ["view-definition"], "v2": None})
        self.assertTrue((view_ref.archive_dir / "v1.json").is_file())
        self.assertTrue((view_ref.archive_dir / "v2.json").is_file())
        # 整归档同时置 archived_at（发布可交付）；部分归档不改 lifecycle
        self.assertEqual(entity_lifecycle.derive_entity(view_ref), "archived")
        self.assertNotEqual(v1, v2)
        report = check_mod.check_entity(view_ref)
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_section_can_cite_view_session(self):
        view = self.new_view()
        section = self.new_entity(
            "section",
            title="发布编排",
            slug="release-rack",
            cites=[{"kind": "session", "id": view["session_id"], "note": "收纳视图交付"}],
        )
        card = section["card"]
        self.assertEqual(
            card["cites"],
            [{"kind": "session", "id": view["session_id"], "note": "收纳视图交付"}],
        )
        report = check_mod.check_entity(self.entity_ref(section))
        cites_item = next(item for item in report["checks"] if item["name"] == "cites")
        self.assertEqual(cites_item["status"], "ok", cites_item)

    def test_material_library_component_attaches_to_view(self):
        view = self.new_view()
        view_ref = self.session_ref(view)
        component = entity_instantiate.add_component(
            view_ref,
            template_id="cmp-materials",
            title="版本化材料库",
            slug="releases",
            date=FIXED_DATE,
        )
        self.assertTrue(component["component"])
        self.assertIn(Path(view["entity_ref"]), Path(component["entity_ref"]).parents)
        # 组件透明：session list 只见 view 本体
        listed = query_mod.list_sessions(self.project)
        self.assertEqual([row["session_id"] for row in listed["sessions"]], [view["session_id"]])


def write_view_definition(view_ref, text: str) -> str:
    """覆盖视图定义段正文（返回写入前字节，供版本差异断言）。"""

    from study_arca.entity import page as page_mod

    index = view_ref.root / "index.md"
    before = index.read_text(encoding="utf-8")
    page_mod.write_body(view_ref, text, part="view-definition")
    return before


if __name__ == "__main__":
    unittest.main()
