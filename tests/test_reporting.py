"""Independent report planning and three-format output tests."""
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from study_arca.cli import main
from study_arca.output_registry import apply_records as apply_output_records
from study_arca.output_registry import output_status
from study_arca.project import ProjectError, new_project
from study_arca.reporting import (
    build_report_document,
    build_report_output,
    init_report,
    load_report_plan,
    register_report_output,
    report_artifact_index,
    report_status,
    validate_report,
)
from study_arca.synthesis import apply_records, create_snapshot
from study_arca.workspace import add_provided_input

try:
    import docx  # noqa: F401

    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

try:
    import pptx  # noqa: F401

    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False


class ReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = new_project(
            "report-workspace",
            "报告编排测试",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        source = Path(self.tmp.name) / "notes.md"
        source.write_text("环境与化合物类 T研究笔记。\n", encoding="utf-8")
        _, self.material = add_provided_input(
            self.project,
            source,
            role="work_record",
            authority="first_person",
            verification="self_reported",
        )
        self.report_id = "rpt-0001"
        init_report(self.project, self.report_id, "项目阶段报告")

    def _write_plan(self, report_id=None):
        report_id = report_id or self.report_id
        plan = load_report_plan(self.project, report_id)
        plan["brief"] = {
            "scenario": "组内阶段汇报",
            "length": "约十五分钟",
        }
        plan["sources"] = [{
            "id": "s-0001",
            "kind": "material",
            "ref": self.material["id"],
        }]
        plan["content_map"] = [
            {
                "id": "cm-0001",
                "source_ref": "s-0001",
                "source_item": self.material["id"],
                "disposition": "include",
                "target_sections": ["sec-0001"],
                "release_level": "internal",
                "detail_level": "summary",
                "rationale": "作为当前研究状态输入。",
            },
            {
                "id": "cm-0002",
                "source_ref": "s-0001",
                "source_item": self.material["id"],
                "disposition": "omit",
                "target_sections": [],
                "rationale": "与本次阶段汇报无直接关系。",
            },
        ]
        plan["narrative"] = {
            "core_question": "当前研究推进到了哪里？",
            "central_message": "数据基础和方法路线已经形成，环境分析仍待数据。",
            "angles": ["进展", "缺口", "下一步"],
            "sections": [
                {
                    "id": "sec-0001",
                    "title": "当前进展",
                    "level": 1,
                    "purpose": "说明已经完成的工作",
                    "release_level": "internal",
                    "detail_level": "summary",
                    "blocks": [
                        {
                            "type": "paragraph",
                            "layer": "material",
                            "text": "当前已经形成数据基础与方法路线。[^s-0001]",
                        },
                        {
                            "type": "list",
                            "layer": "inference",
                            "items": ["建立空间测绘图结构", "完成环境 MVP 叙事"],
                        },
                    ],
                },
                {
                    "id": "sec-0002",
                    "title": "下一步",
                    "level": 1,
                    "purpose": "说明下一步依赖",
                    "blocks": [{
                        "type": "callout",
                        "layer": "unknown",
                        "text": "环境关联分析仍待逐样本与环境元数据。",
                    }],
                },
            ],
        }
        plan["footnotes"] = {"s-0001": "研究笔记"}
        plan["open_issues"] = ["环境变量尚未归档"]
        path = self.project / "report" / report_id / "plan.json"
        path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        return plan

    def test_init_and_validate_report_plan(self):
        self.assertTrue((self.project / "report/rpt-0001/plan.json").is_file())
        self.assertTrue((self.project / "report/rpt-0001/manifest.json").is_file())
        self.assertTrue(validate_report(self.project, self.report_id))
        self._write_plan()
        self.assertEqual(validate_report(self.project, self.report_id), [])

    def test_content_map_requires_valid_section_and_reason(self):
        plan = self._write_plan()
        plan["content_map"][0]["target_sections"] = ["missing"]
        plan["content_map"][1]["rationale"] = ""
        path = self.project / "report/rpt-0001/plan.json"
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        errors = validate_report(self.project, self.report_id)
        self.assertTrue(any("不存在的章节" in error for error in errors))
        self.assertTrue(any("rationale" in error for error in errors))

    def test_citations_and_blocks_are_checked(self):
        plan = self._write_plan()
        plan["narrative"]["sections"][0]["blocks"][0]["text"] = "缺失引用[^s-9999]"
        path = self.project / "report/rpt-0001/plan.json"
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        errors = validate_report(self.project, self.report_id)
        self.assertTrue(any("未声明来源" in error for error in errors))

    def test_report_can_select_material_and_frozen_snapshot_sources(self):
        apply_records(self.project, [
            {
                "id": "r-0001",
                "type": "round",
                "process": "review",
                "topic": "snapshot-source",
                "topic_title": "快照来源",
                "goal": "形成可引用基线",
            },
            {
                "id": "s-0001",
                "type": "review",
                "round": "r-0001",
                "summary": "当前工作已整理。",
                "materials": [self.material["id"]],
            },
            {
                "id": "g-0001",
                "type": "alignment",
                "round": "r-0001",
                "summary": "基线已确认。",
                "narrative": "当前工作基线已确认。",
                "items": [{
                    "id": "ai-0001",
                    "statement": "基线已确认",
                    "status": "confirmed",
                    "materials": [self.material["id"]],
                }],
            },
        ])
        create_snapshot(
            self.project,
            "snap-report-source",
            "报告来源基线",
            "r-0001",
        )
        plan = self._write_plan()
        plan["sources"].append({
            "id": "s-0002",
            "kind": "snapshot",
            "ref": "snap-report-source",
        })
        plan["content_map"].append({
            "id": "cm-0003",
            "source_ref": "s-0002",
            "source_item": "w-0001",
            "disposition": "compress",
            "target_sections": ["sec-0001"],
            "rationale": "以冻结基线概括当前工作。",
        })
        path = self.project / "report/rpt-0001/plan.json"
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(validate_report(self.project, self.report_id), [])
        document_file = build_report_document(self.project, self.report_id)
        document = json.loads(document_file.read_text(encoding="utf-8"))
        source_digests = {item["id"]: item for item in document["source_digests"]}
        self.assertEqual(source_digests["s-0002"]["kind"], "snapshot")

    def test_builds_document_html_docx_and_pptx(self):
        self._write_plan()
        document_file = build_report_document(self.project, self.report_id)
        document = json.loads(document_file.read_text(encoding="utf-8"))
        self.assertEqual(document["schema"], "sa.document/1")
        self.assertEqual(document["sections"][0]["id"], "sec-0001")
        self.assertEqual(document["source_digests"][0]["kind"], "material")

        html = build_report_output(self.project, self.report_id, "html")
        self.assertTrue(html["artifact"].is_file())
        self.assertEqual(validate_report(self.project, self.report_id), [])

        if DOCX_AVAILABLE:
            docx_output = build_report_output(self.project, self.report_id, "docx")
            self.assertTrue(docx_output["artifact"].is_file())
        if PPTX_AVAILABLE:
            pptx_output = build_report_output(self.project, self.report_id, "pptx")
            self.assertTrue(pptx_output["artifact"].is_file())
            self.assertTrue(pptx_output["layout"].is_file())

        manifest = json.loads(
            (self.project / "report/rpt-0001/manifest.json").read_text(encoding="utf-8")
        )
        artifact_ids = {item["id"] for item in manifest["artifacts"]}
        self.assertIn("rpt-0001-document", artifact_ids)
        self.assertIn("rpt-0001-html-plan", artifact_ids)
        self.assertIn("rpt-0001-html", artifact_ids)

    def test_registers_output_in_synthesis_registry(self):
        self._write_plan()
        build_report_output(self.project, self.report_id, "html")
        output_id = register_report_output(self.project, self.report_id, "html")
        self.assertEqual(output_id, "o-rpt-0001-html")
        status = output_status(self.project)
        self.assertEqual(status["outputs"][0]["report"], self.report_id)
        self.assertEqual(status["outputs"][0]["format"], "html")
        self.assertIn("rpt-0001-html-plan", report_artifact_index(self.project))

    def test_registers_pptx_with_preview(self):
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        self._write_plan()
        build_report_output(self.project, self.report_id, "pptx")
        preview = self.project / "report/rpt-0001/previews/contact.txt"
        preview.parent.mkdir(parents=True, exist_ok=True)
        preview.write_text("visual preview checked\n", encoding="utf-8")
        output_id = register_report_output(
            self.project,
            self.report_id,
            "pptx",
            preview=preview,
        )
        status = output_status(self.project)
        record = next(item for item in status["outputs"] if item["id"] == output_id)
        self.assertEqual(record["format"], "pptx")
        self.assertEqual(record["preview"], "rpt-0001-pptx-preview")
        apply_output_records(self.project, {
            "id": "rv-report-pptx",
            "type": "review",
            "output": output_id,
            "status": "passed",
            "reviewed": True,
            "mode": "self",
            "reviewer": "tester",
            "notes": "已查看预览。",
        })
        self.assertEqual(output_status(self.project)["outputs"][0]["review"], "passed")

    def test_registration_requires_built_artifact(self):
        self._write_plan()
        with self.assertRaisesRegex(ProjectError, "尚未生成"):
            register_report_output(self.project, self.report_id, "html")

    def test_report_status_lists_report(self):
        self._write_plan()
        status = report_status(self.project)
        self.assertEqual(status["reports"][0]["id"], self.report_id)
        self.assertEqual(status["reports"][0]["status"], "ready")

    def test_cli_report_init_build_register_and_status(self):
        report_id = "rpt-0002"
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(
                main([
                    "report", "init", str(self.project),
                    "--id", report_id,
                    "--title", "CLI 报告",
                    "--format", "html",
                ]),
                0,
            )
            self._write_plan(report_id)
            self.assertEqual(
                main(["report", "validate", str(self.project), "--id", report_id]),
                0,
            )
            self.assertEqual(
                main(["report", "document", str(self.project), "--id", report_id]),
                0,
            )
            self.assertEqual(
                main([
                    "report", "build", str(self.project),
                    "--id", report_id,
                    "--format", "html",
                ]),
                0,
            )
            self.assertEqual(
                main([
                    "report", "register", str(self.project),
                    "--id", report_id,
                    "--format", "html",
                ]),
                0,
            )
            self.assertEqual(
                main(["report", "status", str(self.project), "--json"]),
                0,
            )
        self.assertIn("已初始化报告", stdout.getvalue())
        self.assertIn("已登记输出：o-rpt-0002-html", stdout.getvalue())
        status = report_status(self.project)
        self.assertIn(report_id, {report["id"] for report in status["reports"]})


if __name__ == "__main__":
    unittest.main()
