"""P3.1R 特征组合 / 段落契约 / 组件透明性与 lifecycle 铁律（A19 落地护栏）。


护栏：

- 依赖图按依赖序判定：互动→话题；调查→话题或任务；材料无依赖；
- 打标签 → instantiate 预铺约定段落（空内容 + `{#anchor}` 标记在）；
- check 按卡 `features` 路由：依赖不成立 → warn；段落标记缺席 → warn；
- 组件透明：query/view/coverage 对组件零感知（继承宿主身份，不是「排除项」）；
- 组件 lifecycle 铁律：组件卡无 lifecycle_inputs；状态沿 parent 链派生（多级也可）；
  suspend/resume 报错引导宿主；
- check fail 级：组件卡出现 lifecycle_inputs。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from session_support import FIXED_DATE, SessionWorkspaceTest, section, template_data
from narrative_support import NarrativeWorkspaceTest

from study_arca import refs, views
from study_arca.entity import check as check_mod
from study_arca.entity import features as features_mod
from study_arca.entity import instantiate as entity_instantiate
from study_arca.entity import lifecycle as entity_lifecycle
from study_arca.entity import query as query_mod
from study_arca.entity.errors import SessionError
from study_arca.output_registry import FORMATS
from study_arca.templates import template as template_mod


class FeatureVocabularyTests(unittest.TestCase):
    def test_dependency_groups(self):
        self.assertEqual(features_mod.dependency_issues([]), [])
        self.assertEqual(features_mod.dependency_issues(["topic"]), [])
        self.assertEqual(features_mod.dependency_issues(["task"]), [])
        self.assertTrue(features_mod.dependency_issues(["interactive"]))
        # 调查：话题或任务任一即可
        self.assertTrue(features_mod.dependency_issues(["survey"]))
        self.assertEqual(features_mod.dependency_issues(["topic", "survey"]), [])
        self.assertEqual(features_mod.dependency_issues(["task", "survey"]), [])
        # 材料：依赖任意
        self.assertEqual(features_mod.dependency_issues(["material"]), [])

    def test_contracted_sections_and_lineage_prefix(self):
        self.assertEqual(
            features_mod.contracted_sections(["material", "survey"]),
            ("survey", "materials"),  # 受控词汇顺序：survey 在 material 前
        )
        # P3-2 收紧：前缀只看根标签；features 不参与派生
        self.assertEqual(features_mod.lineage_prefix(None), "ses")
        self.assertEqual(features_mod.lineage_prefix("topic"), "ses")
        self.assertEqual(features_mod.lineage_prefix("task"), "task")


class FeatureContractTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        # 三个特征模板（项目级即可）
        self.feature_data = {}
        for tag, part, template_id in (
            ("interactive", "participants", "ftl-interactive"),
            ("survey", "survey", "ftl-survey"),
            ("material", "materials", "ftl-material"),
        ):
            data = {
                "schema": "arca.session-template/1",
                "id": template_id,
                "name": tag,
                "description": tag,
                "version": "1",
                "entity_kind": "session",
                "role": "feature",
                "tag": tag,
                "sections": [
                    section(part, "inline"),
                ],
            }
            self.feature_data[template_id] = data
            self.register(data)

    def test_force_overwrite_of_non_last_feature_is_detected(self):
        # P2-1：多特征组合只钉最后一个特征的旧实现会漏检；现在全部特征哈希进 effective
        self.register(
            self._entry(
                "stl-combo-hash",
                tag="topic",
                features=["ftl-survey@1", "ftl-material@1"],
            )
        )
        payload = self.instantiate(
            template_id="stl-combo-hash", title="组合漂移", slug="combo-hash"
        )
        before = payload["template_sha256"]
        self.assertEqual(
            self.registry().load("stl-combo-hash").effective_sha256, before
        )
        # 覆盖**非末位**特征 ftl-survey
        changed = dict(self.feature_data["ftl-survey"], description="survey v2")
        self.registry().register(
            template_mod.parse_template(changed), force=True
        )
        after = self.registry().load("stl-combo-hash").effective_sha256
        self.assertNotEqual(after, before)
        drift = query_mod.template_drift(payload["card"], self.project)
        self.assertIsNotNone(drift)
        self.assertEqual(drift["drift"], "content_drift")

    def test_features_check_is_skipped_without_space_model(self):
        item = check_mod._check_features(
            {"features": ["topic"], "parts": {}}, None
        )
        self.assertEqual(item["status"], "skipped")
        self.assertIn("Space 模型不可用", item["detail"])

    def _entry(self, template_id: str, *, tag=None, features=None) -> dict:
        data = template_data(
            template_id=template_id,
            sections=[section("abstract", "inline"), section("body", "inline")],
            features=features or [],
        )
        if tag is not None:
            data["tag"] = tag
        return data

    def test_tags_prefill_contract_sections(self):
        # 话题 ⊕ 互动：入口打 topic，features 引互动；实例化预铺 participants 段
        self.register(
            self._entry("stl-interactive-only", tag="topic", features=["ftl-interactive@1"])
        )
        payload = self.instantiate(
            template_id="stl-interactive-only", title="单标签", slug="inter"
        )
        self.assertEqual(payload["features"], ["topic", "interactive"])
        self.assertIn("participants", payload["parts"])
        body = (Path(payload["entity_ref"]) / "__index__.md").read_text(encoding="utf-8")
        self.assertIn("{#participants}", body)
        report = check_mod.check_entity(self.session_ref(payload))
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_check_routes_dependency_before_sections(self):
        # interactive 但没有 topic/task → 依赖 warn；段落即使预铺了也仍报依赖
        self.register(self._entry("stl-no-root", tag="interactive"))
        payload = self.instantiate(template_id="stl-no-root", title="无根", slug="noroot")
        report = check_mod.check_entity(self.session_ref(payload))
        statuses = {item["name"]: item["status"] for item in report["checks"]}
        self.assertEqual(statuses["features"], "warn")
        detail = next(item["detail"] for item in report["checks"] if item["name"] == "features")
        self.assertIn("依赖", detail)

    def test_missing_anchor_marker_warns(self):
        self.register(self._entry("stl-with-material", tag="topic", features=["ftl-material@1"]))
        payload = self.instantiate(template_id="stl-with-material", title="带材料", slug="mat")
        session = self.session_ref(payload)
        index = Path(payload["entity_ref"]) / "__index__.md"
        text = index.read_text(encoding="utf-8").replace("{#materials}", "")
        index.write_text(text, encoding="utf-8")
        report = check_mod.check_entity(session)
        item = next(check for check in report["checks"] if check["name"] == "features")
        self.assertEqual(item["status"], "warn")
        self.assertIn("materials", item["detail"])
        self.assertIn("锚点", item["detail"])


class ComponentIronLawTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register(
            {
                "schema": "arca.session-template/1",
                "id": "cmp-materials",
                "name": "材料库",
                "description": "组件",
                "version": "1",
                "entity_kind": "session",
                "role": "component",
                "component": True,
                "sections": [section("abstract", "inline"), section("body", "inline")],
            }
        )
        self.register(
            template_data(
                template_id="stl-demo",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.goal", "inline"),
                    section("body.progress", "own-page"),
                    section("body.conclusions", "own-page"),
                ],
            )
        )
        self.host = self.instantiate(
            template_id="stl-demo", title="宿主", slug="host"
        )

    def _host_ref(self):
        return self.session_ref(self.host)

    def _component(self, host_ref=None, slug: str = "lib"):
        payload = entity_instantiate.add_component(
            host_ref or self._host_ref(),
            template_id="cmp-materials",
            title="材料库",
            slug=slug,
            date=FIXED_DATE,
        )
        return payload, refs.resolve_entity(str(Path(payload["entity_ref"])))

    def test_two_commands_are_refused_for_component(self):
        _payload, comp = self._component()
        actions = (
            lambda: entity_lifecycle.suspend(comp),
            lambda: entity_lifecycle.resume(comp),
        )
        for action in actions:
            with self.subTest(action=action):
                with self.assertRaises(SessionError) as ctx:
                    action()
                self.assertIn("宿主", str(ctx.exception))

    def test_state_derives_through_multi_level_parent_chain(self):
        _first, first = self._component()
        second_payload, second = self._component(
            host_ref=refs.resolve_entity(str(Path(first.root))), slug="lib2"
        )
        self.assertEqual(entity_lifecycle.derive_entity(second), "active")
        entity_lifecycle.suspend(self._host_ref(), note="整棵暂停")
        self.assertEqual(entity_lifecycle.derive_entity(first), "suspended")
        self.assertEqual(entity_lifecycle.derive_entity(second), "suspended")

    def test_component_is_invisible_to_business_views(self):
        self._component()
        listed = query_mod.list_sessions(self.project)
        self.assertEqual([row["session_id"] for row in listed["sessions"]], ["ses-20261130-host"])
        view = views.project_view(self.project)
        self.assertEqual(view["totals"]["total"], 1)
        coverage = views.coverage_matrix(self.project)
        self.assertEqual([row["session_id"] for row in coverage["rows"]], ["ses-20261130-host"])
        report = check_mod.check_project(self.project)
        self.assertEqual(report["counts"]["ok"], 2)  # host + component 都受检（check 不是业务视图）


BUILTIN_DIR = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "study_arca"
    / "resources"
    / "templates"
    / "builtin"
)


def builtin_payload(template_id: str) -> dict:
    path = BUILTIN_DIR / f"{template_id}.1.json"
    return json.loads(path.read_text(encoding="utf-8"))


class ViewVocabularyTests(unittest.TestCase):
    """view 作为第三支谱系根的受控词汇口径（M3-A 从 test_view_lineage 移植）。"""

    def test_view_is_third_lineage_root(self):
        self.assertEqual(
            features_mod.FEATURE_ORDER,
            ("topic", "task", "view", "interactive", "survey", "material", "app"),
        )
        self.assertEqual(
            features_mod.contracted_sections(["view"]),
            ("view-definition", "view-outputs"),
        )
        self.assertEqual(features_mod.FEATURE_DEPENDS["view"], ())
        self.assertEqual(features_mod.dependency_issues(["view"]), [])
        self.assertEqual(features_mod.lineage_prefix("view"), "view")
        for label in sorted(FORMATS):
            self.assertNotIn(label, features_mod.FEATURE_ORDER)

    def test_app_is_fourth_lineage_root(self):
        # 1.6.0：app 是第四支谱系根（标签在受控词汇末位；前缀 app-）
        self.assertEqual(features_mod.FEATURE_ORDER[-1], "app")
        self.assertEqual(
            features_mod.FEATURE_SECTIONS["app"], ("app-entry", "app-contract")
        )
        self.assertEqual(
            features_mod.contracted_sections(["app"]), ("app-entry", "app-contract")
        )
        self.assertEqual(features_mod.FEATURE_DEPENDS["app"], ())
        self.assertEqual(features_mod.dependency_issues(["app"]), [])
        self.assertEqual(features_mod.lineage_prefix("app"), "app")
        self.assertIn("app", features_mod.ANCHOR_LABELS)
        self.assertEqual(
            features_mod.FEATURE_SECTION_TITLES["app-entry"], "启动入口"
        )
        self.assertEqual(
            features_mod.FEATURE_SECTION_TITLES["app-contract"], "只读契约"
        )

    def test_anchor_parts_are_single_sourced(self):
        from study_arca.entity import page as page_mod

        expected = frozenset(features_mod.anchored_parts())
        self.assertIn("view-definition", expected)
        self.assertIn("view-outputs", expected)
        self.assertEqual(entity_instantiate.ANCHOR_PARTS, expected)
        self.assertEqual(page_mod.ANCHOR_PARTS, expected)


class ViewSessionTests(NarrativeWorkspaceTest):
    """view 是 session：前缀 / 嵌套 / 被 cite / 组件挂载（不含归档语义）。"""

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

    def test_section_can_cite_view_session(self):
        view = self.new_view()
        section_payload = self.new_entity(
            "section",
            title="发布编排",
            slug="release-rack",
            cites=[{"kind": "session", "id": view["session_id"], "note": "收纳视图交付"}],
        )
        card = section_payload["card"]
        self.assertEqual(
            card["cites"],
            [{"kind": "session", "id": view["session_id"], "note": "收纳视图交付"}],
        )
        report = check_mod.check_entity(self.entity_ref(section_payload))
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
        listed = query_mod.list_sessions(self.project)
        self.assertEqual([row["session_id"] for row in listed["sessions"]], [view["session_id"]])


if __name__ == "__main__":
    unittest.main()
