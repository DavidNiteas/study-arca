"""network CLI 端到端测试（P2.3 任务⑤⑥）。

覆盖：`sa network init/show/lint/trace/fork`；单行 JSON 回执；语义拒绝走退出码 2；
lint 结构错误退出码 1（开放矛盾不影响退出码）。
"""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from network_support import FIXED_TS, NetworkWorkspaceTest

from study_arca.cli import main


class NetworkCliTest(NetworkWorkspaceTest):
    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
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


class InitShowLintCliTests(NetworkCliTest):
    def test_init_show_lint_roundtrip(self):
        payload = self.run_ok(["network", "init", str(self.session.root)])
        self.assertEqual(payload["status"], "committed")
        self.assertEqual(payload["network_id"], "net-20261130-demo")

        show = self.run_ok(["network", "show", str(self.session.root)])
        self.assertEqual(show["node_count"], 0)
        self.assertEqual(show["nodes_by_type"]["gap"], 0)

        self.add("source", "A")
        lint = self.run_ok(["network", "lint", str(self.session.root)])
        self.assertEqual(lint["status"], "ok")
        self.assertEqual(lint["errors"], [])
        self.assertEqual(lint["counts"]["nodes"], 1)

    def test_init_twice_exits_two(self):
        self.run_ok(["network", "init", str(self.session.root)])
        code, out, err = self.run_cli(["network", "init", str(self.session.root)])
        self.assertEqual(code, 2)
        self.assertIn("[ERROR]", err)
        self.assertEqual(out, "")

    def test_show_before_init_exits_two(self):
        code, _out, err = self.run_cli(["network", "show", str(self.session.root)])
        self.assertEqual(code, 2)
        self.assertIn("network init", err)

    def test_lint_structure_error_exits_one_but_reports_json(self):
        self.init_network()
        a = self.add("source", "A")
        b = self.add("material", "B")
        self.link("basis", b, a)
        network = self.read_network()
        network["edges"].append(
            {
                "edge_id": "e-x",
                "rel": "basis",
                "from": a,
                "to": b,
                "note": None,
                "created_at": FIXED_TS,
            }
        )
        self.write_network(network)
        code, out, _err = self.run_cli(["network", "lint", str(self.session.root)])
        self.assertEqual(code, 1)
        report = self.single_json(out)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(any("basis_cycle" in item for item in report["errors"]))

    def test_open_contradiction_keeps_exit_zero(self):
        self.init_network()
        a = self.add("source", "A")
        d = self.add("dispute", "争议")
        self.link("contradiction", d, a)
        code, out, _err = self.run_cli(["network", "lint", str(self.session.root)])
        self.assertEqual(code, 0)
        report = self.single_json(out)
        self.assertEqual(report["open_contradiction_count"], 1)
        self.assertEqual(report["errors"], [])

    def test_missing_network_lint_exits_one(self):
        code, out, _err = self.run_cli(["network", "lint", str(self.session.root)])
        self.assertEqual(code, 1)
        report = self.single_json(out)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(any("network_missing" in item for item in report["errors"]))


