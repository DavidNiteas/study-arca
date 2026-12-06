"""生命周期 + 体检的 CLI 面（P3.2 ①③）：四族命令对称暴露。

护栏：

- `sa session|section|chapter|book suspend/resume <ref>` 单行 JSON 回执、状态与原因落卡；
- 归档实体上 suspend/resume → stderr + 退出码 2（归档态优先）；
- `sa <entity> check` 干净实体退 0、手改卡退 1（fail 不是崩溃）；
- `sa project check` 项目级汇总同理（fail → 1）。
"""

from __future__ import annotations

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


class LifecycleCliCase(unittest.TestCase):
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
        self.register_template(template_data())
        for kind in ("section", "chapter", "book"):
            self.register_template(narrative_template(kind))
        created = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "会话",
                "--slug",
                "life",
            ]
        )
        self.session_dir = Path(created["session_ref"])
        self.session_id = created["session_id"]
        self.narrative = {}
        for kind in ("section", "chapter", "book"):
            row = self.run_ok(
                [
                    kind,
                    "new",
                    str(self.project_root),
                    "--template",
                    f"ntl-{kind}",
                    "--title",
                    f"{kind}实体",
                    "--slug",
                    f"life-{kind}",
                ]
            )
            self.narrative[kind] = Path(row["entity_ref"])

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


class SuspendResumeCliTests(LifecycleCliCase):
    def test_session_suspend_resume_cli(self):
        suspended = self.run_ok(
            ["session", "suspend", str(self.session_dir), "--note", "等外部输入"]
        )
        self.assertEqual(suspended["command"], "session suspend")
        self.assertEqual(suspended["status"], "committed")
        self.assertTrue(suspended["changed"])
        self.assertEqual(suspended["lifecycle"], "suspended")
        self.assertEqual(suspended["suspended_note"], "等外部输入")

        again = self.run_ok(["session", "suspend", str(self.session_dir)])
        self.assertFalse(again["changed"], "重复 suspend 幂等")

        resumed = self.run_ok(["session", "resume", str(self.session_dir)])
        self.assertEqual(resumed["command"], "session resume")
        self.assertEqual(resumed["lifecycle"], "active")
        self.assertIsNone(resumed["suspended_note"])

        idempotent = self.run_ok(["session", "resume", str(self.session_dir)])
        self.assertFalse(idempotent["changed"])

        shown = self.run_ok(["session", "show", str(self.session_dir)])
        self.assertEqual(shown["lifecycle"], "active")

    def test_every_family_supports_suspend_resume(self):
        for kind, path in self.narrative.items():
            with self.subTest(kind=kind):
                suspended = self.run_ok([kind, "suspend", str(path)])
                self.assertEqual(suspended["command"], f"{kind} suspend")
                self.assertEqual(suspended["lifecycle"], "suspended")
                self.assertEqual(suspended["kind"], kind)

                resumed = self.run_ok([kind, "resume", str(path)])
                self.assertEqual(resumed["command"], f"{kind} resume")
                self.assertEqual(resumed["lifecycle"], "active")

    def test_suspend_archived_entity_exits_2(self):
        self.run_ok(["session", "archive", str(self.session_dir), "--note", "归档"])
        for action in ("suspend", "resume"):
            with self.subTest(action=action):
                code, out, err = self.run_cli(["session", action, str(self.session_dir)])
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("已归档", err)

    def test_blank_note_exits_2(self):
        code, out, err = self.run_cli(
            ["session", "suspend", str(self.session_dir), "--note", "   "]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("--note", err)


class CheckCliTests(LifecycleCliCase):
    def test_clean_entity_check_exits_0(self):
        code, out, err = self.run_cli(["session", "check", str(self.session_dir)])
        self.assertEqual(code, 0, err)
        report = self.single_json(out)
        self.assertEqual(report["command"], "session check")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(report["checks"]), 9)
        self.assertIn("== session", err)

    def test_hand_edited_card_exits_1(self):
        path = self.session_dir / "files" / "session.json"
        path.write_bytes(path.read_bytes() + b"\n")
        code, out, err = self.run_cli(["session", "check", str(self.session_dir)])
        self.assertEqual(code, 1)
        report = self.single_json(out)
        self.assertEqual(report["status"], "fail")
        names = {item["name"]: item["status"] for item in report["checks"]}
        self.assertEqual(names["card_file_hash"], "fail")
        self.assertIn("✗", err)

    def test_narrative_check_cli(self):
        code, out, err = self.run_cli(["section", "check", str(self.narrative["section"])])
        self.assertEqual(code, 0, err)
        report = self.single_json(out)
        self.assertEqual(report["kind"], "section")
        self.assertEqual(report["status"], "ok")

    def test_project_check_cli(self):
        code, out, err = self.run_cli(["project", "check", str(self.project_root)])
        self.assertEqual(code, 0, err)
        report = self.single_json(out)
        self.assertEqual(report["command"], "project check")
        self.assertEqual(report["counts"]["ok"], 4)

        page = self.session_dir / "files" / "session.json"
        page.write_bytes(page.read_bytes() + b"\n")
        code, out, err = self.run_cli(["project", "check", str(self.project_root)])
        self.assertEqual(code, 1)
        report = self.single_json(out)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["counts"]["fail"], 1)


if __name__ == "__main__":
    unittest.main()
