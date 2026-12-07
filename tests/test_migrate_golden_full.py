"""P4.3 迁移链全量护栏（**合成语料**版）。

语料 = 仓内 ``tests/fixtures/``：两个**虚构**项目
（``demo-project-alpha`` legacy-research / ``demo-project-beta`` modern-synthesis），
结构形状对齐 v0 golden，内容全部虚构；随仓提交，**无需 skip**。

真实研究数据的全量验收在私有仓；
本文件保留同一批结构断言（分组/别名/父链/网络节点/材料/文档/合规降级）。

与 :mod:`tests.test_migrate_real` 的分工：

- ``test_migrate_real`` 用**截断**的分组（每组 1–2 条）快速回归两阶段 apply 的机制；
- 本文件跑合成语料**全量 59 条记录**（两项目全部组、全部 per_record），
  验证实体/追加/材料/别名/父链/网络节点/体检全部成立。
"""

from __future__ import annotations

import copy
import hashlib
import json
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

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ALPHA = "demo-project-alpha"
BETA = "demo-project-beta"
ALPHA_PROJECT = "p-20260901-demo-project-alpha"
BETA_PROJECT = "p-20261001-demo-project-beta"
_CACHE: dict[str, object] = {}


def _snapshot() -> dict:
    if "snapshot" not in _CACHE:
        _CACHE["snapshot"] = scan(FIXTURES).to_dict()
    return _CACHE["snapshot"]  # type: ignore[return-value]


def _full_plan() -> dict:
    if "plan" not in _CACHE:
        _CACHE["plan"] = plan(_snapshot()).to_dict()
    return _CACHE["plan"]  # type: ignore[return-value]


