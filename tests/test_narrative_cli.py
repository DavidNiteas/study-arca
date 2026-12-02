"""叙事元类 CLI（P2.5 任务⑤）：与 session 命令族对称。

护栏：
- `sa section|chapter|book new|list|show` 单行 JSON 回执；
- `new --cite` 写入跨级引用，缺目标即拒（退码 2）；
- `archive/versions/cite` 与 session 同一实现；
- `sa network` 对叙事级实体同样可用（迷你网络）；
- 模板注册按级别校验骨架（ntl- 模板必须摘要+正文）。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from narrative_support import narrative_template
from session_support import template_data

from study_arca.cli import main


class NarrativeCliCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(self.cache)}, clear=False)
        env.start()
        self.addCleanup(env.stop)

        self.arca_root = self.root / "arca"
        self.space_root = self.arca_root / "research"
        self.run_ok(["arca", "init", str(self.arca_root), "--name", "demo"])
        self.run_ok(["space", "create", str(self.arca_root), "--name", "research"])
        payload = self.run_ok(
            ["project", "new", str(self.space_root), "--title", "Demo", "--slug", "demo"]
        )
        self.project_root = self.space_root / payload["project_id"]
        self._files = 0

    # -- 工具 ---------------------------------------------------------------

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_ok(self, argv: list[str]) -> dict:
        code, out, err = self.run_cli(argv)
        self.assertEqual(code, 0, err)
        return self.single_json(out)

    def single_json(self, text: str) -> dict:
        line = text.strip()
        self.assertEqual(line.count("\n"), 0, f"新 CLI 输出必须是单行 JSON：{line!r}")
        return json.loads(line)

    def register_template(self, data: dict) -> dict:
        self._files += 1
        path = self.root / f"tpl-{self._files}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return self.run_ok(
            ["template", "register", str(self.project_root), "--file", str(path)]
        )

    def register_narrative(self, kind: str) -> dict:
        return self.register_template(narrative_template(kind))


class NarrativeEntityCliTests(NarrativeCliCase):
    def test_section_new_list_show(self):
        self.register_narrative("section")
        created = self.run_ok(
            [
                "section",
                "new",
                str(self.project_root),
                "--template",
                "ntl-section",
                "--title",
                "第一节",
                "--slug",
                "one",
            ]
        )
        self.assertEqual(created["status"], "committed")
        self.assertEqual(created["command"], "section new")
        self.assertRegex(created["entity_id"], r"^sec-\d{8}-one$")
        self.assertEqual(created["kind"], "section")

        listing = self.run_ok(["section", "list", str(self.project_root)])
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["entities"][0]["entity_id"], created["entity_id"])

        with contextlib.chdir(self.project_root):
            shown = self.run_ok(["section", "show", created["entity_id"]])
        self.assertEqual(shown["entity_id"], created["entity_id"])
        self.assertEqual(shown["card"]["schema"], "arca.section/1")
        self.assertEqual(shown["lifecycle"], "active")
        self.assertEqual(shown["cites"], [])

    def test_book_new_with_cite_flags(self):
        self.register_template(template_data())
        self.register_narrative("book")
        session = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "会话",
                "--slug",
                "c1",
            ]
        )
        book = self.run_ok(
            [
                "book",
                "new",
                str(self.project_root),
                "--template",
                "ntl-book",
                "--title",
                "书",
                "--slug",
                "b1",
                "--cite",
                f"session:{session['session_id']}",
            ]
        )
        self.assertEqual(book["kind"], "book")
        self.assertEqual(book["card"]["cites"][0]["id"], session["session_id"])

    def test_cite_missing_target_exits_2(self):
        self.register_narrative("book")
        code, out, err = self.run_cli(
            [
                "book",
                "new",
                str(self.project_root),
                "--template",
                "ntl-book",
                "--title",
                "坏引",
                "--slug",
                "bad",
                "--cite",
                "session:ses-20261131-ghost",
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("不存在", err)
        self.assertEqual(list(self.project_root.glob("bk-*")), [])

    def test_new_requires_title_and_template_is_optional(self):
        self.register_narrative("section")
        # P3.3 W3：--template 不再必填——省略即按元类骨架实例化（编排层不发业务模板）
        created = self.run_ok(
            ["section", "new", str(self.project_root), "--title", "无模板", "--slug", "bare"]
        )
        self.assertIsNone(created["template_id"])
        self.assertEqual(created["parts"].keys(), {"abstract", "body"})
        code, _, err = self.run_cli(
            ["section", "new", str(self.project_root), "--template", "ntl-section"]
        )
        self.assertEqual(code, 2)
        self.assertIn("--title", err)

    def test_archive_and_versions_cli(self):
        self.register_narrative("chapter")
        created = self.run_ok(
            [
                "chapter",
                "new",
                str(self.project_root),
                "--template",
                "ntl-chapter",
                "--title",
                "章",
                "--slug",
                "c1",
            ]
        )
        published = self.run_ok(
            ["chapter", "archive", str(Path(created["entity_ref"])), "--note", "拿去用"]
        )
        self.assertEqual(published["command"], "chapter archive")
        self.assertEqual(published["version"], "v1")
        report = self.run_ok(["chapter", "versions", str(Path(created["entity_ref"]))])
        self.assertEqual(report["versions"], ["v1"])
        self.assertTrue(report["consistent"])

    def test_network_cli_on_narrative_entity(self):
        self.register_narrative("section")
        created = self.run_ok(
            [
                "section",
                "new",
                str(self.project_root),
                "--template",
                "ntl-section",
                "--title",
                "网络节",
                "--slug",
                "net",
            ]
        )
        entity_path = str(Path(created["entity_ref"]))
        init = self.run_ok(["network", "init", entity_path])
        self.assertRegex(init["network_id"], r"^net-\d{8}-net$")
        shown = self.run_ok(["network", "show", entity_path])
        self.assertEqual(shown["node_count"], 0)
        code, out, err = self.run_cli(["network", "lint", entity_path])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.single_json(out)["status"], "ok")

    def test_section_cite_chapter_exits_2(self):
        """P2-1 终修：初审原探针——section --cite chapter:… 必须退码 2 且不落盘。"""

        self.register_narrative("section")
        self.register_narrative("chapter")
        chapter = self.run_ok(
            [
                "chapter",
                "new",
                str(self.project_root),
                "--template",
                "ntl-chapter",
                "--title",
                "章",
                "--slug",
                "upper",
            ]
        )
        code, out, err = self.run_cli(
            [
                "section",
                "new",
                str(self.project_root),
                "--template",
                "ntl-section",
                "--title",
                "向上引",
                "--slug",
                "up",
                "--cite",
                f"chapter:{chapter['entity_id']}",
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("chapter", err)
        self.assertEqual(list(self.project_root.glob("sec-*-up")), [])

    def test_kind_mismatch_is_rejected(self):
        self.register_template(template_data())
        self.register_narrative("section")
        session = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "会话",
                "--slug",
                "m1",
            ]
        )
        with contextlib.chdir(self.project_root):
            code, out, err = self.run_cli(["section", "show", session["session_id"]])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("section", err)


class NarrativeTemplateCliTests(NarrativeCliCase):
    def test_ntl_template_registers_and_lists(self):
        row = self.register_narrative("section")
        self.assertEqual(row["template_id"], "ntl-section")
        self.assertTrue(
            (self.project_root / ".templates" / "ntl-section.1.json").is_file()
        )
        listing = self.run_ok(["template", "list", str(self.project_root)])
        ids = {item["template_id"] for item in listing["templates"]}
        self.assertIn("ntl-section", ids)

    def test_ntl_template_without_body_is_refused(self):
        data = narrative_template("section")
        data["sections"] = [item for item in data["sections"] if item["part"] != "body"]
        self._files += 1
        path = self.root / "bad.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.run_cli(
            ["template", "register", str(self.project_root), "--file", str(path)]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("骨架", err)


if __name__ == "__main__":
    unittest.main()
