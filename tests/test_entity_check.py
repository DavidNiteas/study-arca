"""实例完整性体检（P3.2 ③）：`sa <entity> check` / `sa project check`。

护栏逐项独立可红（其余项保持绿，证明是该项在报）：

| 用例 | 弄坏什么 | 期望 |
|---|---|---|
| 干净实体 | — | 七项全 ok |
| 手改卡 | 直接追加字节（不改 manifest） | `card_file_hash` fail |
| 删引用目标 | 删掉被 cite 的 session 目录 | `cites` fail |
| 坏网络 | 手写悬空边 | `network` fail |
| 模板覆盖 | 同版本 `--force` 覆盖 | `template` warn |
| 落点缺失 | 受管改写卡里的 page_id | `parts` warn |
| 缺切片 | 删掉卡已声明的 v1.json | `archive_chain` fail |
| 孤儿切片 | 复制出 v9.json | `archive_chain` warn |
| 卡不可读 | 写成坏 JSON | `card_schema` fail + 其余 skipped |

另两条总纲：`check` **只读**（整树字节不变）；项目级汇总按 kind/状态计数。
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from study_arca.entity import _substrate
from study_arca.entity import card as card_mod
from study_arca.entity import check as check_mod


class CheckTest(NarrativeWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.session_payload = self.new_session(title="会话", slug="src")
        self.session = self.entity_ref(self.session_payload)
        self.section_payload = self.new_entity(
            "section", title="第一节", slug="sec", cites=[{"kind": "session", "id": self.session.entity_id}]
        )
        self.section = self.entity_ref(self.section_payload)

    # -- 工具 ---------------------------------------------------------------

    def item(self, report: dict, name: str) -> dict:
        for check in report["checks"]:
            if check["name"] == name:
                return check
        raise AssertionError(f"报告里没有 {name}：{[c['name'] for c in report['checks']]}")

    def statuses(self, report: dict) -> dict[str, str]:
        return {check["name"]: check["status"] for check in report["checks"]}

    def tree_bytes(self, root: Path) -> dict[str, bytes]:
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    def edit_card(self, entity, mutate) -> None:
        card = card_mod.load_card(entity)
        mutate(card)
        card_mod.write_card(entity, card)

    # -- 干净 ---------------------------------------------------------------

    def test_clean_entity_is_all_ok(self):
        report = check_mod.check_entity(self.section)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(
            set(self.statuses(report)),
            {
                "card_schema",
                "card_file_hash",
                "parts",
                "cites",
                "network",
                "template",
                        "features",
                "component_lifecycle",
                "legacy_archive_input",
            },
        )
        for name, status in self.statuses(report).items():
            self.assertEqual(status, "ok", f"{name}: {self.item(report, name)['detail']}")
        self.assertEqual(report["kind"], "section")

    def test_legacy_archive_input_is_warn(self):
        space = self.project.space_ref
        _model, page_paths = _substrate.load_model(space)
        rel = _substrate.rel_posix(space.root, self.section.root)
        page_id = next(pid for pid, path in page_paths.items() if path == rel)
        card = card_mod.load_card(self.section)
        card["lifecycle_inputs"]["archived_at"] = "2026-01-01T00:00:00+00:00"
        _substrate.put_file(
            space,
            page_id=page_id,
            filename="section.json",
            payload=(json.dumps(card, ensure_ascii=False, indent=2) + "\n").encode(),
            media_type="application/json",
        )
        report = check_mod.check_entity(self.section)
        item = self.item(report, "legacy_archive_input")
        self.assertEqual(item["status"], "warn")
        self.assertIn("git commit", item["detail"])
        self.assertEqual(report["status"], "warn")

    def test_session_without_network_is_ok(self):
        report = check_mod.check_entity(self.session)
        self.assertEqual(self.statuses(report)["network"], "ok")
        self.assertIn("无迷你网络", self.item(report, "network")["detail"])

    # -- 每项独立可红 -------------------------------------------------------

    def test_hand_edited_card_fails_managed_hash(self):
        path = self.section.card_path
        path.write_bytes(path.read_bytes() + b"\n")
        report = check_mod.check_entity(self.section)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(self.statuses(report)["card_file_hash"], "fail")
        self.assertIn("手改", self.item(report, "card_file_hash")["detail"])
        # 其它项保持绿（证明是这一项在报）
        self.assertEqual(self.statuses(report)["cites"], "ok")
        self.assertEqual(self.statuses(report)["parts"], "ok")

    def test_deleted_cite_target_fails_cites(self):
        shutil.rmtree(self.session.root)
        report = check_mod.check_entity(self.section)
        self.assertEqual(report["status"], "fail")
        cites = self.item(report, "cites")
        self.assertEqual(cites["status"], "fail")
        self.assertIn("不存在", cites["detail"])
        self.assertTrue(cites["issues"])

    def test_broken_network_fails_network_item(self):
        from study_arca.network import ops as network_ops

        network_ops.init_network(self.session)
        payload = json.loads(self.session.network_path.read_text(encoding="utf-8"))
        payload["edges"] = [
            {
                "edge_id": "edge_bad",
                "rel": "basis",
                "from": "n-missing-a",
                "to": "n-missing-b",
                "note": None,
                "created_at": "2026-11-30T00:00:00+00:00",
            }
        ]
        self.session.network_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        report = check_mod.check_entity(self.session)
        self.assertEqual(self.statuses(report)["network"], "fail")
        self.assertEqual(report["status"], "fail")

    def test_template_overwrite_warns_template_item(self):
        from session_support import template_data
        from study_arca.templates import registry as template_registry
        from study_arca.templates import template as template_mod

        changed = template_data(description="改写后的指引")
        template_registry.TemplateRegistry(project=self.project).register(
            template_mod.parse_template(changed), force=True
        )
        report = check_mod.check_entity(self.session)
        self.assertEqual(self.statuses(report)["template"], "warn")
        self.assertEqual(report["status"], "warn")
        self.assertEqual(self.item(report, "template")["drift"]["drift"], "content_drift")


class CheckPartsAndArchiveTests(CheckTest):
    def test_missing_part_page_is_warn(self):
        def mutate(card):
            first = next(iter(card["parts"]))
            card["parts"][first]["page_id"] = "page_missing_forever"

        self.edit_card(self.section, mutate)
        report = check_mod.check_entity(self.section)
        parts = self.item(report, "parts")
        self.assertEqual(parts["status"], "warn")
        self.assertTrue(parts["missing"])
        self.assertEqual(self.statuses(report)["card_file_hash"], "ok")

    def test_unreadable_card_skips_dependent_items(self):
        self.section.card_path.write_text("{ not json", encoding="utf-8")
        report = check_mod.check_entity(self.section)
        statuses = self.statuses(report)
        self.assertEqual(statuses["card_schema"], "fail")
        for name in (
            "cites",
            "network",
            "template",
                "card_file_hash",
            "features",
            "component_lifecycle",
            "legacy_archive_input",
        ):
            self.assertEqual(statuses[name], "skipped", name)
        self.assertEqual(report["status"], "fail")


class CheckReadOnlyTests(CheckTest):
    def test_check_does_not_write(self):
        before = self.tree_bytes(self.project.space_ref.root)
        check_mod.check_entity(self.section)
        check_mod.check_entity(self.session)
        check_mod.check_project(self.project)
        after = self.tree_bytes(self.project.space_ref.root)
        self.assertEqual(before, after, "体检必须只读（整棵 Space 字节不变）")

    def test_project_check_aggregates_and_counts(self):
        for kind in ("chapter", "book"):
            self.new_entity(kind, title=f"{kind}实体", slug=f"agg-{kind}")
        # 弄坏一个：让 section 的 cites 指向被删的 session
        shutil.rmtree(self.session.root)
        report = check_mod.check_project(self.project)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["space"]["status"], "ok")
        self.assertEqual(report["counts"]["fail"], 1)
        self.assertEqual(report["counts"]["ok"], 2)
        self.assertEqual(report["by_kind"]["section"]["fail"], 1)
        self.assertNotIn("session", report["by_kind"])  # session 已删除，不再有该行
        self.assertEqual(
            {row["kind"] for row in report["entities"]},
            {"section", "chapter", "book"},
        )

    def test_report_lines_are_human_readable(self):
        report = check_mod.check_entity(self.session)
        lines = check_mod.report_lines(report)
        self.assertTrue(lines[0].startswith("== session "))
        self.assertTrue(any(line.strip().startswith("✓") for line in lines))
        project_report = check_mod.check_project(self.project)
        self.assertTrue(check_mod.report_lines(project_report)[0].startswith("== project "))


if __name__ == "__main__":
    unittest.main()
