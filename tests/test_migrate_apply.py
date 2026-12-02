"""P4.2 apply：方案落盘、alias、幂等、断点续做、材料/preserved/报告。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca import refs
from study_arca.entity import card as card_mod
from study_arca.migrate.alias import AliasTable, resolve_legacy
from study_arca.migrate.apply import ApplyError, apply
from study_arca.migrate.plan import plan
from study_arca.migrate.report import REPORT_SCHEMA, validate_report
from study_arca.migrate.v0 import scan


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (dict, list)):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    else:
        path.write_text(str(data), encoding="utf-8")


class ApplySyntheticTests(SessionWorkspaceTest):
    def setUp(self):
        super().setUp()
        self.fixtures = self.root / "fixtures"
        self.v0_id = "p-20261201-demo"
        project = self.fixtures / self.v0_id
        _write(project / "project.json", {"id": self.v0_id, "title": "Demo v0", "created": "2026-12-01"})
        _write(
            project / "research" / "cycle.json",
            {
                "schema": "sa.research-cycle/1",
                "records": [
                    {"id": "r-001", "type": "round", "trigger": "round one", "questions": ["q-001"], "at": "2026-12-01T10:00:00+08:00"},
                    {"id": "q-001", "type": "question", "text": "question one", "at": "2026-12-01T10:01:00+08:00"},
                    {"id": "ans-001", "type": "answer", "question": "q-001", "summary": "answer one", "at": "2026-12-01T10:02:00+08:00"},
                    {"id": "t-001", "type": "action", "round": "r-001", "task": "task one", "at": "2026-12-01T10:03:00+08:00"},
                    {"id": "o-001", "type": "outcome", "action": "t-001", "summary": "outcome one", "at": "2026-12-01T10:04:00+08:00"},
                    {"id": "a-001", "type": "artifact", "path": "research/artifacts/a-001/note.md", "label": "artifact one", "at": "2026-12-01T10:05:00+08:00"},
                ],
            },
        )
        _write(project / "research" / "artifacts" / "a-001" / "note.md", "hello artifact")
        _write(
            project / "outputs" / "registry.json",
            {"records": [{"id": "o-x", "type": "output", "format": "pptx"}, {"id": "rv-x", "type": "review", "output": "o-x", "status": "passed"}]},
        )
        _write(project / "outputs" / "o-x.record.json", {"id": "o-x"})
        _write(project / "dialect" / "dialect.json", {"schema": "sa.dialect/1", "id": "d-1"})
        _write(project / "report" / "document.json", {"schema": "sa.report-document/1"})
        self.snapshot = scan(self.fixtures)
        self.plan = plan(self.snapshot)
        self.apply_plan = self.plan.to_dict()
        self.result = apply(self.plan, self.fixtures, self.space_root)
        self.report = self.result.to_dict()
        self.project_ref = refs.resolve_project(self.space_root / self.v0_id)

    def _entity(self, entity_id: str):
        return refs.resolve_entity(entity_id, project=self.project_ref)

    def test_report_schema_valid(self):
        self.assertEqual(self.report["schema"], REPORT_SCHEMA)
        self.assertEqual(validate_report(self.report), [])

    def test_project_identity_承接(self):
        project = self.report["projects"][0]
        self.assertEqual(project["project_id"], self.v0_id)
        self.assertTrue(project["project_created"])
        self.assertEqual(project["v0_project_id"], self.v0_id)

    def test_session_entities_created_from_plan(self):
        ids = {item["legacy_id"]: item for item in self.report["projects"][0]["entities"]}
        self.assertIn("r-001", ids)
        self.assertIn("q-001", ids)
        self.assertIn("t-001", ids)
        self.assertTrue(ids["q-001"]["entity_id"].startswith("ses-20261201-"))

    def test_question_is_child_of_round(self):
        question = self._entity("ses-20261201-cycle-question-q-001")
        card = card_mod.load_card(question)
        self.assertEqual(card["parent"]["session_id"], "task-20261201-cycle-round-r-001")

    def test_answer_appended_to_question(self):
        question = self._entity("ses-20261201-cycle-question-q-001")
        page_id = card_mod.load_card(question)["parts"]["body"]["page_id"]
        from study_arca.entity import page as page_mod

        text = page_mod.read_page_text(self.project_ref.space_ref, page_id)
        self.assertIn("answer one", text)
        self.assertIn("<!-- legacy:cycle:ans-001 -->", text)
        self.assertEqual(
            resolve_legacy(self.project_ref, "cycle", "ans-001"), question.entity_id
        )

    def test_material_attached_and_alias_points_to_file(self):
        file_id = resolve_legacy(self.project_ref, "cycle", "a-001")
        self.assertTrue(file_id.startswith("file_"))
        component_id = AliasTable.load(self.project_ref).resolve("group", "materials")
        self.assertIsNotNone(component_id)
        component = self._entity(component_id)
        self.assertTrue((component.root / "files" / "research__artifacts__a-001__note.md").is_file())

    def test_material_network_node(self):
        component_id = AliasTable.load(self.project_ref).resolve("group", "materials")
        component = self._entity(component_id)
        network = json.loads((component.root / "files" / "network.json").read_text(encoding="utf-8"))
        nodes = [node for node in network["nodes"] if node["props"].get("legacy_id") == "a-001"]
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["type"], "material")
        self.assertEqual(nodes[0]["refs"][0]["kind"], "file")

    def test_preserved_archives_roundtrip(self):
        preserved = {item["label"]: item for item in self.report["projects"][0]["preserved"]}
        archive_path = self.project_ref.root / "files" / preserved["v0-report"]["archive"]
        with zipfile.ZipFile(archive_path) as archive:
            self.assertEqual(archive.namelist(), ["document.json"])
            self.assertIn("sa.report-document", archive.read("document.json").decode("utf-8"))
        self.assertGreater(preserved["v0-report"]["file_count"], 0)

    def test_legacy_outputs_alias_points_to_preserved_zip(self):
        preserved = {item["label"]: item for item in self.report["projects"][0]["preserved"]}
        self.assertEqual(
            resolve_legacy(self.project_ref, "outputs-legacy", "o-x"),
            preserved["v0-outputs-legacy"]["file_id"],
        )

    def test_second_pass_is_noop(self):
        second = apply(self.plan, self.fixtures, self.space_root).to_dict()
        self.assertEqual(second["totals"]["entities_created"], 0)
        self.assertEqual(
            second["totals"]["aliases"], self.report["totals"]["aliases"]
        )
        self.assertFalse(second["projects"][0]["project_created"])
        first_zip = {item["label"]: item["sha256"] for item in self.report["projects"][0]["preserved"]}
        second_zip = {item["label"]: item["sha256"] for item in second["projects"][0]["preserved"]}
        self.assertEqual(first_zip, second_zip)

    def test_resume_after_injected_failure(self):
        fresh_root = self.root / "resume-arca"
        from study_arca import arca as arca_ops

        arca_ops.init_arca(fresh_root, name="resume", cache_path=self.cache)
        arca_ops.create_space(fresh_root, name="research", cache_path=self.cache)
        space = refs.resolve_space(str(fresh_root / "research"))
        with self.assertRaises(ApplyError):
            apply(self.plan, self.fixtures, space, fail_after=2)
        result = apply(self.plan, self.fixtures, space)
        report = result.to_dict()
        ids = [item["entity_id"] for item in report["projects"][0]["entities"]]
        self.assertEqual(len(ids), len(set(ids)))
        project = refs.resolve_project(fresh_root / "research" / self.v0_id)
        q_cards = list(refs.iter_session_dirs(project.root))
        self.assertEqual(sum(1 for path in q_cards if path.name.endswith("q-001")), 1)

    def test_degradations_carried_verbatim(self):
        report_ids = {item["id"] for item in self.report["degradations"]}
        plan_ids = {item["id"] for item in self.apply_plan["degradations"]}
        self.assertEqual(report_ids, plan_ids)
        self.assertIn("D1", report_ids)

    def test_low_confidence_carried(self):
        data = self.apply_plan
        data["low_confidence"] = [
            {
                "project_id": self.v0_id,
                "domain": "cycle",
                "legacy_id": "q-ambiguous",
                "kind": "cycle.question",
                "source": "x",
                "reason": "语义模糊",
            }
        ]
        fresh_root = self.root / "low-arca"
        from study_arca import arca as arca_ops

        arca_ops.init_arca(fresh_root, name="low", cache_path=self.cache)
        arca_ops.create_space(fresh_root, name="research", cache_path=self.cache)
        space = refs.resolve_space(str(fresh_root / "research"))
        report = apply(data, self.fixtures, space).to_dict()
        self.assertEqual(len(report["low_confidence"]), 1)
        self.assertEqual(report["projects"][0]["reconciliation"]["unmapped"], ["q-ambiguous"])

    def test_reconciliation_counts(self):
        reconciliation = self.report["projects"][0]["reconciliation"]
        self.assertEqual(reconciliation["records_total"], 11)
        self.assertEqual(reconciliation["records_accounted"], 11)
        self.assertGreaterEqual(reconciliation["aliases"], 14)
        self.assertEqual(reconciliation["entities_created"], self.report["totals"]["entities_created"])

    def test_alias_domains_cover_all_landing_kinds(self):
        domains = self.report["projects"][0]["aliases"]["by_domain"]
        for domain in ("project", "cycle", "group", "outputs", "outputs-legacy", "dialect"):
            self.assertIn(domain, domains)
