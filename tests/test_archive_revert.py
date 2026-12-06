"""归档回拨（P3.2 ②）：`versions --revert vN` = **追加式**重新声明旧版本可用。

裁定（施工报告 §2）：回拨写成新版本 `vN+1`（内容 = 目标版本的冻结副本，
`reverted_from = vN`），`current` 前移；**不删切片、不改历史版本号**。

护栏：

- 追加式：`versions` 只增，v1/v2 的切片字节不变，`current` 指向新版本；
- 内容 = 目标版本（节点/边/快照凭证逐项相等），`reverted_from` 自证回拨来源；
- 拒绝：回拨到 current、回拨到不存在的版本、切片结构自指；
- **引用方不联动**：target 网络字节不变、`forked_from.archive_version` 不变、漂移报告不变。
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from network_support import FIXED_TS, NetworkWorkspaceTest
from narrative_support import narrative_template as make_narrative_template
from session_support import template_data

from study_arca import refs
from study_arca.cli import main
from study_arca.entity.errors import ArchiveError
from study_arca.network import ops as network_ops
from study_arca.narrative import instantiate as narrative_instantiate
from study_arca.session import archive as archive_mod
from study_arca.session import card as card_mod
from study_arca.templates import registry as template_registry
from study_arca.templates import template as template_mod

#: 回拨声明的时间戳（与发布错开，便于断言「新版本是新声明」）
REVERT_TS = "2026-12-01T03:00:00+00:00"


class RevertSeedTest(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.basis = self.add("source", "论文A")
        self.conclusion = self.add(
            "structured", "结论1", props={"part": "body.conclusions"}
        )
        self.link("basis", self.conclusion, self.basis)
        self.v1 = archive_mod.publish(self.session, note="v1 结论", created_at=FIXED_TS)
        self.later = self.add("gap", "后来发现的研究缺口")
        self.v2 = archive_mod.publish(self.session, note="v2 结论", created_at=FIXED_TS)

    def slice_json(self, version: str, entity=None) -> dict:
        path = (entity or self.session).archive_slice_path(version)
        return json.loads(path.read_text(encoding="utf-8"))

    def card(self, entity=None) -> dict:
        return card_mod.load_card(entity or self.session)


class RevertSemanticsTests(RevertSeedTest):
    def test_revert_appends_new_version_and_moves_current(self):
        payload = archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        self.assertEqual(payload["reverted_from"], "v1")
        self.assertEqual(payload["version"], "v3")
        self.assertEqual(payload["previous_current"], "v2")
        self.assertEqual(payload["current"], "v3")
        self.assertEqual(payload["versions"], ["v1", "v2", "v3"])

        card = self.card()
        self.assertEqual(card["archive"]["versions"], ["v1", "v2", "v3"])
        self.assertEqual(card["archive"]["current"], "v3")
        for version in ("v1", "v2", "v3"):
            self.assertTrue(
                self.session.archive_slice_path(version).is_file(),
                f"{version} 切片必须都在（回拨不删历史）",
            )

    def test_revert_content_equals_target_version(self):
        archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        source = self.slice_json("v1")
        reverted = self.slice_json("v3")
        self.assertEqual(reverted["nodes"], source["nodes"])
        self.assertEqual(reverted["edges"], source["edges"])
        self.assertEqual(reverted["selection"], source["selection"])
        self.assertEqual(reverted["parts"], source["parts"])
        self.assertEqual(reverted["template"], source["template"])
        self.assertEqual(
            reverted["snapshot_id"],
            source["snapshot_id"],
            "回拨声明的就是目标版本那份内容：快照凭证复用（重新拍快照会拍下当前树，语义相反）",
        )
        self.assertEqual(reverted["snapshot_scope"], source["snapshot_scope"])
        self.assertEqual(reverted["created_at"], REVERT_TS)
        self.assertNotEqual(reverted["created_at"], source["created_at"])

    def test_revert_history_is_untouched(self):
        before = self.session.archive_slice_path("v1").read_bytes()
        before_v2 = self.session.archive_slice_path("v2").read_bytes()
        archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        self.assertEqual(self.session.archive_slice_path("v1").read_bytes(), before)
        self.assertEqual(self.session.archive_slice_path("v2").read_bytes(), before_v2)

    def test_revert_default_note_declares_intent(self):
        payload = archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        self.assertIn("v1", payload["note"])
        self.assertIn("v1", self.slice_json("v3")["note"])
        custom = archive_mod.revert(self.session, "v2", note="客户要求回到 v2")
        self.assertEqual(self.slice_json(custom["version"])["note"], "客户要求回到 v2")

    def test_revert_keeps_card_consistent(self):
        archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        report = archive_mod.versions(self.session)
        self.assertTrue(report["consistent"])
        self.assertEqual(report["current"], "v3")
        self.assertEqual(report["missing_slices"], [])
        self.assertEqual(report["orphan_slices"], [])
        self.assertEqual(report["invalid"], [])

    def test_revert_refuses_current_version(self):
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.revert(self.session, "v2")
        self.assertIn("已经是当前版本", str(caught.exception))

    def test_revert_refuses_unknown_version(self):
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.revert(self.session, "v9")
        self.assertIn("版本链里没有", str(caught.exception))

    def test_revert_to_previous_after_multiple_rounds(self):
        archive_mod.revert(self.session, "v1", created_at=REVERT_TS)  # v3 ← v1
        archive_mod.revert(self.session, "v2", created_at=REVERT_TS)  # v4 ← v2
        card = self.card()
        self.assertEqual(card["archive"]["versions"], ["v1", "v2", "v3", "v4"])
        self.assertEqual(card["archive"]["current"], "v4")
        self.assertEqual(self.slice_json("v4")["reverted_from"], "v2")
        self.assertEqual(
            self.slice_json("v4")["snapshot_id"], self.slice_json("v2")["snapshot_id"]
        )

    def test_revert_keeps_archived_lifecycle(self):
        payload = archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        self.assertEqual(payload["lifecycle"], "archived")
        card = self.card()
        self.assertEqual(
            card["lifecycle_inputs"]["archived_at"],
            FIXED_TS,
            "既有 archived_at 保留首次归档时间（回拨不是重新归档）",
        )

    def test_slice_validation_rejects_self_reference(self):
        archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        data = self.slice_json("v3")
        tampered = copy.deepcopy(data)
        tampered["reverted_from"] = "v3"
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.validate_slice(tampered)
        self.assertIn("不能指向自身版本", str(caught.exception))

        bad = copy.deepcopy(data)
        bad["reverted_from"] = "first"
        with self.assertRaises(ArchiveError):
            archive_mod.validate_slice(bad)


class RevertNarrativeKindTests(RevertSeedTest):
    def _section(self):
        registry = template_registry.TemplateRegistry(project=self.project)
        registry.register(
            template_mod.parse_template(make_narrative_template("section"))
        )
        payload = narrative_instantiate.instantiate(
            self.project,
            kind="section",
            template_id="ntl-section",
            title="第一节",
            slug="rev",
        )
        return refs.resolve_entity(payload["entity_id"], project=self.project)

    def test_revert_works_for_narrative_entity(self):
        section = self._section()
        archive_mod.publish(section, note="v1", created_at=FIXED_TS)
        archive_mod.publish(section, note="v2", created_at=FIXED_TS)
        payload = archive_mod.revert(section, "v1", created_at=REVERT_TS)
        self.assertEqual(payload["kind"], "section")
        self.assertEqual(payload["version"], "v3")
        self.assertEqual(payload["reverted_from"], "v1")
        self.assertEqual(self.slice_json("v3", section)["entity_kind"], "section")


class RevertCitationDecouplingTests(RevertSeedTest):
    """引用方联动护栏：回拨/前移只动源卡的 current，target 网络一个字节都不改。"""

    def setUp(self) -> None:
        super().setUp()
        self.section = self._cited_section()

    def _cited_section(self):
        registry = template_registry.TemplateRegistry(project=self.project)
        registry.register(
            template_mod.parse_template(make_narrative_template("section"))
        )
        payload = narrative_instantiate.instantiate(
            self.project, kind="section", template_id="ntl-section", title="引用节", slug="cite"
        )
        section = refs.resolve_entity(payload["entity_id"], project=self.project)
        network_ops.init_network(section, created_at=FIXED_TS)
        archive_mod.cite(
            section, refs.ArchiveRef(self.session, "v1"), forked_at=FIXED_TS
        )
        return section

    def test_revert_does_not_touch_citations(self):
        before = self.section.network_path.read_bytes()
        forked_before = [
            node["forked_from"]
            for node in json.loads(before.decode("utf-8"))["nodes"]
            if node.get("forked_from")
        ]
        self.assertTrue(forked_before)
        self.assertEqual({item["archive_version"] for item in forked_before}, {"v1"})

        archive_mod.revert(self.session, "v1", created_at=REVERT_TS)

        after = self.section.network_path.read_bytes()
        self.assertEqual(after, before, "回拨不得改动引用方网络的字节")
        forked_after = [
            node["forked_from"]
            for node in json.loads(after.decode("utf-8"))["nodes"]
            if node.get("forked_from")
        ]
        self.assertEqual(forked_after, forked_before, "引用坐标（含版本）不变")

    def test_cite_after_revert_still_reads_declared_version(self):
        payload = archive_mod.revert(self.session, "v1", created_at=REVERT_TS)
        self.assertEqual(payload["version"], "v3")
        second = self._new_section("二次引用", "cite2")
        cited = archive_mod.cite(
            second, refs.ArchiveRef(self.session, "v3"), forked_at=FIXED_TS
        )
        # 回拨后新版本 v3 = v1 内容：从 v3 引用拿到的节点集合与 v1 一致
        self.assertEqual(
            sorted(cited["source_node_ids"]),
            sorted(node["node_id"] for node in self.slice_json("v1")["nodes"]),
        )
        self.assertEqual(cited["source_version"], "v3")

    def _new_section(self, title: str, slug: str):
        payload = narrative_instantiate.instantiate(
            self.project, kind="section", template_id="ntl-section", title=title, slug=slug
        )
        section = refs.resolve_entity(payload["entity_id"], project=self.project)
        network_ops.init_network(section, created_at=FIXED_TS)
        return section


class RevertCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(self.cache)}, clear=False)
        env.start()
        self.addCleanup(env.stop)

        self.arca_root = self.root / "arca"
        self.space_root = self.arca_root / "research"
        self.run_ok(["arca", "init", str(self.arca_root), "--name", "demo"])
        self.run_ok(["space", "create", str(self.arca_root), "--name", "research"])
        payload = self.run_ok(
            ["project", "new", str(self.space_root), "--title", "Demo", "--slug", "demo"]
        )
        self.project_root = self.space_root / payload["project_id"]
        path = self.root / "tpl.json"
        path.write_text(json.dumps(template_data(), ensure_ascii=False), encoding="utf-8")
        self.run_ok(["template", "register", str(self.project_root), "--file", str(path)])
        created = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "源",
                "--slug",
                "src",
            ]
        )
        self.session_dir = Path(created["session_ref"])

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_ok(self, argv: list[str]) -> dict:
        code, out, err = self.run_cli(argv)
        self.assertEqual(code, 0, err)
        return self.single_json(out)

    def single_json(self, text: str) -> dict:
        line = text.strip()
        self.assertEqual(line.count("\n"), 0, f"新 CLI 输出必须是单行 JSON：{line!r}")
        return json.loads(line)

    def test_versions_revert_cli(self):
        self.run_ok(["session", "archive", str(self.session_dir), "--note", "v1"])
        self.run_ok(["session", "archive", str(self.session_dir), "--note", "v2"])
        payload = self.run_ok(
            ["session", "versions", str(self.session_dir), "--revert", "v1"]
        )
        self.assertEqual(payload["status"], "committed")
        self.assertEqual(payload["command"], "session versions")
        self.assertEqual(payload["reverted_from"], "v1")
        self.assertEqual(payload["version"], "v3")
        self.assertEqual(payload["current"], "v3")

        report = self.run_ok(["session", "versions", str(self.session_dir)])
        self.assertEqual(report["current"], "v3")
        self.assertEqual(report["versions"], ["v1", "v2", "v3"])
        self.assertTrue(report["consistent"])

    def test_versions_revert_unknown_exits_2(self):
        self.run_ok(["session", "archive", str(self.session_dir)])
        code, out, err = self.run_cli(
            ["session", "versions", str(self.session_dir), "--revert", "v7"]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("版本链里没有", err)


if __name__ == "__main__":
    unittest.main()
