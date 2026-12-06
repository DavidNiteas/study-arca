"""归档 CLI（P2.4 任务⑥）：`sa session archive|versions|cite`。

断言点：单行 JSON 回执（P2.1 输出纪律）、`--part` 可重复、语义拒绝走 stderr + 退出码 2、
引用端到端（cite 后目标网络里出现带版本坐标的 forked 节点）。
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

from session_support import template_data

from study_arca import refs
from study_arca.cli import main
from study_arca.network import ops as network_ops

FIXED_TS = "2026-11-30T00:00:00+00:00"


class ArchiveCliTestCase(unittest.TestCase):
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
        self.project = refs.resolve_project(str(self.project_root))
        self.register()
        self.session_dir = self.new_session("Source", "source")
        self.source = refs.resolve_session(str(self.session_dir))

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

    def register(self) -> dict:
        path = self.root / "tpl.json"
        path.write_text(json.dumps(template_data(), ensure_ascii=False), encoding="utf-8")
        return self.run_ok(["template", "register", str(self.project_root), "--file", str(path)])

    def new_session(self, title: str, slug: str) -> Path:
        payload = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", title, "--slug", slug]
        )
        return Path(payload["session_ref"])

    def network_with_conclusion(self, session) -> str:
        network_ops.init_network(session, created_at=FIXED_TS)
        basis = network_ops.add_node(
            session, type="source", label="论文A", created_at=FIXED_TS
        )["node"]["node_id"]
        conclusion = network_ops.add_node(
            session,
            type="structured",
            label="结论1",
            props={"part": "body.conclusions"},
            created_at=FIXED_TS,
        )["node"]["node_id"]
        network_ops.link(
            session, rel="basis", from_node=conclusion, to_node=basis, created_at=FIXED_TS
        )
        return conclusion


class SessionArchiveCliTests(ArchiveCliTestCase):
    def test_archive_then_versions_reports_chain(self):
        self.network_with_conclusion(self.source)
        receipt = self.run_ok(
            ["session", "archive", str(self.session_dir), "--note", "可以拿去用"]
        )
        self.assertEqual(receipt["command"], "session archive")
        self.assertEqual(receipt["status"], "committed")
        self.assertEqual(receipt["version"], "v1")
        self.assertTrue(receipt["snapshot_id"].startswith("snap_"))
        self.assertEqual(receipt["nodes"], 2)
        self.assertEqual(receipt["edges"], 1)
        self.assertEqual(receipt["lifecycle"], "archived")
        self.assertTrue(Path(receipt["slice_path"]).is_file())

        report = self.run_ok(["session", "versions", str(self.session_dir)])
        self.assertEqual(report["command"], "session versions")
        self.assertEqual(report["current"], "v1")
        self.assertEqual(report["versions"], ["v1"])
        self.assertTrue(report["consistent"])
        self.assertEqual(report["rows"][0]["template_sha256"], receipt["template_sha256"])

    def test_archive_part_flag_is_repeatable_and_partial_keeps_lifecycle(self):
        self.network_with_conclusion(self.source)
        receipt = self.run_ok(
            ["session", "archive", str(self.session_dir), "--part", "body.conclusions"]
        )
        self.assertFalse(receipt["full"])
        self.assertEqual(receipt["parts"], ["body.conclusions"])
        self.assertEqual(receipt["lifecycle"], "active")
        self.assertIsNone(receipt["note"])

        report = self.run_ok(["session", "versions", str(self.session_dir)])
        self.assertEqual(report["parts"], {"v1": ["body.conclusions"]})

    def test_archive_unknown_part_is_semantic_rejection(self):
        code, out, err = self.run_cli(
            ["session", "archive", str(self.session_dir), "--part", "body.nope"]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out.strip(), "")
        self.assertIn("没有 part", err)

    def test_versions_on_session_without_archive(self):
        report = self.run_ok(["session", "versions", str(self.session_dir)])
        self.assertIsNone(report["current"])
        self.assertEqual(report["versions"], [])
        self.assertEqual(report["rows"], [])
        self.assertTrue(report["consistent"])


class SessionCiteCliTests(ArchiveCliTestCase):
    def test_cite_end_to_end_forks_nodes_with_version_coordinate(self):
        self.network_with_conclusion(self.source)
        self.run_ok(["session", "archive", str(self.session_dir), "--note", "v1"])

        target_dir = self.new_session("Consumer", "consumer")
        target = refs.resolve_session(str(target_dir))
        network_ops.init_network(target, created_at=FIXED_TS)

        receipt = self.run_ok(
            [
                "session", "cite", str(target_dir),
                "--from", str(self.session_dir),
                "--version", "v1",
            ]
        )
        self.assertEqual(receipt["command"], "session cite")
        self.assertEqual(receipt["source_version"], "v1")
        self.assertEqual(receipt["counts"], {"nodes": 2, "edges": 1})
        self.assertEqual(set(receipt["drift"].values()), {"unchanged"})

        network = json.loads(target.network_path.read_text(encoding="utf-8"))
        self.assertEqual(len(network["nodes"]), 2)
        for node in network["nodes"]:
            self.assertEqual(node["forked_from"]["archive_version"], "v1")
            self.assertEqual(node["forked_from"]["session_id"], self.source.session_id)

    def test_cite_without_version_is_rejected(self):
        self.network_with_conclusion(self.source)
        self.run_ok(["session", "archive", str(self.session_dir)])
        target_dir = self.new_session("Consumer", "consumer")
        code, out, err = self.run_cli(
            ["session", "cite", str(target_dir), "--from", str(self.session_dir)]
        )
        self.assertEqual(code, 2)
        self.assertIn("--version", err)

    def test_cite_unknown_version_is_rejected(self):
        self.network_with_conclusion(self.source)
        self.run_ok(["session", "archive", str(self.session_dir)])
        target_dir = self.new_session("Consumer", "consumer")
        network_ops.init_network(refs.resolve_session(str(target_dir)), created_at=FIXED_TS)
        code, out, err = self.run_cli(
            [
                "session", "cite", str(target_dir),
                "--from", str(self.session_dir),
                "--version", "v7",
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("切片不存在", err)

    def test_cite_self_reference_exit_code_2(self):
        """P2-1（终修）：CLI 路径同样硬拒自引（退码 2 + 说明引用语义）。"""

        self.network_with_conclusion(self.source)
        self.run_ok(["session", "archive", str(self.session_dir)])
        code, out, err = self.run_cli(
            [
                "session", "cite", str(self.session_dir),
                "--from", str(self.session_dir),
                "--version", "v1",
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out.strip(), "")
        self.assertIn("同一个 session", err)
        self.assertIn("他人", err)


class SessionVersionsDegradeCliTests(ArchiveCliTestCase):
    def test_versions_reports_invalid_slice_and_keeps_rc_zero(self):
        """P3-1：坏切片降级为 `invalid` + stderr [WARN]，命令仍然成功（退码 0）。"""

        self.network_with_conclusion(self.source)
        self.run_ok(["session", "archive", str(self.session_dir), "--note", "v1"])
        self.run_ok(["session", "archive", str(self.session_dir), "--note", "v2"])
        self.source.archive_slice_path("v2").write_text("{坏掉", encoding="utf-8")

        code, out, err = self.run_cli(["session", "versions", str(self.session_dir)])
        self.assertEqual(code, 0, err)
        report = self.single_json(out)
        self.assertEqual([row["version"] for row in report["rows"]], ["v1", "v2"])
        self.assertEqual([item["version"] for item in report["invalid"]], ["v2"])
        self.assertFalse(report["consistent"])
        self.assertIn("[WARN]", err)


if __name__ == "__main__":
    unittest.main()
