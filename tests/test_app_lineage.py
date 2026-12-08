"""A1 验收：app 谱系（schema 标签 + 内置模板 + app- 前缀）。

护栏：

- 受控词汇：`app` 在 `FEATURE_ORDER` 末位，段落契约 = `app-entry` + `app-contract`，无依赖；
- part 白名单：`PART_RE` 接受 `app-entry` / `app-contract`，仍拒绝下划线形态；
- id 前缀：`app-` 可解析为 session；`application-` 不是合法前缀（命名一致性）；
- 内置模板成对：`ftl-app`（feature，不可直接实例化）+ `stp-app`（entry，features 组合）；
- 实例化：`app-` 前缀、卡 `features==["app"]`、页内两锚点在、check 通过；
- 删锚点 → check 的 features 项 warn（段落契约）；
- app session 可挂网络；叙事级 section 可 cites app session。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.entity import check as check_mod
from study_arca.entity import query as query_mod
from study_arca.entity.errors import NarrativeError
from study_arca.network import ops as network_ops
from study_arca.templates import parts as parts_mod
from study_arca.templates import template as template_mod

BUILTIN_DIR = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "study_arca"
    / "resources"
    / "templates"
    / "builtin"
)


def builtin_payload(template_id: str) -> dict:
    return json.loads((BUILTIN_DIR / f"{template_id}.1.json").read_text(encoding="utf-8"))


class AppSchemaTests(unittest.TestCase):
    """纯 schema 口径（不起工作区）。"""

    def test_part_re_allows_app_sections(self):
        self.assertTrue(parts_mod.PART_RE.match("app-entry"))
        self.assertTrue(parts_mod.PART_RE.match("app-contract"))
        self.assertIsNone(parts_mod.PART_RE.match("app_entry"))
        self.assertIsNone(parts_mod.PART_RE.match("app.entry"))

    def test_app_prefix_is_a_session_id_but_application_is_not(self):
        self.assertTrue(refs.SESSION_ID_RE.match("app-20261207-demo"))
        self.assertTrue(refs.ENTITY_ID_RE.match("app-20261207-demo"))
        self.assertIsNone(refs.SESSION_ID_RE.match("application-20261207-demo"))
        self.assertIsNone(refs.SESSION_ID_RE.match("app_20261207-demo"))
        self.assertEqual(refs.entity_kind_for_id("app-20261207-demo"), "session")

    def test_app_default_titles_land_in_template_layer(self):
        self.assertEqual(template_mod.DEFAULT_TITLES["app-entry"], "启动入口")
        self.assertEqual(template_mod.DEFAULT_TITLES["app-contract"], "只读契约")

    def test_builtin_app_template_pair(self):
        feature = template_mod.parse_template(builtin_payload("ftl-app"))
        self.assertEqual((feature.role, feature.tag), ("feature", "app"))
        self.assertEqual(
            [section.part for section in feature.sections],
            ["app-entry", "app-contract"],
        )
        self.assertEqual(feature.allowed_child_templates, ())

        entry = template_mod.parse_template(builtin_payload("stp-app"))
        self.assertEqual((entry.role, entry.tag), ("entry", "app"))
        self.assertEqual(entry.features, ("ftl-app@1",))
        self.assertEqual(
            [section.part for section in entry.sections],
            ["abstract", "body", "archive"],
        )
        self.assertEqual(entry.allowed_child_templates, ())


class AppSessionTests(NarrativeWorkspaceTest):
    """真跑 instantiate：app- 前缀 / 段落锚点 / 网络 / 跨级引用。"""

    def setUp(self) -> None:
        super().setUp()
        for template_id in ("ftl-app", "stp-app"):
            self.register(builtin_payload(template_id), level="arca")
        self.app = self.instantiate(
            template_id="stp-app", title="演示应用", slug="demo-app"
        )
        self._write_app_contract()

    def _write_app_contract(self, **overrides) -> Path:
        """写一份合法启动契约：A2a 起 check 会校验 `__src__/app.json`。"""

        contract = {
            "schema": "sa.app/1",
            "app_id": self.app["session_id"],
            "entry": {
                "kind": "python",
                "command": ["python", "main.py"],
                "cwd": ".",
            },
            "write_scope": "cache-only",
        }
        contract.update(overrides)
        target = Path(self.app["entity_ref"]) / "__src__" / "app.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(contract, ensure_ascii=False), encoding="utf-8")
        return target

    def app_ref(self):
        return self.session_ref(self.app)

    def test_app_session_prefix_and_layout(self):
        root = Path(self.app["entity_ref"])
        self.assertEqual(self.app["session_id"], "app-20261130-demo-app")
        self.assertTrue((root / "__page__.json").is_file())
        self.assertTrue((root / "__index__.md").is_file())
        self.assertTrue((root / "__files__").is_dir())
        # 布局 v2：旧名（page.json / index.md / files/）不得出现
        self.assertFalse((root / "files").exists())
        self.assertFalse((root / "index.md").exists())
        self.assertFalse((root / "page.json").exists())

    def test_card_features_and_parts(self):
        card = self.app["card"]
        self.assertEqual(card["features"], ["app"])
        self.assertIn("app-entry", card["parts"])
        self.assertIn("app-contract", card["parts"])
        self.assertEqual(card["parts"]["app-entry"]["section"], "app-entry")
        self.assertEqual(card["parts"]["app-contract"]["section"], "app-contract")

    def test_body_carries_both_anchor_literals(self):
        body = (Path(self.app["entity_ref"]) / "__index__.md").read_text(encoding="utf-8")
        self.assertIn("{#app-entry}", body)
        self.assertIn("{#app-contract}", body)
        self.assertIn("启动入口", body)
        self.assertIn("只读契约", body)

    def test_check_entity_is_ok(self):
        report = check_mod.check_entity(self.app_ref())
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))
        features_item = next(
            item for item in report["checks"] if item["name"] == "features"
        )
        self.assertEqual(features_item["status"], "ok")

    def test_removing_anchor_warns_in_check(self):
        index = Path(self.app["entity_ref"]) / "__index__.md"
        text = index.read_text(encoding="utf-8").replace("{#app-contract}", "")
        index.write_text(text, encoding="utf-8")
        report = check_mod.check_entity(self.app_ref())
        item = next(check for check in report["checks"] if check["name"] == "features")
        self.assertEqual(item["status"], "warn")
        self.assertIn("app-contract", item["detail"])
        self.assertIn("锚点", item["detail"])

    def test_feature_template_cannot_be_instantiated(self):
        with self.assertRaises(NarrativeError) as ctx:
            self.instantiate(template_id="ftl-app", title="不该建", slug="nope")
        self.assertIn("特征模板", str(ctx.exception))

    def test_app_session_is_listed_with_app_feature(self):
        listed = query_mod.list_sessions(self.project)
        rows = {row["session_id"]: row for row in listed["sessions"]}
        self.assertIn("app-20261130-demo-app", rows)

    def test_app_session_can_host_network(self):
        payload = network_ops.init_network(self.app_ref())
        self.assertEqual(payload["network_id"], "net-20261130-demo-app")
        self.assertTrue(self.app_ref().network_path.is_file())

    def test_section_can_cite_app_session(self):
        section_payload = self.new_entity(
            "section",
            title="发布编排",
            slug="app-rack",
            cites=[
                {
                    "kind": "session",
                    "id": self.app["session_id"],
                    "note": "引用应用会话",
                }
            ],
        )
        card = section_payload["card"]
        self.assertEqual(
            card["cites"],
            [
                {
                    "kind": "session",
                    "id": self.app["session_id"],
                    "note": "引用应用会话",
                }
            ],
        )
        report = check_mod.check_entity(self.entity_ref(section_payload))
        cites_item = next(item for item in report["checks"] if item["name"] == "cites")
        self.assertEqual(cites_item["status"], "ok", cites_item)


if __name__ == "__main__":
    unittest.main()
