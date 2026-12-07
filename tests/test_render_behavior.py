"""P6.2b：render 系（HTML / DOCX / PPTX）行为测试。

P4.4 只做过「命令能跑」的零覆盖冒烟；本文件补**内容级**断言：

- `render build/html/docx`（v0 research 工作区 Markdown 链）：标题、章节、引用、
  来源附录、表格、图（data URI / inline shape）都真的进了产物；
- `deck convert/build`（DeckPlan + RenderLayout 原生链）：页数、标题/正文文本、
  备注；
- 缺依赖护栏已在 `test_install_experience`（D-48）覆盖，本文件只跑有依赖正路径。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from PIL import Image

from study_arca.cli import main
from study_arca.deck import build_pptx, convert_legacy_deck
from study_arca.project import new_project
from study_arca.render import build_document, render_html, write_document

try:
    import docx  # noqa: F401

    DOCX_AVAILABLE = True
except ImportError:  # pragma: no cover
    DOCX_AVAILABLE = False

try:
    from pptx import Presentation

    PPTX_AVAILABLE = True
except ImportError:  # pragma: no cover
    PPTX_AVAILABLE = False


REPORT_MD = """# 呈现行为测试报告

> 版本：v1.0 ｜ as-of：2026-12-04 ｜ `p-20261130-render`

## 第一部分 结论

底座可以承载调研循环。[^s-0001]

- 轮次 = 任务 session
- 来源 = source / material 节点

> 推论：限制主要在一手来源。

| 指标 | 状态 |
|---|---|
| 归档切片 | 可用 |

![结构示意](../../../analysis/diagrams/flow.png)

## 第二部分 选项

A 路径与 B 路径对称呈现，条件与代价分别标注。