class TraceForkCliTests(NetworkCliTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.source = self.add("source", "论文 A")
        self.conclusion = self.add("structured", "结论 C")
        self.link("basis", self.conclusion, self.source)

    def test_trace_requires_node(self):
        code, _out, err = self.run_cli(["network", "trace", str(self.session.root)])
        self.assertEqual(code, 2)
        self.assertIn("--node", err)

    def test_trace_prints_chain(self):
        payload = self.run_ok(
            ["network", "trace", str(self.session.root), "--node", self.conclusion]
        )
        self.assertEqual(payload["chain_count"], 1)
        self.assertEqual(
            [node["node_id"] for node in payload["chains"][0]],
            [self.conclusion, self.source],
        )

    def test_trace_unknown_node_exits_two(self):
        code, _out, err = self.run_cli(
            ["network", "trace", str(self.session.root), "--node", "n-missing"]
        )
        self.assertEqual(code, 2)
        self.assertIn("节点不存在", err)

    def test_fork_across_sessions(self):
        _payload, other = self.new_session(title="Other", slug="other")
        self.run_ok(["network", "init", str(other.root)])
        source_before = self.session.network_path.read_bytes()
        payload = self.run_ok(
            [
                "network",
                "fork",
                str(other.root),
                "--from",
                str(self.session.root),
                "--node",
                self.source,
            ]
        )
        self.assertEqual(payload["status"], "committed")
        node = payload["node"]
        self.assertEqual(node["forked_from"]["project_id"], "p-20261130-demo")
        self.assertEqual(node["forked_from"]["node_id"], self.source)
        self.assertEqual(node["forked_from"]["session_id"], "ses-20261130-demo")
        self.assertEqual(node["forked_from"]["network_id"], "net-20261130-demo")
        self.assertEqual(node["label"], "论文 A")
        self.assertEqual(node["created_at"], FIXED_TS)
        # 源网络只读：字节不变、节点不增
        self.assertEqual(self.session.network_path.read_bytes(), source_before)
        source_network = self.read_network(self.session)
        self.assertEqual(len(source_network["nodes"]), 2)
        target_network = self.read_network(other)
        self.assertEqual(len(target_network["nodes"]), 1)

    def test_fork_requires_from_and_node(self):
        _payload, other = self.new_session(title="Other", slug="other")
        self.run_ok(["network", "init", str(other.root)])
        code, _out, err = self.run_cli(["network", "fork", str(other.root), "--node", self.source])
        self.assertEqual(code, 2)
        self.assertIn("--from", err)
        code, _out, err = self.run_cli(
            ["network", "fork", str(other.root), "--from", str(self.session.root)]
        )
        self.assertEqual(code, 2)
        self.assertIn("--node", err)


class MutateCliTests(NetworkCliTest):
    """P6.2a：`sa network add-node/link/retract`（业务写网络的最小 CLI 面）。"""

    def setUp(self) -> None:
        super().setUp()
        self.run_ok(["network", "init", str(self.session.root)])

    def test_add_node_link_retract_roundtrip(self):
        source = self.run_ok(
            ["network", "add-node", str(self.session.root),
             "--type", "source", "--label", "论文 A", "--id", "n-src",
             "--props", '{"part": "survey", "evidence_grade": "E1"}']
        )
        self.assertEqual(source["status"], "committed")
        self.assertEqual(source["node"]["node_id"], "n-src")
        self.assertEqual(source["node"]["props"]["evidence_grade"], "E1")
        self.assertEqual(source["counts"], {"nodes": 1, "edges": 0})

        self.run_ok(
            ["network", "add-node", str(self.session.root),
             "--type", "structured", "--label", "结论 C", "--id", "n-claim"]
        )
        edge = self.run_ok(
            ["network", "link", str(self.session.root),
             "--rel", "basis", "--from-node", "n-claim", "--to-node", "n-src",
             "--note", "结论依据"]
        )
        self.assertEqual(edge["edge"]["rel"], "basis")
        self.assertEqual(edge["edge"]["from"], "n-claim")
        self.assertEqual(edge["counts"], {"nodes": 2, "edges": 1})

        retracted = self.run_ok(
            ["network", "retract", str(self.session.root), "--node", "n-src"]
        )
        self.assertTrue(retracted["node"]["retracted"])
        self.assertEqual(retracted["touching_edges"], [edge["edge"]["edge_id"]])
        # 撤回节点不接受新连边（历史边保留）
        code, out, err = self.run_cli(
            ["network", "link", str(self.session.root),
             "--rel", "contradiction", "--from-node", "n-claim", "--to-node", "n-src"]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("已撤回", err)

    def test_add_node_props_from_file(self):
        props_file = self.session.root / "props.json"
        props_file.write_text('{"part": "conclusions"}', encoding="utf-8")
        payload = self.run_ok(
            ["network", "add-node", str(self.session.root),
             "--type", "gap", "--label", "缺口 G", "--props-file", str(props_file)]
        )
        self.assertEqual(payload["node"]["props"], {"part": "conclusions"})

    def test_add_node_requires_type_label_and_node_id_shape(self):
        code, _, err = self.run_cli(
            ["network", "add-node", str(self.session.root), "--label", "x"]
        )
        self.assertEqual(code, 2)
        self.assertIn("--type", err)
        code, _, err = self.run_cli(
            ["network", "add-node", str(self.session.root), "--type", "source"]
        )
        self.assertEqual(code, 2)
        self.assertIn("--label", err)
        code, _, err = self.run_cli(
            ["network", "add-node", str(self.session.root),
             "--type", "source", "--label", "x", "--id", "src"]
        )
        self.assertEqual(code, 2)
        self.assertIn("节点", err)

    def test_add_node_json_options_are_validated(self):
        code, _, err = self.run_cli(
            ["network", "add-node", str(self.session.root),
             "--type", "source", "--label", "x", "--props", "{not json"]
        )
        self.assertEqual(code, 2)
        self.assertIn("合法 JSON", err)
        code, _, err = self.run_cli(
            ["network", "add-node", str(self.session.root),
             "--type", "source", "--label", "x", "--props", "[1]"]
        )
        self.assertEqual(code, 2)
        self.assertIn("JSON 对象", err)
        props_file = self.session.root / "props.json"
        props_file.write_text("{}", encoding="utf-8")
        code, _, err = self.run_cli(
            ["network", "add-node", str(self.session.root),
             "--type", "source", "--label", "x",
             "--props", "{}", "--props-file", str(props_file)]
        )
        self.assertEqual(code, 2)
        self.assertIn("只能给一个", err)

    def test_link_requires_endpoints(self):
        code, _, err = self.run_cli(
            ["network", "link", str(self.session.root), "--rel", "basis"]
        )
        self.assertEqual(code, 2)
        self.assertIn("--from-node", err)

    def test_retract_unknown_node_exits_two(self):
        code, _, err = self.run_cli(
            ["network", "retract", str(self.session.root), "--node", "n-ghost"]
        )
        self.assertEqual(code, 2)
        self.assertIn("节点不存在", err)


if __name__ == "__main__":
    unittest.main()
