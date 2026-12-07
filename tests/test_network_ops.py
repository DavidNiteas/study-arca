"""网络操作原语测试（P2.3 任务②）：init / add_node / link / retract / fork。

护栏：
- **显式创建**：`session new` 不建网络；未初始化时原语以结构化错误拒绝；
- **受管写**：`__files__/network.json` 是受管 File（manifest 记 sha256），手改会被抓；
- **反向 DAG**：成环 / self-loop 在 link 层就拒（不是等到 lint）；
- **撤回不删除**：retracted 标记 + 历史边保留，撤回节点不再接受新连边；
- **fork 可追溯**：复制内容 + props + refs，保留原 created_at，强制写 forked_from/forked_at，
  且**只读源网络**（源文件字节不变）。
"""

from __future__ import annotations

import hashlib
import unittest

from network_support import FIXED_TS, NetworkWorkspaceTest

from study_arca.network import model, ops
from study_arca.network.errors import (
    NetworkMissingError,
    NetworkOpError,
    NetworkValidationError,
)

URL_REF = {"kind": "url", "value": "https://example.com/paper", "note": "外部来源"}


class InitTests(NetworkWorkspaceTest):
    def test_session_new_does_not_auto_create_network(self):
        self.assertFalse(self.session.network_path.exists())

    def test_init_creates_managed_single_file(self):
        payload = self.init_network()
        self.assertTrue(self.session.network_path.is_file())
        self.assertEqual(payload["network_id"], "net-20261130-demo")
        self.assertEqual(payload["counts"], {"nodes": 0, "edges": 0})

    def test_init_writes_manifest_record_with_matching_sha256(self):
        self.init_network()
        record = self.network_file_record()
        payload = self.session.network_path.read_bytes()
        self.assertEqual(record.filename, "network.json")
        self.assertEqual(record.size, len(payload))
        self.assertEqual(record.sha256, hashlib.sha256(payload).hexdigest())

    def test_init_twice_is_rejected(self):
        self.init_network()
        with self.assertRaises(NetworkOpError):
            self.init_network()

    def test_init_requires_session_ref(self):
        with self.assertRaises(NetworkOpError):
            ops.init_network(str(self.session.root))


class MissingNetworkTests(NetworkWorkspaceTest):
    def test_ops_require_explicit_init(self):
        _other_payload, other = self.new_session(title="Other", slug="other")
        for call in (
            lambda: ops.add_node(self.session, type="source", label="A"),
            lambda: ops.link(self.session, rel="basis", from_node="n-a", to_node="n-b"),
            lambda: ops.retract(self.session, "n-a"),
            lambda: ops.fork(other, self.session, "n-a"),
        ):
            with self.subTest(call=call):
                with self.assertRaises(NetworkMissingError):
                    call()


class AddNodeTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()

    def test_add_node_defaults_and_id_shape(self):
        payload = ops.add_node(self.session, type="source", label="论文 A", created_at=FIXED_TS)
        node = payload["node"]
        self.assertRegex(node["node_id"], r"^n-[0-9a-f]{16}$")
        self.assertEqual(node["props"], {})
        self.assertEqual(node["refs"], [])
        self.assertEqual(node["created_at"], FIXED_TS)
        self.assertEqual(payload["counts"], {"nodes": 1, "edges": 0})

    def test_add_node_carries_props_and_refs_flexibly(self):
        payload = ops.add_node(
            self.session,
            type="material",
            label="访谈稿",
            props={"speaker": "首席研究员", "round": 3, "tags": ["口述", "原字节"]},
            refs=[URL_REF],
            created_at=FIXED_TS,
        )
        node = payload["node"]
        self.assertEqual(node["props"]["round"], 3)
        self.assertEqual(node["refs"], [URL_REF])
        self.assertEqual(self.read_network()["nodes"], [node])

    def test_explicit_node_id_and_duplicate_rejection(self):
        self.add("source", "A", node_id="n-a")
        with self.assertRaises(NetworkOpError):
            self.add("source", "B", node_id="n-a")

    def test_invalid_type_is_rejected(self):
        with self.assertRaises(NetworkValidationError):
            self.add("claim", "不是合法节点类型")

    def test_session_node_requires_session_ref(self):
        with self.assertRaises(NetworkValidationError):
            self.add("session", "引用的 session")
        node_id = self.add(
            "session",
            "引用的 session",
            refs=[{"kind": "session", "value": "ses-20261130-demo"}],
        )
        self.assertTrue(node_id.startswith("n-"))

    def test_non_json_props_are_rejected_without_write(self):
        # P3-1：datetime 等不可序列化对象 → 结构化错误，且不落半截文件
        from datetime import datetime

        before = self.session.network_path.read_bytes()
        with self.assertRaises(NetworkValidationError) as ctx:
            self.add("source", "坏 props", props={"when": datetime(2026, 11, 30, 1, 2, 3)})
        self.assertIn("JSON", str(ctx.exception))
        self.assertEqual(self.session.network_path.read_bytes(), before)

    def test_nan_props_are_rejected(self):
        before = self.session.network_path.read_bytes()
        with self.assertRaises(NetworkValidationError):
            self.add("source", "NaN", props={"score": float("nan")})
        self.assertEqual(self.session.network_path.read_bytes(), before)


class LinkTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.a = self.add("source", "A")
        self.b = self.add("material", "B")
        self.c = self.add("structured", "C")

    def test_link_basis_from_conclusion_to_basis(self):
        payload = ops.link(
            self.session, rel="basis", from_node=self.b, to_node=self.a, created_at=FIXED_TS
        )
        edge = payload["edge"]
        self.assertEqual((edge["rel"], edge["from"], edge["to"]), ("basis", self.b, self.a))
        self.assertEqual(edge["note"], None)
        self.assertEqual(payload["counts"], {"nodes": 3, "edges": 1})

    def test_link_contradiction(self):
        d = self.add("dispute", "争议点")
        edge_id = self.link("contradiction", d, self.a, note="样本量互相矛盾")
        edge = next(item for item in self.read_network()["edges"] if item["edge_id"] == edge_id)
        self.assertEqual(edge["note"], "样本量互相矛盾")

    def test_missing_endpoint_is_rejected(self):
        with self.assertRaises(NetworkOpError):
            self.link("basis", self.a, "n-missing")

    def test_self_loop_is_rejected(self):
        with self.assertRaises(NetworkOpError):
            self.link("basis", self.a, self.a)
        with self.assertRaises(NetworkOpError):
            self.link("contradiction", self.a, self.a)

    def test_basis_cycle_is_rejected(self):
        self.link("basis", self.a, self.b)
        self.link("basis", self.b, self.c)
        with self.assertRaises(NetworkOpError) as ctx:
            self.link("basis", self.c, self.a)
        self.assertIn("成环", str(ctx.exception))
        self.assertEqual(len(self.read_network()["edges"]), 2)

    def test_duplicate_edge_is_rejected(self):
        self.link("basis", self.a, self.b)
        with self.assertRaises(NetworkOpError):
            self.link("basis", self.a, self.b)

    def test_invalid_rel_is_rejected(self):
        with self.assertRaises(NetworkOpError):
            self.link("supports", self.a, self.b)

    def test_retracted_endpoint_rejects_new_edges(self):
        ops.retract(self.session, self.a, retracted_at=FIXED_TS)
        with self.assertRaises(NetworkOpError):
            self.link("basis", self.b, self.a)


class RetractTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.a = self.add("source", "A")
        self.b = self.add("material", "B")
        self.link("basis", self.b, self.a)

    def test_retract_marks_node_but_keeps_it_and_edges(self):
        payload = ops.retract(self.session, self.a, retracted_at=FIXED_TS)
        self.assertTrue(payload["node"]["retracted"])
        self.assertEqual(payload["node"]["retracted_at"], FIXED_TS)
        self.assertEqual(payload["touching_edges"], [self.read_network()["edges"][0]["edge_id"]])
        network = self.read_network()
        self.assertEqual(len(network["nodes"]), 2)  # 不物理删除
        self.assertEqual(len(network["edges"]), 1)  # 历史边保留

    def test_retract_twice_and_unknown_node(self):
        ops.retract(self.session, self.a)
        with self.assertRaises(NetworkOpError):
            ops.retract(self.session, self.a)
        with self.assertRaises(NetworkOpError):
            ops.retract(self.session, "n-missing")


class ForkTests(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.source_node = self.add(
            "source",
            "共享论文",
            node_id="n-src",
            props={"doi": "10.1/x", "tags": ["prior"]},
            refs=[URL_REF],
        )
        _payload, self.target = self.new_session(title="Second", slug="second")
        self.init_network(self.target)

    def test_fork_copies_node_and_records_provenance(self):
        payload = ops.fork(self.target, self.session, self.source_node, forked_at=FIXED_TS)
        node = payload["node"]
        self.assertNotEqual(node["node_id"], self.source_node)  # 目标网络本地命名空间
        self.assertEqual(node["type"], "source")
        self.assertEqual(node["label"], "共享论文")
        self.assertEqual(node["props"], {"doi": "10.1/x", "tags": ["prior"]})
        self.assertEqual(node["refs"], [URL_REF])
        self.assertEqual(node["created_at"], FIXED_TS)  # 保留原节点创建时间
        self.assertEqual(node["forked_at"], FIXED_TS)
        self.assertEqual(
            node["forked_from"],
            {
                "project_id": "p-20261130-demo",
                "network_id": "net-20261130-demo",
                "session_id": "ses-20261130-demo",
                "node_id": "n-src",
            },
        )
        self.assertEqual(payload["source"]["project_id"], "p-20261130-demo")
        self.assertEqual(payload["source"]["session_id"], "ses-20261130-demo")
        self.assertEqual(payload["source"]["node_id"], "n-src")

    def test_fork_leaves_source_network_untouched(self):
        before = self.session.network_path.read_bytes()
        ops.fork(self.target, self.session, self.source_node)
        self.assertEqual(self.session.network_path.read_bytes(), before)
        source_network = self.read_network(self.session)
        self.assertEqual([node["node_id"] for node in source_network["nodes"]], ["n-src"])

    def test_forked_node_can_be_linked_in_target(self):
        payload = ops.fork(self.target, self.session, self.source_node)
        forked = payload["node"]["node_id"]
        local = self.add("structured", "本地结论", session=self.target)
        self.link("basis", local, forked, session=self.target)
        self.assertEqual(self.read_network(self.target)["edges"][0]["to"], forked)

    def test_fork_refuses_same_session(self):
        with self.assertRaises(NetworkOpError):
            ops.fork(self.session, self.session, self.source_node)

    def test_fork_refuses_missing_or_retracted_source_node(self):
        with self.assertRaises(NetworkOpError):
            ops.fork(self.target, self.session, "n-missing")
        ops.retract(self.session, self.source_node)
        with self.assertRaises(NetworkOpError):
            ops.fork(self.target, self.session, self.source_node)

    def test_fork_requires_initialized_target(self):
        _payload, third = self.new_session(title="Third", slug="third")
        with self.assertRaises(NetworkMissingError):
            ops.fork(third, self.session, self.source_node)

    def test_fork_provenance_is_validated_on_load(self):
        payload = ops.fork(self.target, self.session, self.source_node)
        network_path = self.target.network_path
        network = self.read_network(self.target)
        network["nodes"][0].pop("forked_at")
        self.write_network(network, self.target)
        with self.assertRaises(NetworkValidationError):
            model.load_network(self.target)
        self.assertTrue(network_path.is_file())
        self.assertEqual(payload["node"]["forked_from"]["node_id"], "n-src")


class ForkCoordinatesTests(NetworkWorkspaceTest):
    """P2-1 终修：跨项目 fork 的来源坐标与同 session 判重（按物理 root）。"""

    def setUp(self) -> None:
        super().setUp()
        self.init_network()  # 目标：项目 A 的 ses-20261130-demo
        self.other_project = self.new_project(title="Other Project", slug="other")
        _payload, self.other_session = self.new_session_in(
            self.other_project, title="Demo Session", slug="demo"
        )
        # 同一 Space 两个项目可以有同名 session_id（唯一性只在项目内）
        self.assertEqual(self.other_session.session_id, self.session.session_id)
        self.assertNotEqual(self.other_project.project_id, self.session.project_ref.project_id)
        ops.init_network(self.other_session, created_at=FIXED_TS)
        self.source_node = ops.add_node(
            self.other_session, type="source", label="来自 B 项目", created_at=FIXED_TS
        )["node"]["node_id"]

    def test_fork_across_projects_with_same_session_id(self):
        payload = ops.fork(
            self.session, self.other_session, self.source_node, forked_at=FIXED_TS
        )
        node = payload["node"]
        self.assertEqual(node["forked_from"]["project_id"], "p-20261130-other")
        self.assertEqual(node["forked_from"]["session_id"], "ses-20261130-demo")
        self.assertEqual(node["forked_from"]["network_id"], "net-20261130-demo")
        self.assertEqual(node["forked_from"]["node_id"], self.source_node)
        self.assertEqual(payload["source"]["project_id"], "p-20261130-other")
        # 两个同 id 网络各自独立：目标多一个节点，源不变
        self.assertEqual(len(self.read_network()["nodes"]), 1)
        self.assertEqual(len(self.read_network(self.other_session)["nodes"]), 1)
        # 来源坐标可唯一定位：project_id + session_id 能还原源网络路径（目录层次为证）
        self.assertEqual(
            self.other_session.network_path.parts[-4:],
            ("p-20261130-other", "ses-20261130-demo", "__files__", "network.json"),
        )

    def test_fork_requires_source_project_coordinate(self):
        # 源 session 解析不出所属项目 → fork 拒绝并说明（forked_from.project_id 必需）
        from study_arca import refs

        bare = refs.SessionRef(self.other_session.session_id, root_dir=self.other_session.root)
        with self.assertRaises(NetworkOpError) as ctx:
            ops.fork(self.session, bare, self.source_node)
        self.assertIn("project", str(ctx.exception))

    def test_same_session_detection_is_by_physical_root(self):
        # 同一物理 root 换一种 SessionRef 构造（无 project_ref）仍要拒
        from study_arca import refs

        same_root = refs.SessionRef(self.session.session_id, root_dir=self.session.root)
        with self.assertRaises(NetworkOpError) as ctx:
            ops.fork(self.session, same_root, self.source_node)
        self.assertIn("同一个 session", str(ctx.exception))


class ManagedWriteTests(NetworkWorkspaceTest):
    """受管写护栏：正常操作不破坏一致性；手改文件会被 Space 校验抓出来。"""

    def test_ops_keep_space_fully_consistent(self):
        from arca_wiki.adapters.filesystem import backend as wiki_backend

        self.init_network()
        self.add("source", "A")
        result = wiki_backend.load_space(str(self.session.project_ref.space_ref.root))
        self.assertEqual(list(result.errors), [], "受管写后 Space 不应有任何结构/哈希错误")

    def test_manual_edit_is_caught_as_hash_mismatch(self):
        from arca_wiki.adapters.filesystem import backend as wiki_backend

        self.init_network()
        self.add("source", "A")
        self.session.network_path.write_text('{"schema": "arca.network/1"}\n', encoding="utf-8")
        result = wiki_backend.load_space(str(self.session.project_ref.space_ref.root))
        codes = {error.code for error in result.errors}
        self.assertIn("file_hash_mismatch", codes)


if __name__ == "__main__":
    unittest.main()
