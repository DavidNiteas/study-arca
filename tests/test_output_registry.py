"""Output registry and review event tests."""

import json
import tempfile
import unittest
from pathlib import Path

from study_arca.cycle import apply_records, capture
from study_arca.output_registry import apply_records as apply_outputs
from study_arca.output_registry import init_registry, load_registry, output_status, validate_registry
from study_arca.project import ProjectError, add_source, new_project
from study_arca.research_ir import snapshot_research_ir


class OutputRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = new_project("output-test", "Output Test", root=self.tmp.name, git=False, workflow="cycle")
        self._write("brief/approval.md", "User approved this output test.\n", text=True)
        capture(self.p, "brief/approval.md", "a-approval", "Approval")
        apply_records(self.p, [
            {
                "id": "b1",
                "type": "agreement",
                "question": "Can outputs consume one snapshot?",
                "purpose": "Output registry test",
                "audience": "test",
                "scope": "test",
                "out_of_scope": [],
                "as_of": "2026-11-02",
                "acceptance": ["registry validates"],
                "status": "approved",
                "approval": {"actor": "user", "statement": "Approved", "artifact": "a-approval"},
            },
            {"id": "q1", "type": "question", "agreement": "b1", "text": "Question"},
            {"id": "r1", "type": "round", "agreement": "b1", "questions": ["q1"], "trigger": "Test"},
        ])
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
                "conflicts": [],
                "scope": "Test scope",
                "as_of": "2026-11-02",
                "status": "active",
                "supersedes": None,
                "first_asserted": "2026-11-02",
                "last_reviewed": "2026-11-02",
                "owner": "tester",
            }]
        }, sort_keys=False)
        snapshot_research_ir(self.p, revision="v1", artifact_id="a-ir-v1", label="IR")
        self._capture_json(
            "work/request.json",
            {
                "schema": "sa.output-request/1",
                "format": "pptx",
                "snapshot": "a-ir-v1",
                "audience": "test",
                "purpose": "Review deck",
                "as_of": "2026-11-02",
            },
            "a-request-v1",
        )
        self._capture_json(
            "work/plan.json",
            {
                "schema": "sa.deck-plan/1",
                "format": "pptx",
                "snapshot": "a-ir-v1",
                "slides": [],
            },
            "a-plan-v1",
        )
        self._capture_json(
            "work/layout.json",
            {
                "schema": "sa.render-layout/1",
                "plan": "a-plan-v1",
                "canvas": [1600, 900],
                "elements": [],
            },
            "a-layout-v1",
        )
        self._write("work/deck.txt", "rendered deck\n", text=True)
        capture(self.p, "work/deck.txt", "a-deck-v1", "Deck")
        self._write("work/preview.txt", "preview\n", text=True)
        capture(self.p, "work/preview.txt", "a-preview-v1", "Preview")
        init_registry(self.p)
        self.output = {
            "id": "o-pptx-1",
            "type": "output",
            "format": "pptx",
            "agreement": "b1",
            "round": "r1",
            "snapshot": "a-ir-v1",
            "request": "a-request-v1",
            "plan": "a-plan-v1",
            "layout": "a-layout-v1",
            "artifact": "a-deck-v1",
            "preview": None,
            "renderer": "test-renderer",
        }

    def _write(self, relative, value, *, text=False, sort_keys=True):
        path = self.p / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if text:
            path.write_text(value, encoding="utf-8")
        else:
            path.write_text(
                json.dumps(value, ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n",
                encoding="utf-8",
            )

    def _capture_json(self, relative, value, artifact_id):
        self._write(relative, value)
        capture(self.p, relative, artifact_id, artifact_id)

    def test_register_output_and_append_review(self):
        apply_outputs(self.p, self.output)
        self.assertEqual(output_status(self.p)["outputs"][0]["review"], "pending")
        apply_outputs(self.p, {
            "id": "rv-1",
            "type": "review",
            "output": "o-pptx-1",
            "status": "passed",
            "reviewed": True,
            "preview": "a-preview-v1",
            "mode": "self",
            "reviewer": "tester",
            "notes": "Read the rendered preview.",
        })
        data = load_registry(self.p)
        self.assertEqual(validate_registry(self.p, data), [])
        self.assertEqual(output_status(self.p)["outputs"][0]["review"], "passed")

    def test_ppt_requires_layout(self):
        bad = dict(self.output, layout=None)
        with self.assertRaisesRegex(ProjectError, "layout"):
            apply_outputs(self.p, bad)
        self.assertEqual(load_registry(self.p)["records"], [])

    def test_review_requires_preview_and_read_record(self):
        apply_outputs(self.p, self.output)
        with self.assertRaisesRegex(ProjectError, "preview"):
            apply_outputs(self.p, {
                "id": "rv-1",
                "type": "review",
                "output": "o-pptx-1",
                "status": "passed",
                "reviewed": True,
                "mode": "self",
                "reviewer": "tester",
                "notes": "Read output.",
            })

    def test_review_preview_can_be_added_after_output(self):
        apply_outputs(self.p, self.output)
        apply_outputs(self.p, {
            "id": "rv-1",
            "type": "review",
            "output": "o-pptx-1",
            "status": "failed",
            "reviewed": True,
            "preview": "a-preview-v1",
            "mode": "self",
            "reviewer": "tester",
            "notes": "The first preview has a layout overlap.",
        })
        self.assertEqual(output_status(self.p)["outputs"][0]["preview"], "a-preview-v1")
        self.assertEqual(output_status(self.p)["outputs"][0]["review"], "failed")

    def test_legacy_output_preview_remains_valid(self):
        apply_outputs(self.p, dict(self.output, preview="a-preview-v1"))
        apply_outputs(self.p, {
            "id": "rv-1",
            "type": "review",
            "output": "o-pptx-1",
            "status": "passed",
            "reviewed": True,
            "mode": "self",
            "reviewer": "tester",
            "notes": "Read the legacy output preview.",
        })
        self.assertEqual(validate_registry(self.p, load_registry(self.p)), [])

    def test_review_preview_must_be_frozen(self):
        apply_outputs(self.p, self.output)
        with self.assertRaisesRegex(ProjectError, "preview"):
            apply_outputs(self.p, {
                "id": "rv-1",
                "type": "review",
                "output": "o-pptx-1",
                "status": "passed",
                "reviewed": True,
                "preview": "a-missing-preview",
                "mode": "self",
                "reviewer": "tester",
                "notes": "Read output.",
            })

    def test_plan_snapshot_must_match_output(self):
        self._capture_json(
            "work/bad-plan.json",
            {
                "schema": "sa.deck-plan/1",
                "format": "pptx",
                "snapshot": "different",
                "slides": [],
            },
            "a-bad-plan",
        )
        bad = dict(self.output, plan="a-bad-plan")
        with self.assertRaisesRegex(ProjectError, "snapshot"):
            apply_outputs(self.p, bad)


class BomRecordOutputRegistryTests(unittest.TestCase):
    """SF-16 / P3-2：带 BOM 的 v1 `__record__.json` 不再让输出登记链失效。

    旧口径按纯 `utf-8` 读：`json.loads` 撞到前导 `\\ufeff` 直接抛
    `JSONDecodeError: Unexpected UTF-8 BOM`；即便被吞成 `{}`，`_workspace_kind` 也会把
    v1 项目误判成 `research`、`_workspace_id` 退成空串。现在与 `refs._read_json` 同口径
    （`utf-8-sig`），身份/落点/校验全部不变。
    """

    PROJECT_ID = "p-20261210-bom"

    def _v1_project(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name) / self.PROJECT_ID
        project.mkdir()
        (project / "__record__.json").write_text(
            json.dumps(
                {
                    "schema": "sa.project/1",
                    "project_id": self.PROJECT_ID,
                    "root_page_id": "pg-1",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return project

    def test_bom_record_keeps_workspace_identity(self):
        from study_arca import output_registry as registry_mod
        from study_arca.output_registry import registry_path

        project = self._v1_project()
        expected_path = registry_path(project)
        self.assertEqual(expected_path, project / "__files__" / "outputs" / "registry.json")

        record_path = project / "__record__.json"
        record_path.write_bytes(b"\xef\xbb\xbf" + record_path.read_bytes())

        # 记录本身仍可读（与 refs 同口径）；身份不再掉成 research / 空 id
        self.assertEqual(registry_mod._record(project)["project_id"], self.PROJECT_ID)
        self.assertEqual(registry_mod._workspace_kind(project), "v1")
        self.assertEqual(registry_mod._workspace_id(project), self.PROJECT_ID)
        self.assertEqual(registry_path(project), expected_path)

        # 公共链路可用：init + load + validate 全绿（旧行为在这里就炸/判错）
        init_registry(project)
        self.assertEqual(validate_registry(project, load_registry(project)), [])
        # 登记文件的 project 字段就是 BOM 记录里的 id
        self.assertEqual(load_registry(project)["project"], self.PROJECT_ID)

    def test_record_without_bom_behaves_identically(self):
        """无 BOM 时行为完全不变（同一 fixture 去掉 BOM 前置断言）。"""

        from study_arca import output_registry as registry_mod

        project = self._v1_project()
        self.assertEqual(registry_mod._workspace_kind(project), "v1")
        self.assertEqual(registry_mod._workspace_id(project), self.PROJECT_ID)
        init_registry(project)
        self.assertEqual(validate_registry(project, load_registry(project)), [])


if __name__ == "__main__":
    unittest.main()

