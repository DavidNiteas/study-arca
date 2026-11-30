"""Preview inspection, contact sheet and validation tests."""

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from study_arca.preview import inspect_native, make_contact_sheets, validate_preview

try:
    from pptx import Presentation
    from pptx.util import Inches
    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _image(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 180), "#FFFFFF").save(path)

    def test_contact_sheets_cover_every_page(self):
        previews = []
        for index in range(7):
            path = self.root / "previews" / f"{index + 1:02d}.png"
            self._image(path)
            previews.append(path)
        sheets = make_contact_sheets(previews, self.root, per_sheet=6, columns=2)
        self.assertEqual(len(sheets), 3)
        self.assertTrue((self.root / "contact-1.jpg").is_file())
        self.assertTrue((self.root / "contact-2.jpg").is_file())
        self.assertTrue((self.root / "all-slides-overview.jpg").is_file())

    def test_inspect_native_counts_slides_shapes_and_notes(self):
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        path = self.root / "test.pptx"
        presentation = Presentation()
        for number, note in ((1, "note one"), (2, "")):
            slide = presentation.slides.add_slide(presentation.slide_layouts[6])
            box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
            box.text = f"slide {number}"
            if note:
                slide.notes_slide.notes_text_frame.text = note
        presentation.save(path)
        result = inspect_native(path)
        self.assertEqual(result["slides"], 2)
        self.assertEqual(result["shapes"], 2)
        self.assertEqual(result["text_objects"], 2)
        self.assertEqual(result["slides_with_notes"], 1)

    def test_validate_preview_checks_required_artifacts(self):
        output = self.root / "render"
        for index in range(1, 3):
            self._image(output / "previews" / f"{index:02d}.png")
        self._image(output / "all-slides-overview.jpg")
        (output / "deck.pdf").write_bytes(b"%PDF-test")
        (output / "measurements.json").write_text(
            json.dumps({"slides": 2}),
            encoding="utf-8",
        )
        self.assertEqual(validate_preview(output, expected_slides=2), [])
        (output / "all-slides-overview.jpg").unlink()
        self.assertTrue(any("overview" in error for error in validate_preview(output, expected_slides=2)))


if __name__ == "__main__":
    unittest.main()