[^s-0001]: 内部说明 §2
"""


class RenderBehaviorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = new_project(
            "render-behavior",
            "呈现行为测试",
            root=self.tmp.name,
            date="2026-11-30",
            git=False,
            workflow="cycle",
        )
        report_md = self.project / "deliverables/report/v1.0/report.md"
        report_md.parent.mkdir(parents=True, exist_ok=True)
        report_md.write_text(REPORT_MD, encoding="utf-8")

        image = self.project / "analysis/diagrams/flow.png"
        image.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 180), "#EEF2F7").save(image)

        meta = self.project / "search/s-0001/meta.json"
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(
            json.dumps(
                {
                    "id": "s-0001",
                    "title": "内部说明",
                    "publisher": "工程内部",
                    "evidence_grade": "E3",
                    "locator": "docs/internal.md §2",
                    "retrieved_at": "2026-12-04",
                    "source_type": "note",
                    "tool": "manual",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    # -- v0 research Markdown → document → HTML/DOCX -----------------------

    def test_build_document_parses_structure_and_metadata(self):
        document = build_document(self.project)
        self.assertEqual(document["title"], "呈现行为测试报告")
        self.assertEqual(document["version"], "v1.0")
        self.assertEqual(document["as_of"], "2026-12-04")
        self.assertEqual(document["project"], "p-20261130-render")
        self.assertEqual([section["id"] for section in document["sections"]], ["s1", "s2"])
        kinds = [block["type"] for block in document["sections"][0]["blocks"]]
        self.assertTrue({"paragraph", "list", "callout", "table", "figure"} <= set(kinds))
        self.assertEqual(document["footnotes"]["s-0001"], "内部说明 §2")
        self.assertEqual(document["sources"][0]["title"], "内部说明")
        written = write_document(self.project, document)
        self.assertEqual(written, self.project / "report/document.json")

    def test_html_contains_sections_citations_table_figure_and_refs(self):
        write_document(self.project, build_document(self.project))
        output = render_html(self.project)
        text = output.read_text(encoding="utf-8")
        self.assertIn('section id="s1" class="doc-section level-2"', text)
        self.assertIn('section id="s2" class="doc-section level-2"', text)
        self.assertIn('href="#s1"', text)
        self.assertIn('class="cite', text)
        self.assertIn("data-layer=\"fact\"", text)
        self.assertIn("<table>", text)
        self.assertIn('<img src="data:image/png;base64,', text)
        self.assertIn('<figcaption>结构示意</figcaption>', text)
        self.assertIn('<ol class="refs">', text)
        self.assertIn('id="ref-s-0001"', text)
        self.assertIn("内部说明", text)
        self.assertNotRegex(text, r'(?:src|href)="https?://')

    def test_cli_render_html_and_docx_emit_files(self):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(main(["render", "html", str(self.project)]), 0)
            if DOCX_AVAILABLE:
                self.assertEqual(main(["render", "docx", str(self.project)]), 0)
        self.assertTrue((self.project / "report/index.html").is_file())
        if DOCX_AVAILABLE:
            self.assertTrue((self.project / "report/report.docx").is_file())

    def test_docx_contains_headings_table_figure_and_source_appendix(self):
        if not DOCX_AVAILABLE:
            self.skipTest("python-docx not installed")
        write_document(self.project, build_document(self.project))
        from study_arca.docx_render import render_docx

        output = render_docx(self.project)
        document = docx.Document(output)
        texts = [paragraph.text for paragraph in document.paragraphs]
        self.assertIn("呈现行为测试报告", texts)
        self.assertIn("第一部分 结论", texts)
        self.assertTrue(any("底座可以承载调研循环" in text for text in texts))
        self.assertIn("来源与引用", texts)
        self.assertTrue(any("内部说明" in text for text in texts))
        self.assertEqual(len(document.inline_shapes), 1)
        self.assertTrue(any(text == "图 · 结构示意" for text in texts))
        table = document.tables[0]
        cells = [cell.text for row in table.rows for cell in row.cells]
        self.assertIn("归档切片", cells)
        self.assertIn("可用", cells)

    # -- DeckPlan + RenderLayout → PPTX ------------------------------------

    def test_deck_build_has_expected_pages_and_texts(self):
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        content = {
            "schema": "sa.deck-content/1",
            "title": "呈现行为 deck",
            "texts": {"s01-title": "呈现行为 deck", "s02-title": "结论页", "s02-body": "正文主张"},
            "slides": [
                {"id": "s01", "title": "呈现行为 deck", "section": "封面", "layer": "fact"},
                {
                    "id": "s02",
                    "title": "结论页",
                    "section": "结论",
                    "layer": "fact",
                    "notes": "讲者备注",
                },
            ],
        }
        layout = {
            "schema": "sa.deck-layout/1",
            "canvas": [800, 450],
            "slides": [
                {
                    "id": "s01",
                    "background": "FFFFFF",
                    "elements": [
                        {"id": "title", "type": "text", "frame": [40, 40, 720, 80],
                         "content_ref": "s01-title", "size": 30, "color": "111111"},
                    ],
                },
                {
                    "id": "s02",
                    "background": "FFFFFF",
                    "elements": [
                        {"id": "title", "type": "text", "frame": [40, 40, 720, 70],
                         "content_ref": "s02-title", "size": 26, "color": "111111"},
                        {"id": "body", "type": "text", "frame": [40, 140, 720, 240],
                         "content_ref": "s02-body", "size": 18, "color": "222222"},
                    ],
                },
            ],
        }
        content_path = self.project / "report/deck-__content__.json"
        layout_path = self.project / "report/deck-layout.json"
        content_path.parent.mkdir(parents=True, exist_ok=True)
        content_path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
        layout_path.write_text(json.dumps(layout, ensure_ascii=False), encoding="utf-8")

        plan, render_layout = convert_legacy_deck(
            self.project,
            "report/deck-__content__.json",
            "report/deck-layout.json",
            snapshot="deck-v1",
            plan_id="deck-plan-v1",
            title="呈现行为 deck",
        )
        output = build_pptx(self.project, plan, render_layout, "report/deck.pptx")
        presentation = Presentation(output)
        self.assertEqual(len(presentation.slides), 2)
        slide_texts = [
            "\n".join(shape.text for shape in slide.shapes if shape.has_text_frame)
            for slide in presentation.slides
        ]
        self.assertIn("呈现行为 deck", slide_texts[0])
        self.assertIn("结论页", slide_texts[1])
        self.assertIn("正文主张", slide_texts[1])
        notes = [
            slide.notes_slide.notes_text_frame.text
            for slide in presentation.slides
            if slide.has_notes_slide
        ]
        self.assertIn("讲者备注", notes)


if __name__ == "__main__":
    unittest.main()

