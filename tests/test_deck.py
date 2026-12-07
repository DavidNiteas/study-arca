"""DeckPlan conversion, validation and PPTX compilation tests."""

import json
import tempfile
import unittest
from pathlib import Path

from study_arca.deck import build_pptx, convert_legacy_deck, validate_deck
from study_arca.project import ProjectError, new_project

try:
    from pptx import Presentation
    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False


class DeckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = new_project("deck-test", "Deck Test", root=self.tmp.name, git=False, workflow="cycle")
        self.plan = {
            "schema": "sa.deck-plan/1",
            "artifact_id": "a-plan-v1",
            "format": "pptx",
            "snapshot": "a-ir-v1",
            "title": "Test deck",
            "theme": {"font": "Microsoft YaHei"},
            "texts": {"s1-title": "Test title", "s1-body": "Body"},
            "slides": [{"id": "s1", "title": "Test title", "notes": "Speaker note"}],
        }
        self.layout = {
            "schema": "sa.render-layout/1",
            "plan": "a-plan-v1",
            "canvas": [800, 450],
            "slides": [{
                "id": "s1",
                "background": "#FFFFFF",
                "elements": [
                    {"id": "title", "type": "text", "frame": [40, 30, 720, 70], "content_ref": "s1-title", "size": 30, "color": "111111", "bold": True},
                    {"id": "body-bg", "type": "rect", "frame": [40, 130, 720, 260], "fill": "F0F0F0"},
                    {"id": "body", "type": "text", "frame": [60, 150, 680, 220], "content_ref": "s1-body", "size": 20, "color": "222222"},
                    {"id": "line", "type": "connector", "from": {"node": "title", "anchor": [0.5, 1]}, "to": {"node": "body-bg", "anchor": [0.5, 0]}, "stroke": "999999", "stroke_width": 1},
                ],
            }],
        }

    def test_validate_and_build_native_pptx(self):
        self.assertEqual(validate_deck(self.plan, self.layout), [])
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        out = build_pptx(self.p, self.plan, self.layout, "output/deck.pptx")
        self.assertTrue(out.is_file())
        presentation = Presentation(out)
        self.assertEqual(len(presentation.slides), 1)
        names = {shape.name for shape in presentation.slides[0].shapes}
        self.assertTrue({"title", "body-bg", "body", "line"} <= names)

    def test_converts_legacy_content_and_layout(self):
        content = {
            "schema": "sa.deck-content/1",
            "title": "Legacy deck",
            "texts": {"s01-title": "Legacy title"},
            "slides": [{"id": "s01", "title": "Legacy title", "section": "Cover", "sources": "", "layer": "fact", "notes": "Note"}],
        }
        layout = {
            "schema": "sa.deck-layout/1",
            "canvas": [800, 450],
            "slides": [{
                "id": "s01",
                "background": "FFFFFF",
                "elements": [
                    {"id": "title", "type": "text", "frame": [30, 30, 740, 80], "content_ref": "report/__content__.json#/texts/s01-title", "size": 28, "color": "111111"},
                    {"id": "inline", "type": "text", "frame": [30, 130, 740, 80], "text": "Inline copy", "size": 20, "color": "222222"},
                ],
            }],
        }
        content_path = self.p / "legacy/__content__.json"
        layout_path = self.p / "legacy/layout.json"
        content_path.parent.mkdir(parents=True)
        content_path.write_text(json.dumps(content), encoding="utf-8")
        layout_path.write_text(json.dumps(layout), encoding="utf-8")
        plan, converted = convert_legacy_deck(
            self.p,
            "legacy/__content__.json",
            "legacy/layout.json",
            snapshot="a-ir-v1",
            plan_id="a-plan-v1",
        )
        self.assertEqual(validate_deck(plan, converted), [])
        self.assertEqual(plan["artifact_id"], "a-plan-v1")
        self.assertEqual(plan["slides"][0]["section"], "Cover")
        self.assertIn("s01--inline", plan["texts"])
        self.assertEqual(converted["slides"][0]["elements"][0]["content_ref"], "s01-title")

    def test_rejects_missing_plan_artifact_id(self):
        broken = json.loads(json.dumps(self.plan))
        broken.pop("artifact_id")
        self.assertTrue(any("artifact_id" in error for error in validate_deck(broken, self.layout)))

    def test_rejects_missing_content_reference(self):
        broken = json.loads(json.dumps(self.layout))
        broken["slides"][0]["elements"][0]["content_ref"] = "missing"
        self.assertTrue(any("content_ref" in error for error in validate_deck(self.plan, broken)))

    def test_rejects_unknown_connector_target(self):
        broken = json.loads(json.dumps(self.layout))
        broken["slides"][0]["elements"][-1]["to"]["node"] = "missing"
        self.assertTrue(any("不存在元素" in error for error in validate_deck(self.plan, broken)))

    def test_output_must_stay_inside_project(self):
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        with self.assertRaises(ProjectError):
            build_pptx(self.p, self.plan, self.layout, Path(self.tmp.name) / "outside.pptx")


if __name__ == "__main__":
    unittest.main()

