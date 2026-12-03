"""P4.3 核心护栏：两 golden 全量语义 apply → 真实产出（首次全量实战）。

与 :mod:`tests.test_migrate_real` 的分工：

- ``test_migrate_real`` 用**截断**的分组（每组 1–2 条）快速回归两阶段 apply 的机制；
- 本文件跑**全量 857 条记录**（两 golden 全部组、全部 per_record），验证真实规模下
  实体/追加/材料/别名/父链/网络节点/体检全部成立——P4.3 的核心护栏。

**preserved-bytes 不在此复制**（16 棵树 694.9 MiB / 2281 文件）：本测试用
``include_preserved=False``，改为断言方案的 preserved 清单与 fixture 原件一一对得上；
字节层复制由 :mod:`test_migrate_preserve`（原语）与 P4.4 L3 验收承担。这样全套测试
仍在单成员 900s 超时内（本文件约 7–8 分钟），且不把 0.7 GB 级写放大带进每次回归。
"""

from __future__ import annotations

import copy
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from study_arca import arca as arca_ops, refs
from study_arca.entity import card as card_mod
from study_arca.migrate.alias import AliasTable
from study_arca.migrate.apply import apply
from study_arca.migrate.plan import plan
from study_arca.migrate.report import validate_report
from study_arca.migrate.v0 import scan

DEV_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = DEV_ROOT / "_fixtures"
FUNGICIDE = "p-20261020-ag-fungicide"
METAENGINE = "MetaEngine-checkpoint-report-20261103"
_CACHE: dict[str, object] = {}


def _snapshot() -> dict:
    if "snapshot" not in _CACHE:
        _CACHE["snapshot"] = scan(FIXTURES).to_dict()
    return _CACHE["snapshot"]  # type: ignore[return-value]


def _full_plan() -> dict:
    if "plan" not in _CACHE:
        _CACHE["plan"] = plan(_snapshot()).to_dict()
    return _CACHE["plan"]  # type: ignore[return-value]


