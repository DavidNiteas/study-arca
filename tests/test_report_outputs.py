"""DocumentPlan and ExperiencePlan projection tests."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from study_arca.project import ProjectError, new_project
from study_arca.report_outputs import (
    build_report,
    convert_legacy_report,
    inspect_report_output,
    validate_report_plan,
)

try:
    import docx  # noqa: F401
    from docx.shared import Cm

    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False


class ReportOutputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = new_project(
            "report-test",
            "Report Test",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
        )
        self.document = {
            "schema": "sa.document/1",
            "title": "Independent report",
            "version": "v1",
            "as_of": "2026-11-03",
            "project": "report-test",
            "meta": ["Internal"],
            "sections": [
                {
                    "id": "s1",
                    "title": "Finding",
                    "level": 1,
                    "blocks": [
                        {"type": "paragraph", "layer": "fact", "text": "Observed result[^s-0001]."},
                    ],
                }
            ],
            "footnotes": {"s-0001": "Example source."},
            "generated_from": "report.md",
            "layer_source": "heuristic",
            "sources": [
                {
                    "id": "s-0001",
                    "title": "Example",
                    "publisher": "Publisher",
                    "grade": "E1",
                    "locator": "https://example.com/source",
                    "retrieved_at": "2026-11-03",
                    "source_type": "paper",
                    "tool": "manual",
                }
            ],
        }
        self.source = self.project / "report/document.json"
        self.source.write_text(json.dumps(self.document, ensure_ascii=False), encoding="utf-8")

    def test_converts_independent_plans_from_same_snapshot(self):
        docx_plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-document-plan-v1",
            output_format="docx",
        )
        html_plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-experience-plan-v1",
            output_format="html",
        )
        self.assertEqual(validate_report_plan(docx_plan, "docx"), [])
        self.assertEqual(validate_report_plan(html_plan, "html"), [])
        self.assertEqual(docx_plan["snapshot"], html_plan["snapshot"])
        self.assertEqual(docx_plan["source"]["sha256"], html_plan["source"]["sha256"])
        self.assertEqual(docx_plan["artifact_id"], "a-document-plan-v1")
        self.assertEqual(html_plan["artifact_id"], "a-experience-plan-v1")
        self.assertEqual(html_plan["navigation"][0]["id"], "s1")

    def test_rejects_missing_plan_artifact_id(self):
        plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-document-plan-v1",
            output_format="docx",
        )
        plan.pop("artifact_id")
        self.assertTrue(any("artifact_id" in error for error in validate_report_plan(plan, "docx")))

    def test_rejects_navigation_to_missing_section(self):
        plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-experience-plan-v1",
            output_format="html",
        )
        plan["navigation"].append({"id": "missing", "title": "Missing", "level": 1})
        self.assertTrue(any("navigation" in error for error in validate_report_plan(plan, "html")))

    def test_builds_self_contained_html(self):
        plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-experience-plan-v1",
            output_format="html",
        )
        output = build_report(self.project, plan, "output/report.html")
        inspection = inspect_report_output(output)
        self.assertTrue(output.is_file())
        self.assertTrue(inspection["self_contained"])
        self.assertEqual(inspection["sections"], 1)
        self.assertEqual(inspection["reference_sections"], 1)
        self.assertGreaterEqual(inspection["citations"], 1)

    def test_builds_docx_to_explicit_path(self):
        if not DOCX_AVAILABLE:
            self.skipTest("python-docx not installed")
        plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-document-plan-v1",
            output_format="docx",
        )
        output = build_report(self.project, plan, "output/report.docx")
        inspection = inspect_report_output(output)
        self.assertTrue(output.is_file())
        self.assertEqual(inspection["format"], "docx")
        self.assertGreater(inspection["paragraphs"], 0)

    def test_docx_figures_use_context_caption_and_keep_layout_together(self):
        if not DOCX_AVAILABLE:
            self.skipTest("python-docx not installed")
        image_path = self.project / "assets/structure.png"
        image_path.parent.mkdir(parents=True)
        Image.new("RGB", (180, 320), "white").save(image_path)
        self.document["sections"][0]["blocks"] = [
            {"type": "heading", "level": 3, "text": "结构图"},
            {"type": "paragraph", "layer": "fact", "text": "**完整结构**"},
            {"type": "figure", "layer": "fact", "src": "assets/structure.png", "caption": ""},
        ]
        self.source.write_text(json.dumps(self.document, ensure_ascii=False), encoding="utf-8")
        plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-document-plan-v1",
            output_format="docx",
        )
        output = build_report(self.project, plan, "output/report.docx")
        document = docx.Document(output)
        texts = [paragraph.text for paragraph in document.paragraphs]
        self.assertIn("图 · 完整结构", texts)
        self.assertNotIn("图 · 图", texts)
        images = [
            paragraph
            for paragraph in document.paragraphs
            if paragraph._p.xpath(".//w:drawing")
        ]
        self.assertTrue(images[-1].paragraph_format.keep_with_next)
        self.assertLessEqual(document.inline_shapes[0].height, Cm(9.5))
        caption = next(paragraph for paragraph in document.paragraphs if paragraph.text == "图 · 完整结构")
        self.assertFalse(caption.paragraph_format.keep_with_next)
        with zipfile.ZipFile(output) as archive:
            xml = archive.read("word/document.xml").decode("utf-8")
        self.assertIn('TOC \\o "1-2"', xml)

    def test_output_must_stay_inside_project(self):
        plan = convert_legacy_report(
            self.project,
            self.source,
            snapshot="a-ir-v1",
            plan_id="a-experience-plan-v1",
            output_format="html",
        )
        with self.assertRaises(ProjectError):
            build_report(self.project, plan, Path(self.tmp.name) / "outside.html")


if __name__ == "__main__":
    unittest.main()
