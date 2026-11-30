"""network 只读视图测试（P2.3 任务④）。

护栏：
- 依据链回溯沿 **basis** 反向走到底（多路汇流 = 多条路径）；无视 contradiction 边；
- 矛盾清单带两端摘要与 open 标记；缺口清单带方向；节点覆盖按 type 分组；
- 视图**不写盘**（前后 network.json 字节一致）。
"""

from __future__ import annotations

import unittest

from network_support import FIXED_TS, NetworkWorkspaceTest

from study_arca.network import ops, view
from study_arca.network.errors import NetworkOpError


class ViewFixture(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.source = self.add("source", "论文 A")
        self.material = self.add("material", "访谈稿 B")
        self.dispute = self.add("dispute", "结论冲突")
        self.gap = self.add("gap", "缺第三方样本")
        self.session_node = self.add(
            "session",
            "引用子 session",
            refs=[{"kind": "session", "value": "ses-20261130-demo"}],
        )
        self.conclusion = self.add("structured", "结论 C")
        # C 依赖 B，B 依赖 A；C 还依赖 gap（缺口）
        self.link("basis", self.conclusion, self.material)
        self.link("basis", self.material, self.source)
        self.link("basis", self.conclusion, self.gap)
        self.link("contradiction", self.dispute, self.conclusion, note="数据口径冲突")


class ShowTests(ViewFixture):
    def test_show_counts_and_grouping(self):
        payload = view.show_network(self.session)
        self.assertEqual(payload["node_count"], 6)
        self.assertEqual(payload["edge_count"], 4)
        self.assertEqual(payload["nodes_by_type"]["source"], 1)
        self.assertEqual(payload["nodes_by_type"]["session"], 1)
        self.assertEqual(payload["nodes_by_type"]["gap"], 1)
        self.assertEqual(payload["edges_by_rel"], {"basis": 3, "contradiction": 1})
        self.assertEqual(payload["gaps"], 1)
        self.assertEqual(payload["retracted"], 0)
        self.assertEqual(payload["open_contradictions"], 1)
        self.assertEqual(payload["network_id"], "net-20261130-demo")

    def test_show_is_read_only(self):
        before = self.session.network_path.read_bytes()
        view.show_network(self.session)
        view.coverage_network(self.session)
        view.gaps_network(self.session)
        view.contradictions_network(self.session)
        view.trace_network(self.session, self.conclusion)
        self.assertEqual(self.session.network_path.read_bytes(), before)


class TraceTests(ViewFixture):
    def test_trace_walks_basis_chain_to_the_bottom(self):
        payload = view.trace_network(self.session, self.conclusion)
        self.assertEqual(payload["chain_count"], 2)
        self.assertFalse(payload["truncated"])
        chains = payload["chains"]
        by_length = {
            len(chain): [node["node_id"] for node in chain] for chain in chains
        }
        self.assertEqual(by_length[3], [self.conclusion, self.material, self.source])
        self.assertEqual(by_length[2], [self.conclusion, self.gap])
        self.assertEqual(payload["node"]["node_id"], self.conclusion)

    def test_trace_leaf_is_single_node_chain(self):
        payload = view.trace_network(self.session, self.source)
        self.assertEqual(payload["chain_count"], 1)
        self.assertEqual([node["node_id"] for node in payload["chains"][0]], [self.source])

    def test_trace_ignores_contradiction_edges(self):
        payload = view.trace_network(self.session, self.dispute)
        self.assertEqual(payload["chain_count"], 1)
        self.assertEqual([node["node_id"] for node in payload["chains"][0]], [self.dispute])

    def test_trace_unknown_node_is_rejected(self):
        with self.assertRaises(NetworkOpError):
            view.trace_network(self.session, "n-missing")

    def test_trace_respects_path_limit(self):
        a = self.add("source", "L1")
        b = self.add("source", "L2")
        c = self.add("structured", "L3")
        self.link("basis", c, a)
        self.link("basis", c, b)
        payload = view.trace_network(self.session, c, max_paths=1)
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["chain_count"], 1)


class ContradictionsGapsTests(ViewFixture):
    def test_contradiction_list_has_both_ends(self):
        payload = view.contradictions_network(self.session)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["open_count"], 1)
        item = payload["items"][0]
        self.assertEqual(item["from"]["node_id"], self.dispute)
        self.assertEqual(item["to"]["node_id"], self.conclusion)
        self.assertEqual(item["note"], "数据口径冲突")
        self.assertTrue(item["open"])

    def test_retracted_end_not_open(self):
        ops.retract(self.session, self.conclusion, retracted_at=FIXED_TS)
        payload = view.contradictions_network(self.session)
        self.assertEqual(payload["open_count"], 0)
        self.assertFalse(payload["items"][0]["open"])

    def test_gap_list_has_direction(self):
        payload = view.gaps_network(self.session)
        self.assertEqual(payload["count"], 1)
        item = payload["items"][0]
        self.assertEqual(item["node"]["node_id"], self.gap)
        self.assertEqual(len(item["edges"]), 1)
        edge = item["edges"][0]
        self.assertEqual(edge["direction"], "to-gap")
        self.assertEqual(edge["other"]["node_id"], self.conclusion)

    def test_coverage_groups_all_six_types(self):
        payload = view.coverage_network(self.session)
        self.assertEqual(payload["node_count"], 6)
        self.assertEqual(
            set(payload["counts"]),
            {"source", "material", "structured", "session", "dispute", "gap"},
        )
        self.assertEqual(payload["counts"]["gap"], 1)
        self.assertEqual(payload["by_type"]["gap"][0]["node_id"], self.gap)


if __name__ == "__main__":
    unittest.main()
