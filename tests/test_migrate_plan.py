"""P4.2 plan：两 fixture 真跑覆盖 + 分组语义 + 低置信度 + 降级清单。"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from study_arca.migrate.plan import PLAN_SCHEMA, plan, validate_plan
from study_arca.migrate.v0 import scan

DEV_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = DEV_ROOT / "_fixtures"


def _snapshot(records, *, project_id="p-20261201-demo", files=None):
    return {
        "schema": "sa.v0-snapshot/1",
        "generated_at": "2026-12-01T00:00:00+00:00",
        "scanner": {"name": "test"},
        "fixture_root": "fixtures",
        "projects": [
            {
                "id": project_id,
                "path": project_id,
                "profile": "legacy-research",
                "project_json_id": project_id,
                "git": {},
                "file_count": len(files or []),
                "total_bytes": sum(item.get("bytes", 0) for item in (files or [])),
                "files": files or [],
                "type_counts": {},
                "records": records,
                "record_counts": {},
                "domain_counts": {},
                "documents": [],
                "unknown_files": [],
            }
        ],
        "totals": {"projects": 1},
    }


class PlanFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = scan(FIXTURES)
        cls.result = plan(cls.snapshot)
        cls.data = cls.result.to_dict()

    def test_schema_and_validation(self):
        self.assertEqual(self.data["schema"], PLAN_SCHEMA)
        self.assertEqual(validate_plan(self.data), [])

    def test_plan_is_serializable_roundtrip(self):
        again = json.loads(self.result.to_json())
        self.assertEqual(again["schema"], PLAN_SCHEMA)
        self.assertEqual(again["coverage"], self.data["coverage"])

    def test_coverage_complete_for_both_fixtures(self):
        coverage = self.data["coverage"]
        self.assertTrue(coverage["complete"])
        self.assertEqual(coverage["records_total"], 857)
        self.assertEqual(coverage["records_accounted"], coverage["records_total"])
        self.assertEqual(coverage["records_low_confidence"], 0)

    def test_project_identity_groups(self):
        project_groups = [g for g in self.data["groups"] if g["category"] == "project"]
        self.assertEqual(len(project_groups), 2)
        self.assertEqual({g["project_id"] for g in project_groups}, {
            "MetaEngine-checkpoint-report-20261103",
            "p-20261020-ag-fungicide",
        })

    def test_project_metadata_and_closure_registrations(self):
        """P4.5：project 元数据/冷存储指针/structures 文档/闭合降级随方案走。"""

        projects = {p["project_id"]: p for p in self.data["projects"]}
        fung = projects["p-20261020-ag-fungicide"]
        self.assertIn("question", fung["metadata"])
        self.assertIn("acceptance", fung["metadata"])
        self.assertEqual(fung["cold_storage"], [])
        meta = projects["MetaEngine-checkpoint-report-20261103"]
        self.assertEqual(len(meta["cold_storage"]), 5)
        self.assertIn(
            "archive/reports/rpt-0001/pre-v1.0-development.zip",
            {item["path"] for item in meta["cold_storage"]},
        )
        docs = {item["path"]: item for item in self.data["documents"]}
        self.assertEqual(docs["project.json"]["category"], "project-meta")
        self.assertEqual(
            len([item for item in self.data["documents"] if item["category"] == "structure"]),
            43,
        )
        alignment_docs = [
            item for item in self.data["documents"] if item["category"] == "alignment"
        ]
        self.assertEqual(len(alignment_docs), 10)
        self.assertTrue(all(item.get("model_sha256") for item in alignment_docs))
        degradation_ids = {item["id"] for item in self.data["degradations"]}
        self.assertTrue({"D17", "D18", "D19", "D20"}.issubset(degradation_ids))

    def test_cycle_question_maps_to_topic_sessions(self):
        group = self._group("p-20261020-ag-fungicide", "cycle-question")
        self.assertEqual(group["source"]["record_count"], 10)
        self.assertEqual(group["target"]["mode"], "session")
        self.assertEqual(group["target"]["template_id"], "stp-topic")
        self.assertEqual(group["confidence"], "high")
        self.assertTrue(all(item["parent"]["legacy_id"].startswith("r-") for item in group["per_record"]))
        self.assertTrue(all("payload" in item for item in group["per_record"]))

    def test_group_order_puts_round_before_question(self):
        categories = [
            group["category"]
            for group in self.data["groups"]
            if group["project_id"] == "p-20261020-ag-fungicide"
        ]
        self.assertLess(categories.index("cycle-round"), categories.index("cycle-question"))
        self.assertLess(categories.index("cycle-action"), categories.index("cycle-outcome"))

    def test_cycle_answer_appends_to_question(self):
        group = self._group("p-20261020-ag-fungicide", "cycle-answer")
        self.assertEqual(group["target"]["mode"], "append")
        self.assertTrue(all(item["ref"]["domain"] == "cycle" for item in group["per_record"]))

    def test_cycle_artifact_is_material(self):
        group = self._group("p-20261020-ag-fungicide", "cycle-artifact")
        self.assertEqual(group["source"]["record_count"], 143)
        self.assertEqual(group["target"]["mode"], "material")
        self.assertTrue(all(item["files"] for item in group["per_record"]))

    def test_work_order_maps_to_task_session(self):
        group = self._group("MetaEngine-checkpoint-report-20261103", "work-order")
        self.assertEqual(group["target"]["template_id"], "stp-mig-task")
        self.assertEqual(group["confidence"], "high")

    def test_work_model_items_and_unknowns_share_session(self):
        item_group = self._group("MetaEngine-checkpoint-report-20261103", "work-model-item")
        unknown_group = self._group("MetaEngine-checkpoint-report-20261103", "work-model-unknown")
        self.assertEqual(item_group["source"]["record_count"], 20)
        self.assertEqual(unknown_group["source"]["record_count"], 10)
        self.assertEqual(item_group["target"]["shared"], "work-model")
        self.assertEqual(unknown_group["target"]["shared"], "work-model")
        self.assertTrue(all(item["node_type"] == "gap" for item in unknown_group["per_record"]))

    def test_preserved_entries_cover_report_and_legacy_outputs(self):
        labels = {(entry["project_id"], entry["label"]) for entry in self.data["preserved"]}
        self.assertIn(("p-20261020-ag-fungicide", "v0-report"), labels)
        self.assertIn(("p-20261020-ag-fungicide", "v0-deliverables"), labels)
        self.assertIn(("p-20261020-ag-fungicide", "v0-publish"), labels)
        self.assertIn(("p-20261020-ag-fungicide", "v0-notes"), labels)
        self.assertIn(("p-20261020-ag-fungicide", "v0-dev"), labels)
        self.assertIn(("MetaEngine-checkpoint-report-20261103", "v0-outputs-legacy"), labels)
        self.assertIn(("MetaEngine-checkpoint-report-20261103", "v0-dialect"), labels)

    def test_original_record_containers_preserved(self):
        labels = {(entry["project_id"], entry["label"]) for entry in self.data["preserved"]}
        self.assertIn(("p-20261020-ag-fungicide", "v0-cycle-records"), labels)
        self.assertIn(("p-20261020-ag-fungicide", "v0-findings-records"), labels)
        self.assertIn(("p-20261020-ag-fungicide", "v0-outputs-registry"), labels)
        self.assertIn(("MetaEngine-checkpoint-report-20261103", "v0-ledger-records"), labels)
        self.assertIn(("MetaEngine-checkpoint-report-20261103", "v0-work-model-records"), labels)
        self.assertIn(("MetaEngine-checkpoint-report-20261103", "v0-outputs-registry"), labels)

    def test_validate_plan_rejects_coverage_mismatch(self):
        broken = copy.deepcopy(self.data)
        broken["groups"] = []
        self.assertTrue(any("对账三角" in error or "records_covered" in error for error in validate_plan(broken)))

    def test_validate_plan_rejects_group_count_mismatch(self):
        broken = copy.deepcopy(self.data)
        broken["groups"][0]["source"]["record_count"] += 1
        self.assertTrue(any("record_count" in error for error in validate_plan(broken)))

    def test_preserved_file_counts_match_snapshot(self):
        by_project = {project["id"]: project for project in self.snapshot["projects"]}
        for entry in self.data["preserved"]:
            project = by_project[entry["project_id"]]
            self.assertEqual(entry["file_count"], len(entry["paths"]))
            for path in entry["paths"]:
                self.assertTrue(any(item["path"] == path for item in project["files"]))

    def test_four_required_degradation_categories(self):
        categories = {item["category"] for item in self.data["degradations"]}
        self.assertTrue({"权限语义", "多对多复核", "时序迭代", "轮次分组"}.issubset(categories))
        for item in self.data["degradations"]:
            self.assertIn(item["id"], {"D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10", "D11", "D12", "D13", "D14", "D15", "D16", "D17", "D18", "D19", "D20"})
            self.assertTrue(item["v0_semantics"])
            self.assertTrue(item["new_expression"])
            self.assertTrue(item["lost"])

    def test_degradation_fields_cover_audit_findings(self):
        by_id = {item["id"]: item for item in self.data["degradations"]}
        for field in (
            "decided_by", "proposed_by", "created_by", "owner", "author",
            "role", "authority",
        ):
            self.assertIn(field, by_id["D1"]["v0_semantics"])
        for field in ("discussion.questions", "三元回指", "review.materials", "related_work_items"):
            self.assertIn(field, by_id["D2"]["v0_semantics"])
        self.assertIn("output.review", by_id["D3"]["v0_semantics"])
        self.assertGreaterEqual(by_id["D3"]["affected_records"], 38)
        self.assertIn("写入", by_id["D1"]["new_expression"])
        self.assertIn("P4.2 终修", by_id["D9"]["new_expression"])

    def test_confidence_values_are_legal(self):
        for group in self.data["groups"]:
            self.assertIn(group["confidence"], {"high", "medium", "low"})
            self.assertTrue(group["rationale"])

    def test_project_filter(self):
        only = plan(self.snapshot, project_ids=["p-20261020-ag-fungicide"])
        self.assertEqual(len(only["projects"]), 1)
        self.assertEqual({g["project_id"] for g in only["groups"]}, {"p-20261020-ag-fungicide"})
        self.assertEqual(only["coverage"]["records_total"], 502)

    def _group(self, project_id, category):
        for group in self.data["groups"]:
            if group["project_id"] == project_id and group["category"] == category:
                return group
        self.fail(f"找不到分组 {project_id}::{category}")


class PlanLowConfidenceTests(unittest.TestCase):
    def test_unknown_kind_goes_low_confidence(self):
        data = plan(
            _snapshot(
                [
                    {"kind": "project", "domain": "project", "id": "p-20261201-demo", "source": "project.json", "data": {"title": "Demo"}},
                    {"kind": "cycle.mystery", "domain": "cycle", "id": "m-1", "source": "research/cycle.json#records[0]", "data": {"id": "m-1"}},
                ]
            )
        )
        self.assertEqual(len(data["low_confidence"]), 1)
        self.assertEqual(data["low_confidence"][0]["kind"], "cycle.mystery")
        self.assertTrue(data["coverage"]["complete"])

    def test_unresolved_answer_ref_goes_low_confidence(self):
        data = plan(
            _snapshot(
                [
                    {"kind": "project", "domain": "project", "id": "p-20261201-demo", "source": "project.json", "data": {"title": "Demo"}},
                    {"kind": "cycle.answer", "domain": "cycle", "id": "ans-1", "source": "research/cycle.json#records[0]", "data": {"id": "ans-1", "question": "q-missing", "summary": "x"}},
                ]
            )
        )
        categories = [g["category"] for g in data["groups"]]
        self.assertNotIn("cycle-answer", categories)
        self.assertEqual(len(data["low_confidence"]), 1)
        self.assertIn("解析不到", data["low_confidence"][0]["reason"])
        self.assertTrue(data["coverage"]["complete"])

    def test_parse_error_goes_low_confidence(self):
        data = plan(
            _snapshot(
                [
                    {"kind": "parse-error", "domain": "parse", "id": None, "source": "x.json", "data": None},
                ]
            )
        )
        self.assertEqual(len(data["low_confidence"]), 1)
        self.assertEqual(data["coverage"]["records_accounted"], 1)

    def test_unresolved_parent_goes_low_confidence(self):
        data = plan(
            _snapshot(
                [
                    {"kind": "project", "domain": "project", "id": "p-20261201-demo", "source": "project.json", "data": {"title": "Demo"}},
                    {"kind": "cycle.discussion", "domain": "cycle", "id": "d-1", "source": "research/cycle.json#records[0]", "data": {"id": "d-1", "round": "r-missing", "feedback": "x"}},
                ]
            )
        )
        self.assertNotIn("cycle-discussion", [g["category"] for g in data["groups"]])
        self.assertEqual(len(data["low_confidence"]), 1)
        self.assertIn("parent_unresolved", data["low_confidence"][0]["reason"])
        self.assertTrue(data["coverage"]["complete"])

    def test_synthetic_legacy_id_stable_under_reorder(self):
        records = [
            {"kind": "project", "domain": "project", "id": "p-20261201-demo", "source": "project.json", "data": {"title": "Demo"}},
            {"kind": "search-query", "domain": "search-queries", "id": None, "source": "search/queries.jsonl#line 1", "data": {"query": "alpha"}},
            {"kind": "search-query", "domain": "search-queries", "id": None, "source": "search/queries.jsonl#line 2", "data": {"query": "beta"}},
        ]
        first = plan(_snapshot(records))["groups"]
        reversed_records = [records[0], records[2], records[1]]
        second = plan(_snapshot(reversed_records))["groups"]
        def ids(groups):
            return {
                item["legacy_id"]
                for group in groups
                if group["category"] == "search-query"
                for item in group["per_record"]
            }
        self.assertEqual(ids(first), ids(second))
