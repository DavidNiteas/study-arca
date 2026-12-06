"""叙事元类归档（P2.5 任务②）：归档**可选**，机制直接复用 P2.4。

护栏：
- 创建后不归档合法（卡索引空、无切片目录）；
- publish 产生不可变 `v1` 切片链，切片带 `entity_kind` + 宿主实体 id；
- 部分归档按 part 切；
- cite 从切片 fork（不追源）、来源坐标含版本。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.entity.errors import ArchiveError
from study_arca.network import ops as network_ops


class ArchiveOptionalTests(NarrativeWorkspaceTest):
    def test_creation_without_archive_is_legal(self):
        payload = self.new_entity("section", title="未归档", slug="raw")
        entity = self.entity_ref(payload)
        card = json.loads(entity.card_path.read_text(encoding="utf-8"))
        self.assertEqual(card["archive"], {"current": None, "versions": []})
        self.assertFalse((entity.root / "files" / "archive").exists())
        self.assertEqual(self.versions(entity)["versions"], [])

    def test_publish_creates_immutable_chain(self):
        payload = self.new_entity("chapter", title="归档章", slug="arch")
        entity = self.entity_ref(payload)
        first = self.publish(entity, note="拿去用")
        self.assertEqual(first["version"], "v1")
        path = entity.root / "files" / "archive" / "v1.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "arca.archive/1")
        self.assertEqual(data["entity_kind"], "chapter")
        self.assertEqual(data["session_id"], entity.entity_id)
        self.assertEqual(data["selection"]["parts"], None)
        self.assertTrue(data["snapshot_scope"].startswith("subtree:"))

        second = self.publish(entity)
        self.assertEqual(second["version"], "v2")
        report = self.versions(entity)
        self.assertEqual(report["versions"], ["v1", "v2"])
        self.assertEqual(report["current"], "v2")
        self.assertTrue(report["consistent"])
        # 全归档 → 生命周期派生 archived
        self.assertEqual(self.show(entity)["lifecycle"], "archived")

    def test_partial_archive_by_part(self):
        payload = self.new_entity("section", title="部分", slug="part")
        entity = self.entity_ref(payload)
        result = self.publish(entity, parts=["body"])
        self.assertFalse(result["full"])
        data = json.loads(
            (entity.root / "files" / "archive" / "v1.json").read_text(encoding="utf-8")
        )
        self.assertEqual(data["selection"]["parts"], ["body"])
        self.assertEqual([entry["part"] for entry in data["parts"]], ["body"])
        self.assertEqual(self.versions(entity)["parts"], {"v1": ["body"]})
        # 部分归档不动 lifecycle（「结论可用」≠ 整个实体归档）
        self.assertEqual(self.show(entity)["lifecycle"], "active")


class NarrativeCitationTests(NarrativeWorkspaceTest):
    def test_cite_forks_nodes_from_source_slice(self):
        source = self.entity_ref(self.new_entity("section", title="源", slug="src"))
        target = self.entity_ref(self.new_entity("section", title="目标", slug="dst"))
        network_ops.init_network(source)
        node = network_ops.add_node(source, type="structured", label="结论")["node"]
        self.publish(source)

        network_ops.init_network(target)
        result = self.cite(
            target, refs.ArchiveRef(source, "v1"), [node["node_id"]]
        )
        self.assertEqual(result["source_version"], "v1")
        self.assertEqual(result["counts"], {"nodes": 1, "edges": 0})
        target_network = json.loads(target.network_path.read_text(encoding="utf-8"))
        forked = target_network["nodes"][0]["forked_from"]
        self.assertEqual(forked["session_id"], source.entity_id)
        self.assertEqual(forked["archive_version"], "v1")

    def test_self_citation_is_rejected(self):
        entity = self.entity_ref(self.new_entity("section", title="自引", slug="self"))
        network_ops.init_network(entity)
        network_ops.add_node(entity, type="structured", label="A")
        self.publish(entity)
        with self.assertRaises(ArchiveError) as caught:
            self.cite(entity, refs.ArchiveRef(entity, "v1"))
        self.assertIn("同一个 section", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
