"""network lint 测试（P2.3 任务③）。

分级口径（见 `network/lint.py` 模块 docstring）：
- error：结构不成立（环 / self-loop / 悬空端点 / 非法 type/rel / 重复 id / session 节点无引用）；
- warning：结构成立但需人看一眼（悬空 refs / 已撤回节点仍挂边）；
- info：正常状态显式登记（开放矛盾清单 / 撤回清单 / 空网络）——**不判失败**。
"""

from __future__ import annotations

import unittest

from network_support import FIXED_TS, NetworkWorkspaceTest

from study_arca import refs
from study_arca.network import lint


class LintBasicsTests(NetworkWorkspaceTest):
    def test_clean_network_is_ok(self):
        self.init_network()
        a = self.add("source", "A")
        b = self.add("material", "B")
        self.link("basis", b, a)
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["counts"]["nodes"], 2)
        self.assertEqual(report["counts"]["edges"], 1)

    def test_empty_network_reports_info(self):
        self.init_network()
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "ok")
        self.assertTrue(any("empty_network" in item for item in report["infos"]))

    def test_source_internal_coord_is_info_only(self):
        """P4.5 D（W6）：source 节点用 v0 记录坐标时给 info 提示，不告警/不阻断。"""

        self.init_network()
        self.add(
            "source",
            "A",
            props={"v0_source_id": "s-0001", "v0_path": "search/s-0001"},
        )
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["warnings"], [])
        self.assertTrue(
            any("source_internal_coord" in item for item in report["infos"]),
            report["infos"],
        )

    def test_missing_network_is_error_not_crash(self):
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(report["errors"])
        self.assertIn("network_missing", report["errors"][0])

    def test_bad_json_is_error_not_crash(self):
        self.session.network_path.parent.mkdir(parents=True, exist_ok=True)
        self.session.network_path.write_text("{oops", encoding="utf-8")
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("network_bad_json", report["errors"][0])


class LintStructureTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.a = self.add("source", "A")
        self.b = self.add("material", "B")

    def _break(self, mutate) -> dict:
        network = self.read_network()
        mutate(network)
        self.write_network(network)
        return lint.lint_network(self.session)

    def test_cycle_is_error(self):
        self.link("basis", self.b, self.a)
        report = self._break(
            lambda network: network["edges"].append(
                {
                    "edge_id": "e-x",
                    "rel": "basis",
                    "from": self.a,
                    "to": self.b,
                    "note": None,
                    "created_at": FIXED_TS,
                }
            )
        )
        self.assertEqual(report["status"], "invalid")
        joined = "\n".join(report["errors"])
        self.assertIn("basis_cycle", joined)

    def test_self_loop_is_error(self):
        report = self._break(
            lambda network: network["edges"].append(
                {
                    "edge_id": "e-x",
                    "rel": "basis",
                    "from": self.a,
                    "to": self.a,
                    "note": None,
                    "created_at": FIXED_TS,
                }
            )
        )
        self.assertIn("edge_self_loop", "\n".join(report["errors"]))

    def test_dangling_endpoint_is_error(self):
        report = self._break(
            lambda network: network["edges"].append(
                {
                    "edge_id": "e-x",
                    "rel": "basis",
                    "from": self.a,
                    "to": "n-missing",
                    "note": None,
                    "created_at": FIXED_TS,
                }
            )
        )
        self.assertIn("edge_endpoint_missing", "\n".join(report["errors"]))

    def test_illegal_type_and_rel_are_errors(self):
        def mutate(network):
            network["nodes"][0]["type"] = "claim"
            network["edges"].append(
                {
                    "edge_id": "e-x",
                    "rel": "supports",
                    "from": self.a,
                    "to": self.b,
                    "note": None,
                    "created_at": FIXED_TS,
                }
            )

        report = self._break(mutate)
        joined = "\n".join(report["errors"])
        self.assertIn("node_type_invalid", joined)
        self.assertIn("edge_rel_invalid", joined)

    def test_duplicate_ids_are_errors(self):
        def mutate(network):
            network["nodes"].append(dict(network["nodes"][0]))
            network["edges"].append(
                {
                    "edge_id": "e-x",
                    "rel": "basis",
                    "from": self.a,
                    "to": self.b,
                    "note": None,
                    "created_at": FIXED_TS,
                }
            )
            network["edges"].append(dict(network["edges"][0]))

        report = self._break(mutate)
        joined = "\n".join(report["errors"])
        self.assertIn("node_id_duplicate", joined)
        self.assertIn("edge_id_duplicate", joined)

    def test_session_node_without_refs_is_error(self):
        def mutate(network):
            network["nodes"].append(
                {
                    "node_id": "n-s",
                    "type": "session",
                    "label": "引用的 session",
                    "props": {},
                    "refs": [{"kind": "url", "value": "https://example.com"}],
                    "created_at": FIXED_TS,
                }
            )

        report = self._break(mutate)
        self.assertIn("session_node_without_ref", "\n".join(report["errors"]))


class LintRefTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()

    def _node_with_ref(self, ref) -> str:
        return self.add("source", "带引用", refs=[ref])

    def test_valid_refs_do_not_warn(self):
        self._node_with_ref({"kind": "page", "value": self.session_root_page_id()})
        self._node_with_ref({"kind": "session", "value": self.session.session_id})
        self._node_with_ref({"kind": "file", "value": self.file_sha("session.json")})
        self._node_with_ref({"kind": "url", "value": "https://example.com/x"})
        report = lint.lint_network(self.session)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])

    def test_dangling_page_ref_is_warning(self):
        self._node_with_ref({"kind": "page", "value": "page_does_not_exist"})
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "ok")
        self.assertTrue(any("ref_dangling" in item and "page_" in item for item in report["warnings"]))

    def test_dangling_session_ref_is_warning(self):
        self._node_with_ref({"kind": "session", "value": "ses-20260101-ghost"})
        report = lint.lint_network(self.session)
        self.assertTrue(any("ref_dangling" in item for item in report["warnings"]))

    def test_dangling_file_ref_is_warning(self):
        self._node_with_ref({"kind": "file", "value": "0" * 64})
        report = lint.lint_network(self.session)
        self.assertTrue(any("ref_dangling" in item for item in report["warnings"]))

    def test_refs_unchecked_when_session_has_no_project(self):
        standalone = refs.SessionRef(self.session.session_id, root_dir=self.session.root)
        self.assertIsNone(standalone.project_ref)
        report = lint.lint_network(standalone)
        # P3-2：引用解析被跳过 → degraded（不是 ok，也不是 invalid）
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["errors"], [])
        self.assertTrue(any("refs_unchecked" in item for item in report["warnings"]))


class LintRetractAndContradictionTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.a = self.add("source", "A")
        self.b = self.add("material", "B")
        self.dispute = self.add("dispute", "争议")

    def test_open_contradiction_is_reported_not_failed(self):
        self.link("contradiction", self.dispute, self.b, note="口径冲突")
        report = lint.lint_network(self.session)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["open_contradiction_count"], 1)
        self.assertEqual(report["contradictions"][0]["note"], "口径冲突")
        self.assertTrue(any("contradictions" in item for item in report["infos"]))

    def test_retracted_endpoint_downgrades_edge_to_warning(self):
        self.link("basis", self.b, self.a)
        from study_arca.network import ops

        ops.retract(self.session, self.a, retracted_at=FIXED_TS)
        report = lint.lint_network(self.session)
        self.assertEqual(report["errors"], [])
        self.assertTrue(any("edge_touches_retracted" in item for item in report["warnings"]))
        self.assertEqual(
            [node["node_id"] for node in report["retracted_nodes"]], [self.a]
        )

    def test_contradiction_with_retracted_end_is_not_open(self):
        from study_arca.network import ops

        self.link("contradiction", self.dispute, self.b)
        ops.retract(self.session, self.b)
        report = lint.lint_network(self.session)
        self.assertEqual(report["open_contradiction_count"], 0)
        self.assertEqual(len(report["contradictions"]), 1)
        self.assertFalse(report["contradictions"][0]["open"])


if __name__ == "__main__":
    unittest.main()
