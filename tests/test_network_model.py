"""`arca.network/1` schema 与载入校验测试（P2.3 任务①）。

护栏（逐条对应 01 §2.9.2）：
- 两类节点（基础 source/material/structured + 逻辑 session/dispute/gap）与两类边
  （basis/contradiction）——**多一个都不行**；
- 反向 DAG：basis 子图无环（A→B→C→A 拒）；任何 self-loop 拒；
- contradiction 是对称张力登记，双方互指**不是**环（不能被 DAG 规则误伤）；
- node_id/edge_id 唯一、边端点必须存在、session 节点必须带 session 引用；
- 坏结构结构化拒载（:class:`NetworkValidationError`），不是 traceback。
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime

from network_support import NetworkWorkspaceTest

from study_arca import refs
from study_arca.network import model
from study_arca.network.errors import NetworkMissingError, NetworkValidationError

TS = "2026-11-30T00:00:00+00:00"


def node(node_id: str, node_type: str = "source", **overrides) -> dict:
    payload = {
        "node_id": node_id,
        "type": node_type,
        "label": f"节点 {node_id}",
        "props": {},
        "refs": [],
        "created_at": TS,
    }
    payload.update(overrides)
    return payload


def edge(edge_id: str, src: str, dst: str, rel: str = "basis", **overrides) -> dict:
    payload = {
        "edge_id": edge_id,
        "rel": rel,
        "from": src,
        "to": dst,
        "note": None,
        "created_at": TS,
    }
    payload.update(overrides)
    return payload


def network(nodes=None, edges=None, **overrides) -> dict:
    payload = {
        "schema": model.SCHEMA,
        "network_id": refs.network_id_for_session("ses-20261130-demo"),
        "session_id": "ses-20261130-demo",
        "nodes": [] if nodes is None else nodes,
        "edges": [] if edges is None else edges,
        "created_at": TS,
    }
    payload.update(overrides)
    return payload


def error_codes(data) -> list[str]:
    return [
        issue.code
        for issue in model.collect_issues(data)
        if issue.severity == model.SEVERITY_ERROR
    ]


class NetworkShapeTests(unittest.TestCase):
    def test_schema_constants_fix_two_node_classes_and_two_edges(self):
        self.assertEqual(model.SCHEMA, "arca.network/1")
        self.assertEqual(set(model.BASE_NODE_TYPES), {"source", "material", "structured"})
        self.assertEqual(set(model.LOGIC_NODE_TYPES), {"session", "dispute", "gap"})
        self.assertEqual(set(model.NODE_TYPES), {"source", "material", "structured", "session", "dispute", "gap"})
        self.assertEqual(set(model.EDGE_RELS), {"basis", "contradiction"})

    def test_new_network_top_level_keys_are_exact_whitelist(self):
        data = model.new_network("ses-20261130-demo", created_at=TS)
        self.assertEqual(set(data), set(model.NETWORK_KEYS))
        self.assertEqual(data["network_id"], "net-20261130-demo")
        self.assertEqual(data["session_id"], "ses-20261130-demo")
        self.assertEqual(data["nodes"], [])
        self.assertEqual(data["edges"], [])

    def test_network_id_is_derived_from_session_id(self):
        self.assertEqual(refs.network_id_for_session("ses-20261130-demo"), "net-20261130-demo")
        with self.assertRaises(refs.RefError):
            refs.network_id_for_session("demo")

    def test_network_bytes_roundtrip_is_pretty_json(self):
        data = model.new_network("ses-20261130-demo", created_at=TS)
        payload = model.network_bytes(data)
        self.assertTrue(payload.endswith(b"\n"))
        self.assertEqual(json.loads(payload.decode("utf-8")), data)
        self.assertIn(b"\n  ", payload)  # 缩进 2

    def test_unknown_top_level_key_is_rejected(self):
        data = network()
        data["kind"] = "x"
        self.assertIn("network_unknown_field", error_codes(data))
        missing = network()
        del missing["edges"]
        self.assertIn("network_missing_field", error_codes(missing))
        with self.assertRaises(NetworkValidationError):
            model.validate_network(data)

    def test_schema_and_timestamps_are_checked(self):
        self.assertIn("network_schema_invalid", error_codes(network(schema="arca.network/2")))
        self.assertIn("network_created_at_invalid", error_codes(network(created_at="not-a-time")))
        self.assertIn("nodes_not_list", error_codes(network(nodes={})))
        self.assertIn("edges_not_list", error_codes(network(edges={})))

    def test_network_id_and_session_id_must_agree(self):
        self.assertIn(
            "network_id_mismatch",
            error_codes(network(network_id="net-20261130-other")),
        )
        with self.assertRaises(NetworkValidationError):
            model.validate_network(
                network(), expected_session_id="ses-20261130-other"
            )
        # 显式给期望 session 时，session_id 不符也要报（load_network 走的就是这条）
        codes = [
            issue.code
            for issue in model.collect_issues(
                network(session_id="ses-20261130-other"),
                expected_session_id="ses-20261130-demo",
            )
        ]
        self.assertIn("network_session_mismatch", codes)
        self.assertIn("network_id_mismatch", codes)


class NodeValidationTests(unittest.TestCase):
    def test_node_types_are_closed_set(self):
        for bad in ("claim", "fact", "input", ""):
            with self.subTest(bad=bad):
                codes = error_codes(network(nodes=[node("n-a", bad)]))
                self.assertIn("node_type_invalid", codes)

    def test_node_required_fields_and_label(self):
        codes = error_codes(network(nodes=[{"node_id": "n-a", "type": "source"}]))
        self.assertIn("node_missing_field", codes)
        self.assertIn("node_label_empty", error_codes(network(nodes=[node("n-a", label="")])))
        self.assertIn("node_props_invalid", error_codes(network(nodes=[node("n-a", props=[])])))
        self.assertIn(
            "node_created_at_invalid", error_codes(network(nodes=[node("n-a", created_at="x")]))
        )

    def test_node_id_shape_is_n_slug(self):
        for bad in ("a", "node-1", "N-1", "n-" + "x" * 100):
            with self.subTest(bad=bad):
                self.assertIn("node_id_invalid", error_codes(network(nodes=[node(bad)])))

    def test_node_unknown_field_is_rejected(self):
        self.assertIn("node_unknown_field", error_codes(network(nodes=[node("n-a", kind="x")])))

    def test_node_id_duplicates_are_rejected(self):
        self.assertIn(
            "node_id_duplicate", error_codes(network(nodes=[node("n-a"), node("n-a")]))
        )

    def test_session_node_must_carry_session_ref(self):
        self.assertIn(
            "session_node_without_ref", error_codes(network(nodes=[node("n-s", "session")]))
        )
        ok = node(
            "n-s",
            "session",
            refs=[{"kind": "session", "value": "ses-20261130-other"}],
        )
        self.assertEqual(error_codes(network(nodes=[ok])), [])

    def test_refs_kind_and_value_shapes(self):
        cases = [
            ({"kind": "bogus", "value": "x"}, "ref_kind_invalid"),
            ({"kind": "page", "value": "not-a-page"}, "ref_page_invalid"),
            ({"kind": "session", "value": "demo"}, "ref_session_invalid"),
            ({"kind": "file", "value": "abc"}, "ref_file_invalid"),
            ({"kind": "url", "value": "ftp://x"}, "ref_url_invalid"),
            ({"kind": "url", "value": "https://example.com/a"}, None),
            ({"kind": "page", "value": "page_root"}, None),
        ]
        for ref, expected in cases:
            with self.subTest(ref=ref):
                codes = error_codes(network(nodes=[node("n-a", refs=[ref])]))
                if expected is None:
                    self.assertEqual(codes, [])
                else:
                    self.assertIn(expected, codes)
        self.assertIn(
            "refs_not_list", error_codes(network(nodes=[node("n-a", refs={})]))
        )
        self.assertIn(
            "ref_unknown_field",
            error_codes(network(nodes=[node("n-a", refs=[{"kind": "url", "value": "https://x", "x": 1}])])),
        )

    def test_retracted_pair_must_stay_consistent(self):
        self.assertIn(
            "retracted_at_without_flag",
            error_codes(network(nodes=[node("n-a", retracted_at=TS)])),
        )
        self.assertIn(
            "retracted_invalid", error_codes(network(nodes=[node("n-a", retracted="yes")]))
        )
        ok = node("n-a", retracted=True, retracted_at=TS)
        self.assertEqual(error_codes(network(nodes=[ok])), [])

    def test_fork_provenance_pair_is_required_and_typed(self):
        self.assertIn(
            "forked_pair_incomplete",
            error_codes(
                network(
                    nodes=[
                        node(
                            "n-a",
                            forked_from={
                                "project_id": "p-20261130-other",
                                "network_id": "net-20261130-x",
                                "session_id": "ses-20261130-x",
                                "node_id": "n-x",
                            },
                        )
                    ]
                )
            ),
        )
        forked = node(
            "n-a",
            forked_from={
                "project_id": "p-20261130-other",
                "network_id": "net-20261130-other",
                "session_id": "ses-20261130-other",
                "node_id": "n-src",
            },
            forked_at=TS,
        )
        self.assertEqual(error_codes(network(nodes=[forked])), [])
        self.assertIn(
            "forked_from_network_invalid",
            error_codes(
                network(
                    nodes=[
                        node(
                            "n-a",
                            forked_from={
                                "project_id": "p-20261130-other",
                                "network_id": "bad",
                                "session_id": "ses-20261130-other",
                                "node_id": "n-src",
                            },
                            forked_at=TS,
                        )
                    ]
                )
            ),
        )
        self.assertIn(
            "forked_from_project_invalid",
            error_codes(
                network(
                    nodes=[
                        node(
                            "n-a",
                            forked_from={
                                "project_id": "not-a-project",
                                "network_id": "net-20261130-other",
                                "session_id": "ses-20261130-other",
                                "node_id": "n-src",
                            },
                            forked_at=TS,
                        )
                    ]
                )
            ),
        )
        self.assertIn(
            "forked_from_missing_field",
            error_codes(
                network(
                    nodes=[
                        node(
                            "n-a",
                            forked_from={
                                "network_id": "net-20261130-other",
                                "session_id": "ses-20261130-other",
                                "node_id": "n-src",
                            },
                            forked_at=TS,
                        )
                    ]
                )
            ),
        )

    def test_forked_from_requires_project_id(self):
        # P2-1 护栏：三字段（无 project_id）的旧形状必须拒载
        data = network(
            nodes=[
                node(
                    "n-a",
                    forked_from={
                        "network_id": "net-20261130-other",
                        "session_id": "ses-20261130-other",
                        "node_id": "n-src",
                    },
                    forked_at=TS,
                )
            ]
        )
        codes = error_codes(data)
        self.assertIn("forked_from_missing_field", codes)
        with self.assertRaises(NetworkValidationError):
            model.validate_network(data)

    def test_forked_from_unknown_field_is_rejected(self):
        data = network(
            nodes=[
                node(
                    "n-a",
                    forked_from={
                        "project_id": "p-20261130-other",
                        "network_id": "net-20261130-other",
                        "session_id": "ses-20261130-other",
                        "node_id": "n-src",
                        "bogus": "x",
                    },
                    forked_at=TS,
                )
            ]
        )
        self.assertIn("forked_from_unknown_field", error_codes(data))

    def test_forked_from_legacy_archive_keys_are_tolerated(self):
        base = {
            "project_id": "p-20261130-other",
            "network_id": "net-20261130-other",
            "session_id": "ses-20261130-other",
            "node_id": "n-src",
        }
        for legacy in (
            {"archive_version": "v1"},
            {"archive_snapshot": "snap-0001"},
            {"archive_version": "v1", "archive_snapshot": "snap-0001"},
        ):
            with self.subTest(legacy=legacy):
                data = network(
                    nodes=[
                        node(
                            "n-a",
                            forked_from={**base, **legacy},
                            forked_at=TS,
                        )
                    ]
                )
                self.assertEqual(error_codes(data), [])


class EdgeAndDagTests(unittest.TestCase):
    def test_edge_fields_rel_and_endpoints(self):
        self.assertIn(
            "edge_rel_invalid",
            error_codes(network(nodes=[node("n-a"), node("n-b")], edges=[edge("e-1", "n-a", "n-b", "supports")])),
        )
        self.assertIn(
            "edge_endpoint_missing",
            error_codes(network(nodes=[node("n-a")], edges=[edge("e-1", "n-a", "n-b")])),
        )
        self.assertIn(
            "edge_endpoint_missing",
            error_codes(network(nodes=[node("n-a")], edges=[edge("e-1", "n-z", "n-a")])),
        )
        self.assertIn(
            "edge_id_invalid",
            error_codes(network(nodes=[node("n-a"), node("n-b")], edges=[edge("x-1", "n-a", "n-b")])),
        )
        self.assertIn(
            "edge_unknown_field",
            error_codes(network(nodes=[node("n-a"), node("n-b")], edges=[edge("e-1", "n-a", "n-b", weight=1)])),
        )
        self.assertIn(
            "edge_note_invalid",
            error_codes(network(nodes=[node("n-a"), node("n-b")], edges=[edge("e-1", "n-a", "n-b", note=3)])),
        )

    def test_duplicate_edge_ids_are_rejected(self):
        data = network(
            nodes=[node("n-a"), node("n-b")],
            edges=[edge("e-1", "n-a", "n-b"), edge("e-1", "n-b", "n-a")],
        )
        self.assertIn("edge_id_duplicate", error_codes(data))

    def test_self_loop_rejected_for_both_rels(self):
        for rel in model.EDGE_RELS:
            with self.subTest(rel=rel):
                codes = error_codes(network(nodes=[node("n-a")], edges=[edge("e-1", "n-a", "n-a", rel)]))
                self.assertIn("edge_self_loop", codes)

    def test_basis_cycle_is_rejected(self):
        data = network(
            nodes=[node("n-a"), node("n-b"), node("n-c")],
            edges=[
                edge("e-1", "n-a", "n-b"),
                edge("e-2", "n-b", "n-c"),
                edge("e-3", "n-c", "n-a"),
            ],
        )
        codes = error_codes(data)
        self.assertIn("basis_cycle", codes)
        self.assertIn("n-a", "; ".join(
            issue.message for issue in model.collect_issues(data) if issue.code == "basis_cycle"
        ))
        with self.assertRaises(NetworkValidationError) as ctx:
            model.validate_network(data)
        self.assertIn("basis", str(ctx.exception))

    def test_diamond_is_not_a_cycle(self):
        data = network(
            nodes=[node("n-a"), node("n-b"), node("n-c"), node("n-d")],
            edges=[
                edge("e-1", "n-a", "n-b"),
                edge("e-2", "n-a", "n-c"),
                edge("e-3", "n-b", "n-d"),
                edge("e-4", "n-c", "n-d"),
            ],
        )
        self.assertEqual(error_codes(data), [])
        self.assertIsNone(model.basis_cycle(data["edges"]))

    def test_contradiction_both_ways_is_not_a_cycle(self):
        data = network(
            nodes=[node("n-a", "dispute"), node("n-c")],
            edges=[
                edge("e-1", "n-a", "n-c", "contradiction"),
                edge("e-2", "n-c", "n-a", "contradiction"),
            ],
        )
        self.assertEqual(error_codes(data), [])

    def test_basis_path_reports_reachability(self):
        edges = [edge("e-1", "n-a", "n-b"), edge("e-2", "n-b", "n-c")]
        self.assertEqual(model.basis_path(edges, "n-b", "n-a"), None)
        self.assertEqual(model.basis_path(edges, "n-b", "n-c"), ["n-b", "n-c"])
        self.assertIsNone(model.basis_cycle(edges))


class SerializationGuardTests(unittest.TestCase):
    """P3-1：序列化护栏（不可序列化对象 / NaN 都是结构化错误，不是裸 TypeError）。"""

    def test_unserializable_props_is_structured_error(self):
        data = network(nodes=[node("n-a", props={"when": datetime(2026, 11, 30, 1, 2, 3)})])
        with self.assertRaises(NetworkValidationError) as ctx:
            model.network_bytes(data)
        self.assertIn("JSON", str(ctx.exception))
        self.assertNotIsInstance(ctx.exception, TypeError)

    def test_nan_and_infinity_are_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad):
                data = network(nodes=[node("n-a", props={"score": bad})])
                with self.assertRaises(NetworkValidationError):
                    model.network_bytes(data)

    def test_json_native_props_serialize(self):
        data = network(
            nodes=[node("n-a", props={"score": 0.5, "tags": ["x"], "nested": {"k": None}})]
        )
        payload = model.network_bytes(data)
        self.assertIn(b"score", payload)
        self.assertEqual(json.loads(payload.decode("utf-8"))["nodes"][0]["props"]["score"], 0.5)

    def test_new_node_deep_copies_props_and_refs(self):
        # P3-3：与 fork 对齐，调用方后续改原对象不污染已构造节点
        props = {"nested": {"k": ["v"]}}
        refs = [{"kind": "url", "value": "https://example.com"}]
        built = model.new_node(
            type="source",
            label="深拷贝",
            props=props,
            refs=refs,
            node_id="n-a",
            created_at=TS,
        )
        props["nested"]["k"].append("mutated")
        refs[0]["value"] = "https://changed"
        self.assertEqual(built["props"], {"nested": {"k": ["v"]}})
        self.assertEqual(built["refs"], [{"kind": "url", "value": "https://example.com"}])


class LoadNetworkTests(NetworkWorkspaceTest):
    """读文件层面的拒载：缺文件 / 坏 JSON / 与所在 session 不符。"""

    def test_missing_network_raises_missing_error(self):
        with self.assertRaises(NetworkMissingError):
            model.load_network(self.session)

    def test_bad_json_is_structured_error(self):
        path = self.session.network_path
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(NetworkValidationError) as ctx:
            model.load_network(self.session)
        self.assertIn("JSON", str(ctx.exception))

    def test_network_pointing_at_another_session_is_rejected(self):
        data = network(session_id="ses-20261130-other", network_id="net-20261130-other")
        self.write_network(data)
        with self.assertRaises(NetworkValidationError):
            model.load_network(self.session)

    def test_load_returns_isolated_dict(self):
        self.init_network()
        loaded = model.load_network(self.session)
        loaded["nodes"].append(node("n-z"))
        self.assertEqual(model.load_network(self.session)["nodes"], [])

    def test_loaded_three_field_forked_from_is_rejected(self):
        # P2-1 护栏：旧形状（无 project_id）落盘后载入必须拒
        self.init_network()
        network = self.read_network()
        network["nodes"].append(
            node(
                "n-a",
                forked_from={
                    "network_id": "net-20261130-other",
                    "session_id": "ses-20261130-other",
                    "node_id": "n-src",
                },
                forked_at=TS,
            )
        )
        self.write_network(network)
        with self.assertRaises(NetworkValidationError) as ctx:
            model.load_network(self.session)
        self.assertIn("project_id", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