@unittest.skipUnless(FIXTURES.is_dir(), "需要 _fixtures/（P4.0 冻结物）")
class GoldenFullApplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.cache = cls.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(cls.cache)}, clear=False)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(cls.tmp.cleanup)

        cls.plan_data = copy.deepcopy(_full_plan())
        arca_ops.init_arca(cls.root / "arca", name="p43", cache_path=cls.cache)
        arca_ops.create_space(cls.root / "arca", name="research", cache_path=cls.cache)
        cls.space = refs.resolve_space(str(cls.root / "arca" / "research"))
        cls.result = apply(
            cls.plan_data, FIXTURES, cls.space, include_preserved=False
        )
        cls.report = cls.result.to_dict()
        cls.projects = {
            item["v0_project_id"]: refs.resolve_project(cls.space.root / item["project_id"])
            for item in cls.report["projects"]
        }

    # -- 方案层：857 条全部分组、零低置信度 --------------------------------

    def test_plan_covers_all_857_records(self):
        coverage = self.plan_data["coverage"]
        self.assertEqual(coverage["records_total"], 857)
        self.assertEqual(coverage["records_covered"], 857)
        self.assertEqual(coverage["records_low_confidence"], 0)
        self.assertEqual(coverage["groups"], 35)
        self.assertEqual(coverage["preserved_trees"], 16)
        self.assertTrue(coverage["complete"])

    def test_preserved_plan_matches_fixture_trees(self):
        preserved = self.plan_data["preserved"]
        self.assertEqual(len(preserved), 16)
        labels = {entry["label"] for entry in preserved}
        self.assertTrue(
            {
                "v0-report",
                "v0-deliverables",
                "v0-publish",
                "v0-notes",
                "v0-dev",
                "v0-dialect",
                "v0-outputs-legacy",
            }.issubset(labels)
        )
        self.assertEqual(sum(entry["file_count"] for entry in preserved), 2281)
        for entry in preserved:
            source = FIXTURES / entry["project_id"] / entry["source_dir"]
            self.assertTrue(source.is_dir(), source)
            self.assertGreater(entry["bytes"], 0)

    # -- 报告层 -----------------------------------------------------------

    def test_report_valid_and_complete(self):
        self.assertEqual(validate_report(self.report), [])
        totals = self.report["totals"]
        self.assertEqual(totals["records_total"], 857)
        # include_preserved=False：MetaEngine 的 outputs-legacy 39 + dialect 1 不进语义落盘
        self.assertEqual(totals["records_excluded_preserved"], 40)
        self.assertEqual(totals["records_accounted"], 817)
        self.assertTrue(totals["records_complete"])
        self.assertEqual(totals["entities_created"], 194)
        self.assertEqual(totals["appends"], 330)
        self.assertEqual(totals["materials"], 302)
        # P4.5：47 篇语义文档 + 2 个 project.json + 43 个 structures（16.0 MB）
        self.assertEqual(totals["documents"], 92)
        self.assertEqual(totals["preserved_trees"], 0)
        self.assertEqual(len(self.plan_data["documents"]), 92)

    def test_per_project_reconciliation(self):
        by_v0 = {item["v0_project_id"]: item for item in self.report["projects"]}
        expectations = {
            FUNGICIDE: (502, 0, 62, 221, 224, 63),
            METAENGINE: (355, 40, 132, 109, 78, 29),
        }
        for v0_id, (records, excluded, entities, appends, materials, documents) in expectations.items():
            reconciliation = by_v0[v0_id]["reconciliation"]
            self.assertEqual(reconciliation["records_total"], records)
            self.assertEqual(reconciliation["records_excluded_preserved"], excluded)
            self.assertEqual(reconciliation["records_accounted"], records - excluded)
            self.assertEqual(reconciliation["entities_created"], entities)
            self.assertEqual(reconciliation["appends"], appends)
            self.assertEqual(reconciliation["materials"], materials)
            self.assertEqual(reconciliation["documents"], documents)
            self.assertEqual(reconciliation["unmapped"], [])
            self.assertTrue(reconciliation["records_complete"])
            self.assertEqual(by_v0[v0_id]["low_confidence"], [])

    def test_degradations_carried_through(self):
        degradations = {item["id"] for item in self.report["degradations"]}
        self.assertTrue({"D1", "D2", "D3", "D4", "D7", "D14"}.issubset(degradations))
        # P4.5 B：D17 可再生 / D18 脚本退役 / D19 冷存储指针 / D20 脚手架登记
        self.assertTrue({"D17", "D18", "D19", "D20"}.issubset(degradations))
        self.assertEqual(len(self.report["degradations"]), 20)
        self.assertEqual(self.report["low_confidence"], [])

    # -- 身份层：alias 覆盖全部可识别记录 --------------------------------

    def test_alias_covers_every_plan_record(self):
        checked = 0
        for plan_project in self.plan_data["projects"]:
            v0_id = plan_project["project_id"]
            table = AliasTable.load(self.projects[v0_id])
            for group in self.plan_data["groups"]:
                if group["project_id"] != v0_id:
                    continue
                if group["target"]["mode"] == "preserved":
                    # include_preserved=False：这两组 40 条只登记在报告的 preserved 台账里
                    continue
                for item in group["per_record"]:
                    checked += 1
                    entry = table.get(item["domain"], item["legacy_id"])
                    if item["domain"] == "project" and entry is None:
                        # P2-3：项目 alias 以 v0 目录 id 登记（MetaEngine 目录名 ≠ project.json id）
                        entry = table.get("project", v0_id)
                    self.assertIsNotNone(
                        entry,
                        f"{v0_id}:{item['domain']}:{item['legacy_id']} 缺 alias",
                    )
                    self.assertTrue(entry["new_ref"])
        self.assertEqual(checked, 817)

    def test_alias_targets_exist_on_disk(self):
        for v0_id, project in self.projects.items():
            existing = {
                root.name
                for kind in ("session", "section", "chapter", "book")
                for root in refs.iter_entity_dirs(project.root, kind)
            }
            table = AliasTable.load(project)
            for entry in table.entries:
                if entry["kind"] == "project":
                    continue
                target = entry["new_ref"]
                if target.startswith(("ses-", "task-", "sec-", "ch-", "bk-")):
                    self.assertIn(
                        target, existing, f"{v0_id}: alias {entry['legacy_id']} → {target} 不存在"
                    )

    # -- 业务层：父链、正文载荷、网络节点 --------------------------------

    def test_question_parent_chain_both_goldens(self):
        for v0_id, project in self.projects.items():
            table = AliasTable.load(project)
            questions = [
                item
                for group in self.plan_data["groups"]
                if group["project_id"] == v0_id
                and group["target"]["mode"] == "session"
                and group["category"].endswith("question")
                for item in group["per_record"]
                if item.get("parent")
            ]
            self.assertGreater(len(questions), 0, v0_id)
            for item in questions:
                question_id = table.resolve(item["domain"], item["legacy_id"], kind="session")
                round_id = table.resolve(
                    item["parent"]["domain"], item["parent"]["legacy_id"], kind="session"
                )
                self.assertIsNotNone(question_id, item["legacy_id"])
                self.assertIsNotNone(round_id, item["parent"]["legacy_id"])
                card = card_mod.load_card(
                    refs.resolve_entity(question_id, project=project)
                )
                self.assertEqual(card["parent"]["session_id"], round_id)

    def test_network_nodes_real(self):
        def record_nodes(net):
            # P4.3 补迁的语义文档节点（v0-doc）另计，不改变原记录台账断言
            return [
                node
                for node in net["nodes"]
                if (node.get("props") or {}).get("legacy_domain") != "v0-doc"
            ]

        fungicide = self.projects[FUNGICIDE]
        fung_nets = {
            path: _read_json(path) for path in fungicide.root.glob("**/files/network.json")
        }
        self.assertTrue(
            any(
                len(record_nodes(net)) == 77
                and {node["type"] for node in record_nodes(net)} == {"structured", "dispute"}
                for net in fung_nets.values()
            ),
            "杀菌剂断言台账应有 77 个 structured/dispute 节点",
        )
        self.assertTrue(
            any(
                len(record_nodes(net)) == 224
                and {node["type"] for node in record_nodes(net)} == {"material", "source"}
                for net in fung_nets.values()
            ),
            "杀菌剂材料库应有 224 个 material/source 节点",
        )

        metaengine = self.projects[METAENGINE]
        meta_nets = {
            path: _read_json(path) for path in metaengine.root.glob("**/files/network.json")
        }
        self.assertTrue(
            any(
                len(record_nodes(net)) == 78
                and {node["type"] for node in record_nodes(net)} == {"material"}
                for net in meta_nets.values()
            )
        )
        self.assertTrue(
            any(
                len(record_nodes(net)) == 10
                and {node["type"] for node in record_nodes(net)} == {"gap"}
                for net in meta_nets.values()
            )
        )

    def test_project_legacy_status_lands(self):
        expected = {
            FUNGICIDE: ("delivered", "archived"),
            METAENGINE: ("active", "active"),
        }
        for v0_id, project in self.projects.items():
            record = refs.read_project_record(project.root)
            self.assertEqual(
                (record.get("legacy_status"), record.get("lifecycle")),
                expected[v0_id],
                v0_id,
            )
            row = next(p for p in self.report["projects"] if p["v0_project_id"] == v0_id)
            self.assertEqual(row["project_legacy"]["v0_status"], expected[v0_id][0])
            self.assertEqual(row["project_legacy"]["lifecycle"], expected[v0_id][1])

    def test_brief_inbox_semantics_landed(self):
        project = self.projects[METAENGINE]
        table = AliasTable.load(project)
        expectations = {
            "q-0017": ("CASMI Top-k", "high", "缺"),
            "a-0019": ("deferred", "u-0047"),
            "s-0015": ("w-0009", "u-0038"),
        }
        for legacy_id, needles in expectations.items():
            target = table.resolve("brief-inbox", legacy_id, kind="session")
            self.assertIsNotNone(target, legacy_id)
            entity = refs.resolve_entity(target, project=project)
            text = (Path(entity.root) / "index.md").read_text(encoding="utf-8")
            for needle in needles:
                self.assertIn(needle, text, f"{legacy_id} 正文缺 {needle}")

    def test_documents_landed(self):
        by_v0 = {item["v0_project_id"]: item for item in self.report["projects"]}
        self.assertEqual(len(by_v0[FUNGICIDE]["documents"]), 63)
        self.assertEqual(len(by_v0[METAENGINE]["documents"]), 29)
        project = self.projects[METAENGINE]
        docs = by_v0[METAENGINE]["documents"]
        sample = next(d for d in docs if d["path"] == "brief/brief.md")
        path = Path(sample["path_on_disk"])
        self.assertTrue(path.is_file(), path)
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(), sample["sha256"]
        )
        nodes = []
        for net_path in project.root.glob("**/files/network.json"):
            for node in _read_json(net_path)["nodes"]:
                if (node.get("props") or {}).get("legacy_domain") == "v0-doc":
                    nodes.append(node)
        self.assertEqual(len(nodes), 29)
        self.assertIn(
            "brief/brief.md",
            {node["props"]["legacy_id"] for node in nodes},
        )

    def test_project_metadata_and_alignment_refs_landed(self):
        fung = self.projects[FUNGICIDE]
        record = refs.read_project_record(fung.root)
        metadata = record.get("v0_metadata") or {}
        for field in ("question", "out_of_scope", "acceptance", "owner", "deliverables"):
            self.assertIn(field, metadata)
        page_text = (fung.root / "index.md").read_text(encoding="utf-8")
        for needle in ("问题声明", "范围外", "验收标准", "干系人", "冷存储指针"):
            self.assertIn(needle, page_text)
        # 结构性文件已经并入材料库（43 个）
        structure_docs = [
            doc
            for doc in next(
                item for item in self.report["projects"] if item["v0_project_id"] == FUNGICIDE
            )["documents"]
            if doc["category"] == "structure"
        ]
        self.assertEqual(len(structure_docs), 43)
        for doc in structure_docs[:5]:
            self.assertTrue(Path(doc["path_on_disk"]).is_file(), doc["path"])

        meta = self.projects[METAENGINE]
        alignment_docs = [
            doc
            for doc in next(
                item for item in self.report["projects"] if item["v0_project_id"] == METAENGINE
            )["documents"]
            if doc["category"] == "alignment"
        ]
        self.assertEqual(len(alignment_docs), 10)
        self.assertTrue(all(doc.get("model_sha256") for doc in alignment_docs))
        table = AliasTable.load(meta)
        alignment_id = table.resolve("ledger", "g-0002", kind="session")
        entity = refs.resolve_entity(alignment_id, project=meta)
        body = (Path(entity.root) / "index.md").read_text(encoding="utf-8")
        self.assertIn("对齐文档", body)
        self.assertIn("synthesis/alignments/r-0002.md", body)
        networks = [
            _read_json(path) for path in meta.root.glob("**/files/network.json")
        ]
        props = [
            node["props"]
            for net in networks
            for node in net["nodes"]
            if (node.get("props") or {}).get("kind") == "ledger.alignment"
        ]
        self.assertTrue(any(item.get("model_sha256") for item in props))
        round_props = [
            node["props"]
            for net in networks
            for node in net["nodes"]
            if (node.get("props") or {}).get("kind") == "ledger.round"
        ]
        self.assertEqual(len(round_props), 10)
        self.assertIn("fraglift-method", {item.get("topic") for item in round_props})


    def test_project_entity_tree_present(self):
        # 体检（project check）在验收材料里逐项目跑过（见 _dev P4.3 交付）；
        # 这里只做低成本结构断言，避免全量 check 把回归套件拖到超时。
        for v0_id, project in self.projects.items():
            self.assertTrue((project.root / "record.json").is_file(), v0_id)
            self.assertTrue((project.root / "index.md").is_file(), v0_id)
            session_dirs = list(refs.iter_entity_dirs(project.root, "session"))
            self.assertGreater(len(session_dirs), 0, v0_id)
            for directory in session_dirs[:5]:
                self.assertTrue((directory / "files" / "session.json").is_file())


def _read_json(path: Path) -> dict:
    import json

    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
