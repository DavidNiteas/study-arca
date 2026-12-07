"""迷你网络（P2.5 任务④）：四级各自持 `__files__/network.json`，复用 P2.3 原语。

护栏：
- sec/ch/bk 各自 init/add_node/link 可用；
- network_id 派生对称（ses-/sec-/ch-/bk- → net-）；
- 叙事级网络节点用 refs 指向下级实体，与 P2.3 refs 校验兼容（含 kind=session）；
- 宿主不匹配（拿别的实体 id 冒充）被校验抓住。
"""

from __future__ import annotations

import json
import unittest

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.network import lint as network_lint
from study_arca.network import ops as network_ops


class MiniNetworkTests(NarrativeWorkspaceTest):
    def test_network_id_derivation_is_symmetric(self):
        self.assertEqual(
            refs.network_id_for_entity("ses-20261130-demo"), "net-20261130-demo"
        )
        for kind, prefix in (("section", "sec"), ("chapter", "ch"), ("book", "bk")):
            with self.subTest(kind=kind):
                self.assertEqual(
                    refs.network_id_for_entity(f"{prefix}-20261130-demo"),
                    "net-20261130-demo",
                )
        # 四级同一实现（session 窄化版也走它）
        self.assertEqual(
            refs.network_id_for_session("ses-20261130-demo"), "net-20261130-demo"
        )

    def test_each_level_can_init_add_node_and_link(self):
        for kind in ("section", "chapter", "book"):
            with self.subTest(kind=kind):
                entity = self.entity_ref(self.new_entity(kind, title=f"{kind}网", slug=kind))
                init = network_ops.init_network(entity)
                self.assertEqual(init["network_id"], f"net-20261130-{kind}")
                a = network_ops.add_node(entity, type="structured", label="结论")["node"]
                b = network_ops.add_node(entity, type="source", label="依据")["node"]
                network_ops.link(
                    entity, rel="basis", from_node=a["node_id"], to_node=b["node_id"]
                )
                data = json.loads(entity.network_path.read_text(encoding="utf-8"))
                self.assertEqual(data["session_id"], entity.entity_id)
                self.assertEqual(len(data["nodes"]), 2)
                self.assertEqual(len(data["edges"]), 1)
                report = network_lint.lint_network(entity)
                self.assertEqual(report["errors"], [])

    def test_section_network_node_refers_to_session(self):
        session = self.new_session(title="被指会话", slug="sref")
        entity = self.entity_ref(self.new_entity("section", title="指会话", slug="snet"))
        network_ops.init_network(entity)
        network_ops.add_node(
            entity,
            type="session",
            label="会话节点",
            refs=[{"kind": "session", "value": session["session_id"]}],
        )
        report = network_lint.lint_network(entity)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["status"], "ok", report["warnings"])
        self.assertEqual(report["warnings"], [])

    def test_chapter_network_node_refers_to_section(self):
        section = self.new_entity("section", title="被指节", slug="cref")
        entity = self.entity_ref(self.new_entity("chapter", title="指节章", slug="cnet"))
        network_ops.init_network(entity)
        network_ops.add_node(
            entity,
            type="structured",
            label="节节点",
            refs=[{"kind": "section", "value": section["entity_id"]}],
        )
        report = network_lint.lint_network(entity)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])

    def test_foreign_host_id_is_detected(self):
        entity = self.entity_ref(self.new_entity("section", title="宿主", slug="host"))
        other = self.entity_ref(self.new_entity("section", title="他者", slug="other"))
        network_ops.init_network(entity)
        data = json.loads(entity.network_path.read_text(encoding="utf-8"))
        data["session_id"] = other.entity_id
        data["network_id"] = refs.network_id_for_entity(other.entity_id)
        entity.network_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        report = network_lint.lint_network(entity)
        # 网络声明的是「它者」，而载体是 section host → 宿主不一致
        joined = "\n".join(report["errors"])
        self.assertIn("network_session_mismatch", joined)


if __name__ == "__main__":
    unittest.main()
