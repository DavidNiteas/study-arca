"""Regression checks for the bilingual human documentation system."""
import re
import unittest
from pathlib import Path
from urllib.parse import unquote


PRODUCT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")

DOCUMENT_PAIRS = {
    "00-使用指南.md": "00-getting-started.md",
    "01-调研治理.md": "01-research-principles.md",
    "02-项目布局.md": "02-project-layout.md",
    "03-证据与溯源.md": "03-evidence-and-traceability.md",
    "04-工作流.md": "04-workflow.md",
    "05-报告规范.md": "05-reporting.md",
    "06-数据源地图.md": "06-data-source-map.md",
    "07-交付与PPT.md": "07-delivery-and-ppt.md",
    "08-调研军火库.md": "08-research-toolbox.md",
    "09-专业调研循环.md": "09-research-loop.md",
    "11-PPT设计方法与模式.md": "11-ppt-design.md",
    "12-系统定位与能力管理.md": "12-system-scope.md",
    "13-研究分析与论证.md": "13-analysis-and-argument.md",
    "14-产品组件与资产.md": "14-product-components.md",
    "15-工作区身份工单与方言.md": "15-workspaces-and-programs.md",
    "16-复盘对齐与适配输出.md": "16-synthesis-and-output.md",
    "17-研究协作角色.md": "17-collaboration-roles.md",
    "18-报告编排与输出.md": "18-report-orchestration.md",
}

PRESENTATION_PAIRS = {
    "README.md": "README.md",
    "fungicide-diagrams.md": "fungicide-diagrams.md",
    "long-research-deck.md": "long-research-deck.md",
}

AGENT_ONLY_NUMBERED = {"10-代理工作协议.md"}


class DocumentationTests(unittest.TestCase):
    def _markdown_files(self):
        roots = [
            PRODUCT / "README.md",
            PRODUCT / "README.en.md",
            PRODUCT / "AGENTS.md",
        ]
        return roots + sorted((PRODUCT / "docs").rglob("*.md")) + sorted(
            (PRODUCT / ".agents").rglob("*.md")
        )

    def test_relative_markdown_links_resolve(self):
        missing = []
        for path in self._markdown_files():
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for match in LINK_RE.finditer(text):
                raw = match.group(1).strip().strip("<>")
                target = raw.split("#", 1)[0]
                if not target or target.startswith(("http://", "https://", "mailto:", "/")):
                    continue
                resolved = (path.parent / unquote(target)).resolve()
                if not resolved.exists():
                    missing.append(f"{path.relative_to(PRODUCT)} -> {raw}")
        self.assertEqual(missing, [])

    def test_human_entry_is_linked(self):
        guide = PRODUCT / "docs" / "00-使用指南.md"
        self.assertTrue(guide.is_file())
        linked_by = [
            PRODUCT / "README.md",
            PRODUCT / "AGENTS.md",
            PRODUCT / "docs" / "README.md",
        ]
        for path in linked_by:
            text = path.read_text(encoding="utf-8")
            self.assertIn("00-使用指南.md", text, path.relative_to(PRODUCT).as_posix())

    def test_all_numbered_product_docs_are_indexed(self):
        index = (PRODUCT / "docs" / "README.md").read_text(encoding="utf-8")
        numbered = sorted((PRODUCT / "docs").glob("[0-9][0-9]-*.md"))
        self.assertTrue(numbered)
        self.assertEqual(
            {path.name for path in numbered},
            set(DOCUMENT_PAIRS) | AGENT_ONLY_NUMBERED,
        )
        for path in numbered:
            self.assertIn(path.name, index, path.name)

    def test_documentation_is_bilingual(self):
        readme = PRODUCT / "README.md"
        readme_en = PRODUCT / "README.en.md"
        self.assertIn("[English](README.en.md)", readme.read_text(encoding="utf-8"))
        self.assertIn("[中文](README.md)", readme_en.read_text(encoding="utf-8"))

        index = PRODUCT / "docs" / "README.md"
        index_en = PRODUCT / "docs" / "en" / "README.md"
        self.assertIn("[English](en/README.md)", index.read_text(encoding="utf-8"))
        self.assertIn("[中文](../README.md)", index_en.read_text(encoding="utf-8"))

        missing_pairs = []
        missing_switches = []
        for chinese_name, english_name in DOCUMENT_PAIRS.items():
            chinese = PRODUCT / "docs" / chinese_name
            english = PRODUCT / "docs" / "en" / english_name
            if not english.is_file():
                missing_pairs.append(english.relative_to(PRODUCT).as_posix())
                continue
            if f"[English](en/{english_name})" not in chinese.read_text(encoding="utf-8"):
                missing_switches.append(f"{chinese_name} -> {english_name}")
            if f"[中文](../{chinese_name})" not in english.read_text(encoding="utf-8"):
                missing_switches.append(f"{english_name} -> {chinese_name}")

        for chinese_name, english_name in PRESENTATION_PAIRS.items():
            chinese = PRODUCT / "docs" / "presentation" / chinese_name
            english = PRODUCT / "docs" / "en" / "presentation" / english_name
            if not english.is_file():
                missing_pairs.append(english.relative_to(PRODUCT).as_posix())
                continue
            if f"[English](../en/presentation/{english_name})" not in chinese.read_text(
                encoding="utf-8"
            ):
                missing_switches.append(f"presentation/{chinese_name} -> {english_name}")
            if f"[中文](../../presentation/{chinese_name})" not in english.read_text(
                encoding="utf-8"
            ):
                missing_switches.append(f"en/presentation/{english_name} -> {chinese_name}")

        self.assertEqual(missing_pairs, [])
        self.assertEqual(missing_switches, [])

    def test_every_english_document_links_back_to_chinese(self):
        english_root = PRODUCT / "docs" / "en"
        missing = []
        for path in sorted(english_root.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            if "[中文](" not in text:
                missing.append(path.relative_to(PRODUCT).as_posix())
        self.assertEqual(missing, [])

    def test_agent_facing_documents_are_chinese_only(self):
        agent_facing = [
            PRODUCT / "AGENTS.md",
            PRODUCT / "docs" / "10-代理工作协议.md",
            *sorted((PRODUCT / ".agents").rglob("*.md")),
        ]
        bilingual_links = []
        for path in agent_facing:
            text = path.read_text(encoding="utf-8")
            if "[English](" in text:
                bilingual_links.append(path.relative_to(PRODUCT).as_posix())
        self.assertEqual(bilingual_links, [])
        self.assertFalse((PRODUCT / "docs" / "en" / "10-agent-protocol.md").exists())


if __name__ == "__main__":
    unittest.main()