class SyntheticFullApplyTests(unittest.TestCase):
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
            item["project_id"]: refs.resolve_project(cls.space.root / item["project_id"])
            for item in cls.report["projects"]
        }

    # -- 方案层：59 条全部分组、零低置信度 --------------------------------

    def test_plan_covers_all_records(self):
        coverage = self.plan_data["coverage"]
        self.assertEqual(coverage["records_total"], 59)
        self.assertEqual(coverage["records_covered"], 59)
        self.assertEqual(coverage["records_low_confidence"], 0)
        self.assertEqual(coverage["groups"], 38)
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
        self.assertEqual(sum(entry["file_count"] for entry in preserved), 24)
        for entry in preserved:
            source = FIXTURES / entry["project_id"] / entry["source_dir"]
            self.assertTrue(source.is_dir(), source)
            self.assertGreater(entry["bytes"], 0)

    # -- 报告层 -----------------------------------------------------------

    def test_report_valid_and_complete(self):
        self.assertEqual(validate_report(self.report), [])
        totals = self.report["totals"]
        self.assertEqual(totals["records_total"], 59)
        # include_preserved=False：beta 的 outputs-legacy 1 + alpha/legacy 混合 5 条只登记在台账
        self.assertEqual(totals["records_excluded_preserved"], 5)
        self.assertEqual(totals["records_accounted"], 54)
        self.assertTrue(totals["records_complete"])
        self.assertEqual(totals["entities_created"], 32)
        self.assertEqual(totals["appends"], 25)
        self.assertEqual(totals["materials"], 6)
        self.assertEqual(totals["documents"], 11)
        self.assertEqual(totals["preserved_trees"], 0)
        self.assertEqual(len(self.plan_data["documents"]), 11)

    def test_per_project_reconciliation(self):
        by_v0 = {item["v0_project_id"]: item for item in self.report["projects"]}
        expectations = {
            ALPHA: (29, 3, 15, 13, 3, 6),
            BETA: (30, 2, 17, 12, 3, 5),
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
            table = AliasTable.load(self.projects[_entity_project(v0_id)])
            for group in self.plan_data["groups"]:
                if group["project_id"] != v0_id:
                    continue
                if group["target"]["mode"] == "preserved":
                    # include_preserved=False：这 5 条只登记在报告的 preserved 台账里
                    continue
                for item in group["per_record"]:
                    checked += 1
                    entry = table.get(item["domain"], item["legacy_id"])
                    if item["domain"] == "project" and entry is None:
                        entry = table.get("project", v0_id)
                    self.assertIsNotNone(
                        entry,
                        f"{v0_id}:{item['domain']}:{item['legacy_id']} 缺 alias",
                    )
                    self.assertTrue(entry["new_ref"])
        self.assertEqual(checked, 54)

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

    def test_question_parent_chain_both_projects(self):
        for project_id, project in self.projects.items():
            v0_id = _v0_of(project_id)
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

    def test_network_nodes_synthetic(self):
        def record_nodes(net):
            # P4.3 补迁的语义文档节点（v0-doc）另计，不改变原记录台账断言
            return [
                node
                for node in net["nodes"]
                if (node.get("props") or {}).get("legacy_domain") != "v0-doc"
            ]

        alpha = self.projects[ALPHA_PROJECT]
        alpha_nets = {
            path: _read_json(path) for path in alpha.root.glob("**/__files__/network.json")
        }
        self.assertTrue(
            any(
                len(record_nodes(net)) == 4
                and {node["type"] for node in record_nodes(net)} == {"structured", "dispute"}
                for net in alpha_nets.values()
            ),
            "示例项目断言台账应有 4 个 structured/dispute 节点",
        )
        self.assertTrue(
            any(
                len(record_nodes(net)) == 3
                and {node["type"] for node in record_nodes(net)} == {"material", "source"}
                for net in alpha_nets.values()
            ),
            "示例项目材料库应有 3 个 material/source 记录节点（v0-doc 另计）",
        )

        beta = self.projects[BETA_PROJECT]
        beta_nets = {
            path: _read_json(path) for path in beta.root.glob("**/__files__/network.json")
        }
        self.assertTrue(
            any(
                len(record_nodes(net)) == 3
                and {node["type"] for node in record_nodes(net)} == {"material"}
                for net in beta_nets.values()
            )
        )
        self.assertTrue(
            any(
                len(record_nodes(net)) == 2
                and {node["type"] for node in record_nodes(net)} == {"gap"}
                for net in beta_nets.values()
            )
        )

    def test_project_legacy_status_lands(self):
        expected = {
            ALPHA_PROJECT: ("delivered", "archived"),
            BETA_PROJECT: ("active", "active"),
        }
        for project_id, project in self.projects.items():
            record = refs.read_project_record(project.root)
            self.assertEqual(
                (record.get("legacy_status"), record.get("lifecycle")),
                expected[project_id],
                project_id,
            )
            row = next(p for p in self.report["projects"] if p["project_id"] == project_id)
            self.assertEqual(row["project_legacy"]["v0_status"], expected[project_id][0])
            self.assertEqual(row["project_legacy"]["lifecycle"], expected[project_id][1])

    def test_brief_inbox_semantics_landed(self):
        project = self.projects[BETA_PROJECT]
        table = AliasTable.load(project)
        expectations = {
            "a-0017": ("汇报口径", "high"),
        }
        for legacy_id, needles in expectations.items():
            target = table.resolve("brief-inbox", legacy_id, kind="session")
            self.assertIsNotNone(target, legacy_id)
            entity = refs.resolve_entity(target, project=project)
            text = (Path(entity.root) / "__index__.md").read_text(encoding="utf-8")
            for needle in needles:
                self.assertIn(needle, text, f"{legacy_id} 正文缺 {needle}")

    def test_documents_landed(self):
        by_v0 = {item["v0_project_id"]: item for item in self.report["projects"]}
        self.assertEqual(len(by_v0[ALPHA]["documents"]), 6)
        self.assertEqual(len(by_v0[BETA]["documents"]), 5)
        project = self.projects[BETA_PROJECT]
        docs = by_v0[BETA]["documents"]
        sample = next(d for d in docs if d["path"] == "brief/brief.md")
        path = Path(sample["path_on_disk"])
        self.assertTrue(path.is_file(), path)
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(), sample["sha256"]
        )
        nodes = []
        for net_path in project.root.glob("**/__files__/network.json"):
            for node in _read_json(net_path)["nodes"]:
                if (node.get("props") or {}).get("legacy_domain") == "v0-doc":
                    nodes.append(node)
        self.assertEqual(len(nodes), 5)
        self.assertIn(
            "brief/brief.md",
            {node["props"]["legacy_id"] for node in nodes},
        )

    def test_project_metadata_and_alignment_refs_landed(self):
        alpha = self.projects[ALPHA_PROJECT]
        record = refs.read_project_record(alpha.root)
        metadata = record.get("v0_metadata") or {}
        for field in ("question", "out_of_scope", "acceptance", "owner", "deliverables"):
            self.assertIn(field, metadata)
        page_text = (alpha.root / "__index__.md").read_text(encoding="utf-8")
        for needle in ("问题声明", "范围外", "验收标准", "干系人", "冷存储指针"):
            self.assertIn(needle, page_text)
        # 结构性文件已经并入材料库（2 个 structures 文档）
        structure_docs = [
            doc
            for doc in next(
                item for item in self.report["projects"] if item["v0_project_id"] == ALPHA
            )["documents"]
            if doc["category"] == "structure"
        ]
        self.assertEqual(len(structure_docs), 2)
        for doc in structure_docs:
            self.assertTrue(Path(doc["path_on_disk"]).is_file(), doc["path"])

        beta = self.projects[BETA_PROJECT]
        alignment_docs = [
            doc
            for doc in next(
                item for item in self.report["projects"] if item["v0_project_id"] == BETA
            )["documents"]
            if doc["category"] == "alignment"
        ]
        self.assertEqual(len(alignment_docs), 2)
        self.assertTrue(all(doc.get("model_sha256") for doc in alignment_docs))
        table = AliasTable.load(beta)
        alignment_id = table.resolve("ledger", "g-0002", kind="session")
        entity = refs.resolve_entity(alignment_id, project=beta)
        body = (Path(entity.root) / "__index__.md").read_text(encoding="utf-8")
        self.assertIn("对齐文档", body)
        self.assertIn("synthesis/alignments/r-0002.md", body)
        networks = [
            _read_json(path) for path in beta.root.glob("**/__files__/network.json")
        ]
        props = [
            node["props"]
            for net in networks
            for node in net["nodes"]
            if (node.get("props") or {}).get("kind") == "ledger.alignment"
        ]
        self.assertEqual(len(props), 2)
        self.assertTrue(all(item.get("model_sha256") for item in props))

    def test_project_entity_tree_present(self):
        # 体检（project check）在验收材料里逐项目跑过；这里只做低成本结构断言，
        # 避免全量 check 把回归套件拖到超时。
        for project_id, project in self.projects.items():
            self.assertTrue((project.root / "__record__.json").is_file(), project_id)
            self.assertTrue((project.root / "__index__.md").is_file(), project_id)
            session_dirs = list(refs.iter_entity_dirs(project.root, "session"))
            self.assertGreater(len(session_dirs), 0, project_id)
            for directory in session_dirs[:5]:
                self.assertTrue((directory / "__files__" / "session.json").is_file())


def _entity_project(v0_id: str) -> str:
    """语料目录名 → 落盘项目 id（apply 用 project.json id 的日期段）。"""

    return {ALPHA: ALPHA_PROJECT, BETA: BETA_PROJECT}[v0_id]


def _v0_of(project_id: str) -> str:
    """落盘项目 id → 语料目录名（plan 分组里的 project_id）。"""

    return {ALPHA_PROJECT: ALPHA, BETA_PROJECT: BETA}[project_id]


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
