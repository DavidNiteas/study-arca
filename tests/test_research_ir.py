"""Research IR projection, validation and snapshot tests."""

import json
import tempfile
import unittest
from pathlib import Path

from study_arca.cycle import load_cycle
from study_arca.project import ProjectError, add_source, new_project
from study_arca.research_ir import (
    build_research_ir,
    snapshot_research_ir,
    validate_research_ir,
    write_research_ir,
)


class ResearchIRTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = new_project("ir-test", "IR Test", root=self.tmp.name, git=False, workflow="cycle")
        add_source(
            self.p,
            title="Example source",
            tool="manual",
            locator="https://example.com/source",
            publisher="Example publisher",
            grade="E1",
            source_type="paper",
            extracted="# Example source\n\nObserved result.\n",
        )
        self._write("analysis/findings/claims.json", {
            "claims": [{
                "id": "c-0001",
                "statement": "Observed result supports the test claim.",
                "confidence": "medium",
                "evidence": ["s-0001"],
                "counter_evidence": [],
                "conflicts": ["x-0001"],
                "scope": "Test scope",
                "as_of": "2026-11-02",
                "status": "active",
                "supersedes": None,
                "first_asserted": "2026-11-02",
                "last_reviewed": "2026-11-02",
                "owner": "tester",
            }]
        })
        self._write("analysis/findings/facts.json", {
            "facts": [{
                "id": "f-0001",
                "metric": "Example metric",
                "value": 1,
                "unit": "count",
                "period": "2026",
                "definition": "Test definition",
                "evidence": ["s-0001"],
                "as_of": "2026-11-02",
                "frozen_at": "2026-11-02",
                "supersedes": None,
                "revision_note": None,
            }]
        })
        self._write("analysis/findings/conflicts.json", {
            "conflicts": [{
                "id": "x-0001",
                "topic": "Test conflict",
                "positions": [{"evidence": "s-0001", "value": "1", "basis": "test"}],
                "resolution": "unresolved",
                "rationale": "Test only",
                "owner": "tester",
            }]
        })

    def _write(self, relative, value):
        path = self.p / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def test_build_projects_ledgers_and_narrative(self):
        data = build_research_ir(self.p, revision="v1")
        self.assertEqual(data["schema"], "sa.research-ir/1")
        self.assertEqual(data["project"], self.p.name)
        self.assertEqual(data["assertions"]["claims"][0]["id"], "c-0001")
        self.assertEqual(data["assertions"]["facts"][0]["id"], "f-0001")
        self.assertEqual(data["assertions"]["conflicts"][0]["id"], "x-0001")
        self.assertIn("s-0001", data["evidence_index"])
        self.assertIsNotNone(data["narrative"])
        self.assertEqual(validate_research_ir(self.p, data), [])

    def test_writes_project_local_ir_and_rejects_escape(self):
        data = build_research_ir(self.p, revision="v1")
        out = write_research_ir(self.p, data, output="analysis/research-ir/v1.json")
        self.assertTrue(out.is_file())
        with self.assertRaises(ProjectError):
            write_research_ir(self.p, data, output=(self.p / ".." / "outside.json"))

    def test_detects_dangling_reference(self):
        data = build_research_ir(self.p, revision="v1")
        data["assertions"]["claims"][0]["evidence"] = ["s-9999"]
        errors = validate_research_ir(self.p, data)
        self.assertTrue(any("s-9999" in error for error in errors))

    def test_detects_source_hash_drift(self):
        data = build_research_ir(self.p, revision="v1")
        meta = next((self.p / "search").glob("s-*/meta.json"))
        changed = json.loads(meta.read_text(encoding="utf-8"))
        changed["title"] = "Changed source"
        meta.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
        errors = validate_research_ir(self.p, data)
        self.assertTrue(any("哈希不一致" in error for error in errors))

    def test_snapshot_is_frozen_artifact(self):
        artifact_id = snapshot_research_ir(
            self.p,
            revision="v1",
            artifact_id="a-ir-v1",
            label="IR v1",
        )
        self.assertEqual(artifact_id, "a-ir-v1")
        artifact = self.p / "research/artifacts/a-ir-v1/v1.json"
        self.assertTrue(artifact.is_file())
        frozen = json.loads(artifact.read_text(encoding="utf-8"))
        self.assertEqual(validate_research_ir(self.p, frozen), [])
        self.assertNotIn("research/cycle.json", frozen["source_hashes"])
        records = load_cycle(self.p)["records"]
        self.assertTrue(any(record["id"] == "a-ir-v1" and record["type"] == "artifact" for record in records))


if __name__ == "__main__":
    unittest.main()

