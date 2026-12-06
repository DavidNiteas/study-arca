"""归档（P2.4 任务①②③）：切片不可变、版本链、部分归档、快照、卡受管写、引用解耦。

设计权威：01 §2.9.1（归档语义）+ 02 P2.4。测试按**护栏名**组织（一条护栏一个用例），
以便复审逐条对照任务书。
"""

from __future__ import annotations

import hashlib
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

from network_support import FIXED_TS, NetworkWorkspaceTest

from study_arca import refs
from study_arca.network import model as network_model
from study_arca.session import archive as archive_mod
from study_arca.session import card as card_mod
from study_arca.session import lifecycle
from study_arca.session import _substrate as session_substrate
from study_arca.session.errors import ArchiveConflict, ArchiveError
from arca_wiki.adapters.filesystem import backend as wiki_backend


class ArchiveSeedTest(NetworkWorkspaceTest):
    """带一个「结论 + 依据」网络的 session（部分归档与引用用例的公共种子）。"""

    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.basis = self.add("source", "论文A")
        self.conclusion = self.add(
            "structured", "结论1", props={"part": "body.conclusions"}
        )
        self.goal = self.add("structured", "目标注记", props={"part": "body.goal"})
        self.link("basis", self.conclusion, self.basis)
        self.link("basis", self.goal, self.basis)

    # -- 便捷 ---------------------------------------------------------------

    def publish(self, session=None, **kwargs) -> dict:
        kwargs.setdefault("created_at", FIXED_TS)
        return archive_mod.publish(session or self.session, **kwargs)

    @property
    def space_ref(self):
        return self.session.project_ref.space_ref

    def retract(self, node_id: str, session=None) -> dict:
        from study_arca.network import ops as network_ops

        return network_ops.retract(
            session or self.session, node_id, retracted_at=FIXED_TS
        )

    def slice_json(self, version: str, session=None) -> dict:
        path = (session or self.session).archive_slice_path(version)
        return json.loads(path.read_text(encoding="utf-8"))

    def card(self, session=None) -> dict:
        return card_mod.load_card(session or self.session)

    def new_network_session(self, *, title: str, slug: str):
        """同项目内再建一个 session（网络已 init），用于引用测试。"""

        payload, session = self.new_session(title=title, slug=slug)
        self.init_network(session)
        return session


class SliceShapeTests(ArchiveSeedTest):
    def test_slice_records_frozen_nodes_edges_and_template_lineage(self):
        result = self.publish(note="可以拿去用")
        data = self.slice_json("v1")

        self.assertEqual(data["schema"], "arca.archive/1")
        self.assertEqual(data["session_id"], self.session.session_id)
        self.assertEqual(data["version"], "v1")
        self.assertEqual(data["note"], "可以拿去用")
        self.assertEqual(data["origin"]["project_id"], self.project.project_id)
        self.assertEqual(data["template"]["id"], "stl-demo")
        self.assertEqual(data["template"]["version"], "1")
        self.assertEqual(
            data["template"]["sha256"], self.card()["template_sha256"]
        )
        # 整归档：卡的全部 part 都进 parts 覆盖声明
        self.assertEqual(
            sorted(entry["part"] for entry in data["parts"]),
            sorted(self.card()["parts"]),
        )
        # 结论侧节点 + 依据边都冻结了（深拷贝，不是引用）
        self.assertEqual(len(data["nodes"]), 3)
        self.assertEqual(len(data["edges"]), 2)
        self.assertIsNone(data["selection"]["parts"])
        self.assertEqual(data["selection"]["node_count"], 3)
        # 切片的节点是独立副本：改切片不影响源网络
        data["nodes"][0]["label"] = "被改过"
        self.assertNotEqual(
            self.read_network()["nodes"][0]["label"], "被改过"
        )
        self.assertTrue(Path(result["slice_path"]).is_file())

    def test_slice_is_frozen_copy_not_live_reference(self):
        self.publish()
        before = self.slice_json("v1")
        # 源网络后续演进（新增节点 + 撤回结论）
        self.add("gap", "新缺口")
        self.retract(self.conclusion)
        after = self.slice_json("v1")
        self.assertEqual(before, after, "已发布切片不得随源网络变化")

    def test_same_version_second_write_rejected_immutable(self):
        self.publish()
        # 制造「卡索引落后于磁盘」：把 v1 切片复制成 v2（卡里只有 v1）
        card = self.card()
        self.assertEqual(card["archive"]["versions"], ["v1"])
        source = self.session.archive_slice_path("v1")
        target = self.session.archive_slice_path("v2")
        target.write_bytes(source.read_bytes())
        with self.assertRaises(ArchiveConflict) as caught:
            self.publish()
        self.assertIn("切片文件已存在", str(caught.exception))

    def test_immutable_write_refuses_overwrite(self):
        path = self.session.archive_dir / "v9.json"
        relative = path.relative_to(self.space_root).as_posix()
        session_substrate.write_immutable(self.space_ref, relative, b'{"x":1}\n')
        with self.assertRaises(ArchiveConflict):
            session_substrate.write_immutable(self.space_ref, relative, b'{"x":2}\n')
        self.assertEqual(path.read_bytes(), b'{"x":1}\n')

    def test_slice_validation_rejects_tampered_structure(self):
        self.publish()
        data = self.slice_json("v1")
        bad = dict(data)
        bad["schema"] = "arca.archive/2"
        with self.assertRaises(ArchiveError):
            archive_mod.validate_slice(bad)

        dangling = json.loads(json.dumps(data))
        dangling["edges"][0]["to"] = "n-does-not-exist"
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.validate_slice(dangling)
        self.assertIn("悬空", str(caught.exception))

        extra = json.loads(json.dumps(data))
        extra["surprise"] = True
        with self.assertRaises(ArchiveError):
            archive_mod.validate_slice(extra)


class VersionChainTests(ArchiveSeedTest):
    def test_v1_then_v2_chain_current_advances_history_kept(self):
        first = self.publish(note="v1")
        second = self.publish(note="v2")
        self.assertEqual((first["version"], second["version"]), ("v1", "v2"))
        card = self.card()
        self.assertEqual(card["archive"]["versions"], ["v1", "v2"])
        self.assertEqual(card["archive"]["current"], "v2")
        self.assertTrue(self.session.archive_slice_path("v1").is_file())
        self.assertTrue(self.session.archive_slice_path("v2").is_file())

        report = archive_mod.versions(self.session)
        self.assertEqual(report["current"], "v2")
        self.assertEqual(report["versions"], ["v1", "v2"])
        self.assertTrue(report["consistent"])
        self.assertEqual([row["version"] for row in report["rows"]], ["v1", "v2"])
        self.assertEqual(report["parts"], {"v1": None, "v2": None})

    def test_versions_reports_missing_and_orphan_slices(self):
        self.publish()
        self.publish()
        self.session.archive_slice_path("v1").unlink()
        report = archive_mod.versions(self.session)
        self.assertEqual(report["missing_slices"], ["v1"])
        self.assertFalse(report["consistent"])

        # 反向：磁盘上有卡里没有的版本
        orphan = self.session.archive_slice_path("v5")
        orphan.write_bytes(self.session.archive_slice_path("v2").read_bytes())
        report = archive_mod.versions(self.session)
        self.assertEqual(report["orphan_slices"], ["v5"])
        self.assertFalse(report["consistent"])

    def test_versions_degrades_on_corrupt_slice(self):
        """P3-1：单个坏切片不中断版本链报告——进 `invalid` + stderr [WARN]，其余照列。"""

        self.publish(note="v1")
        self.publish(note="v2")
        self.session.archive_slice_path("v2").write_text("{不是 JSON", encoding="utf-8")

        err = StringIO()
        with redirect_stderr(err):
            report = archive_mod.versions(self.session)

        self.assertEqual([row["version"] for row in report["rows"]], ["v1", "v2"])
        self.assertIn("nodes", report["rows"][0], "好版本照常给摘要")
        self.assertIn("invalid", report["rows"][1])
        self.assertNotIn("nodes", report["rows"][1], "坏版本只列索引，不编造摘要")
        self.assertEqual([item["version"] for item in report["invalid"]], ["v2"])
        self.assertIn("JSON", report["invalid"][0]["error"])
        self.assertFalse(report["consistent"])
        self.assertIn("[WARN]", err.getvalue())
        self.assertIn("v2", err.getvalue())


class PartialArchiveTests(ArchiveSeedTest):
    def test_partial_slice_only_contains_selected_part_plus_basis_closure(self):
        result = self.publish(parts=["body.conclusions"])
        data = self.slice_json("v1")

        self.assertFalse(result["full"])
        self.assertEqual(data["selection"]["parts"], ["body.conclusions"])
        covered_parts = [entry["part"] for entry in data["parts"]]
        self.assertEqual(covered_parts, ["body.conclusions"])
        node_ids = [node["node_id"] for node in data["nodes"]]
        self.assertIn(self.conclusion, node_ids)
        self.assertIn(self.basis, node_ids, "依据闭包必须补齐（否则 basis 边悬空）")
        self.assertNotIn(self.goal, node_ids, "未选 part 的节点不得进切片")
        self.assertEqual(data["selection"]["closure_node_ids"], [self.basis])
        self.assertEqual(len(data["edges"]), 1)

    def test_partial_archive_does_not_touch_lifecycle(self):
        self.publish(parts=["body.conclusions"])
        card = self.card()
        self.assertIsNone(card["lifecycle_inputs"]["archived_at"])
        self.assertEqual(lifecycle.derive(card), "active")
        self.assertEqual(card["archive"]["parts"], {"v1": ["body.conclusions"]})

    def test_full_archive_sets_archived_at(self):
        result = self.publish()
        card = self.card()
        self.assertEqual(result["lifecycle"], "archived")
        self.assertEqual(card["lifecycle_inputs"]["archived_at"], FIXED_TS)
        self.assertEqual(lifecycle.derive(card), "archived")

    def test_unknown_part_rejected(self):
        with self.assertRaises(ArchiveError) as caught:
            self.publish(parts=["body.nope"])
        self.assertIn("没有 part", str(caught.exception))

    def test_partial_archive_with_no_selected_nodes_warns(self):
        """P3-3：网络在但选中 0 节点 → stderr [WARN]（区别于网络缺失的合法空切片）。"""

        err = StringIO()
        with redirect_stderr(err):
            result = self.publish(parts=["abstract"])
        self.assertEqual(result["nodes"], 0)
        self.assertTrue(result["network_present"])
        self.assertIn("[WARN]", err.getvalue())
        self.assertIn("选中 0 个节点", err.getvalue())
        # 仍然发布成功且生命周期不动（告警不是拒绝）
        self.assertEqual(self.card()["archive"]["current"], "v1")
        self.assertIsNone(self.card()["lifecycle_inputs"]["archived_at"])
        data = self.slice_json("v1")
        self.assertTrue(data["network"]["present"])
        self.assertEqual(data["nodes"], [])


class SnapshotTests(ArchiveSeedTest):
    def test_publish_takes_subtree_snapshot_recorded_in_slice_and_ledger(self):
        # 账本已退役（M1-C1）：快照改为纯锚点，切片只登记 anchor 语义，不再有账本行可解析。
        published = self.publish()
        data = self.slice_json("v1")
        root_page_id = self.session_root_page_id()
        self.assertEqual(data["snapshot_scope"], f"subtree:{root_page_id}")
        self.assertRegex(data["snapshot_id"], r"^snap_[0-9a-f]{16}$")
        self.assertEqual(len(data["snapshot_semantic_hash"]), 64)
        self.assertEqual(published["snapshot_seq"], 0, "账本退役后 seq 仅为回执占位")
        self.assertFalse(
            (self.space_root / ".wiki" / "ledger.jsonl").exists(),
            "纯锚点快照不得再写账本",
        )

    def test_second_publish_appends_second_snapshot(self):
        # 两次 publish 各写一份切片锚点；id 不同、切片里都读得到（不再有账本可查）。
        self.publish()
        self.publish()
        v1 = self.slice_json("v1")
        v2 = self.slice_json("v2")
        self.assertNotEqual(v1["snapshot_id"], v2["snapshot_id"])
        self.assertRegex(v1["snapshot_id"], r"^snap_[0-9a-f]{16}$")
        self.assertRegex(v2["snapshot_id"], r"^snap_[0-9a-f]{16}$")
        self.assertEqual(v1["snapshot_scope"], v2["snapshot_scope"])

    def test_snapshot_subtree_does_not_touch_object_pool(self):
        # 纯锚点垫片只读模型 + 语义投影：不写对象池、不写账本。
        from unittest.mock import patch

        from study_arca.entity import _substrate

        def boom(*args, **kwargs):
            raise AssertionError("snapshot_subtree 不得写对象池")

        space = refs.SpaceRef(self.space_root)
        with patch("arca_wiki.adapters.filesystem.objects.put", boom):
            result = _substrate.snapshot_subtree(
                space,
                page_id=self.session_root_page_id(),
                label="anchor-probe",
                trigger="archive",
            )
        self.assertRegex(result["snapshot_id"], r"^snap_[0-9a-f]{16}$")
        self.assertEqual(result["scope"], f"subtree:{self.session_root_page_id()}")
        self.assertEqual(result["seq"], 0)
        self.assertEqual(len(result["document_digest"]), 64)
        self.assertFalse((self.space_root / ".wiki" / "ledger.jsonl").exists())
        self.assertFalse((self.space_root / ".wiki" / "objects").exists())


class CardManagedWriteTests(ArchiveSeedTest):
    def test_archive_index_update_goes_through_managed_write(self):
        self.publish()
        # 卡字节的 sha 必须与 manifest 声明一致（write_card 受管写，不是直写文件）
        payload = self.session.card_path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        model, _paths = session_substrate.load_model(self.space_ref)
        records = [
            record
            for record in model.files.values()
            if record.filename == card_mod.CARD_FILENAME
        ]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].sha256, digest)
        # 承载层复核整棵 Space 无 file_hash_mismatch
        loaded = wiki_backend.load_space(str(self.space_root))
        self.assertEqual(tuple(loaded.errors), ())

    def test_hand_edited_card_is_caught_by_hash_mismatch(self):
        self.publish()
        card = self.card()
        card["archive"]["versions"].append("v9")
        card["archive"]["current"] = "v9"
        self.session.card_path.write_text(
            json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        loaded = wiki_backend.load_space(str(self.space_root))
        codes = [item.code for item in loaded.errors]
        self.assertIn("file_hash_mismatch", codes, "手改卡必须被受管写的 sha 校验抓住")


class CitationTests(ArchiveSeedTest):
    def test_cite_forks_slice_nodes_with_version_coordinate(self):
        self.publish(note="v1")
        target = self.new_network_session(title="Consumer", slug="consumer")
        result = archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"))

        self.assertEqual(result["source_version"], "v1")
        self.assertEqual(result["counts"], {"nodes": 3, "edges": 2})
        self.assertEqual(result["skipped_edges"], 0)
        network = json.loads(target.network_path.read_text(encoding="utf-8"))
        self.assertEqual(len(network["nodes"]), 3)
        for node in network["nodes"]:
            source = node["forked_from"]
            self.assertEqual(source["project_id"], self.project.project_id)
            self.assertEqual(source["session_id"], self.session.session_id)
            self.assertEqual(source["network_id"], refs.network_id_for_session(self.session.session_id))
            self.assertEqual(source["archive_version"], "v1")
        self.assertEqual(network_model.validate_network(network), None)

    def test_cite_subset_skips_edges_outside_the_subset(self):
        self.publish()
        target = self.new_network_session(title="Consumer", slug="consumer")
        result = archive_mod.cite(
            target, refs.ArchiveRef(self.session, "v1"), [self.conclusion]
        )
        self.assertEqual(result["source_node_ids"], [self.conclusion])
        self.assertEqual(result["edges"], 0)
        self.assertEqual(result["skipped_edges"], 2)

    def test_cite_self_reference_is_rejected(self):
        """P2-1（终修）：target == source session 的引用硬拒（引用语义是「读他人切片」）。"""

        self.publish(note="v1")
        before = self.session.network_path.read_bytes()
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.cite(self.session, refs.ArchiveRef(self.session, "v1"))
        message = str(caught.exception)
        self.assertIn("同一个 session", message)
        self.assertIn("他人", message, "错误信息必须说明引用语义（读他人归档切片）")
        self.assertEqual(
            self.session.network_path.read_bytes(), before, "拒绝发生在任何写入之前"
        )

    def test_cite_self_reference_rejected_by_identity_too(self):
        """同项目同 session_id 的两个 SessionRef 也算自引（不只看物理根相等）。"""

        self.publish(note="v1")
        shadow = refs.SessionRef(
            self.session.session_id, self.project, self.session.root
        )
        with self.assertRaises(ArchiveError):
            archive_mod.cite(shadow, refs.ArchiveRef(self.session, "v1"))

    def test_cite_duplicate_same_version_rejected(self):
        self.publish()
        target = self.new_network_session(title="Consumer", slug="consumer")
        archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"))
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"))
        self.assertIn("已引用过", str(caught.exception))

    def test_cite_unknown_node_id_rejected(self):
        self.publish()
        target = self.new_network_session(title="Consumer", slug="consumer")
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"), ["n-ghost"])
        self.assertIn("切片里没有节点", str(caught.exception))

    def test_cite_requires_target_network(self):
        self.publish()
        payload, bare = self.new_session(title="Bare", slug="bare")
        with self.assertRaises(Exception) as caught:
            archive_mod.cite(bare, refs.ArchiveRef(self.session, "v1"))
        self.assertIn("网络不存在", str(caught.exception))


class DecouplingTests(ArchiveSeedTest):
    def test_source_publishing_v2_does_not_touch_already_forked_content(self):
        self.publish(note="v1")
        target = self.new_network_session(title="Consumer", slug="consumer")
        archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"))
        before_bytes = target.network_path.read_bytes()
        forked_before = json.loads(before_bytes)["nodes"]

        # 源：撤回结论 + 改标签网络 + 发 v2
        self.retract(self.conclusion)
        self.publish(note="v2")
        self.assertEqual(self.card()["archive"]["current"], "v2")

        self.assertEqual(
            target.network_path.read_bytes(),
            before_bytes,
            "源发新版本对已 fork 内容零影响（无通知、无同步、无重写）",
        )
        forked_after = json.loads(target.network_path.read_text(encoding="utf-8"))["nodes"]
        self.assertEqual(forked_before, forked_after)

    def test_citing_v1_after_source_published_v2_still_yields_v1_content(self):
        self.publish(note="v1")
        self.add("structured", "v2 新增结论", props={"part": "body.conclusions"})
        self.publish(note="v2")
        target = self.new_network_session(title="Consumer", slug="consumer")
        result = archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"))
        self.assertEqual(result["counts"]["nodes"], 3, "cite v1 必须拿到 v1 的冻结内容")
        labels = [node["label"] for node in json.loads(
            target.network_path.read_text(encoding="utf-8")
        )["nodes"]]
        self.assertNotIn("v2 新增结论", labels)

    def test_cited_node_retracted_in_source_is_reported_and_refused(self):
        self.publish(note="v1")
        self.retract(self.conclusion)
        self.publish(note="v2")
        target = self.new_network_session(title="Consumer", slug="consumer")
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.cite(target, refs.ArchiveRef(self.session, "v2"), [self.conclusion])
        self.assertIn("已撤回", str(caught.exception))

    def test_cite_when_source_network_absent_reports_unavailable_drift(self):
        """防护分支：源网络缺席时漂移只能报 `unavailable`（切片仍是权威，引用照常）。"""

        self.publish(note="v1")
        _payload, bare = self.new_session(title="Bare", slug="bare")
        frozen = {
            self.conclusion: {"node_id": self.conclusion, "label": "结论1", "props": {}}
        }
        report = archive_mod._drift_report(bare, frozen)
        self.assertEqual(report, {self.conclusion: "unavailable"})

    def test_slice_belonging_to_another_session_is_rejected(self):
        self.publish(note="v1")
        _payload, other = self.new_session(title="Other", slug="other")
        source = self.session.archive_slice_path("v1")
        target = other.archive_slice_path("v1")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.read_slice(other, "v1")
        self.assertIn("不一致", str(caught.exception))

    def test_drift_reports_changed_and_missing_but_never_blocks(self):
        self.publish(note="v1")
        # 源网络里把依据节点换掉（撤回 + 新增），结论仍在
        self.retract(self.basis)
        target = self.new_network_session(title="Consumer", slug="consumer")
        result = archive_mod.cite(target, refs.ArchiveRef(self.session, "v1"))
        self.assertEqual(result["drift"][self.basis], "retracted")
        self.assertEqual(result["drift"][self.conclusion], "unchanged")


class EmptyNetworkTests(ArchiveSeedTest):
    def test_publish_without_network_is_allowed_and_honest(self):
        payload, session = self.new_session(title="NoNet", slug="nonet")
        result = archive_mod.publish(session, created_at=FIXED_TS)
        data = self.slice_json("v1", session=session)
        self.assertEqual(result["nodes"], 0)
        self.assertFalse(data["network"]["present"])
        self.assertIsNone(data["network"]["id"])
        self.assertEqual(data["nodes"], [])
        self.assertTrue(Path(result["slice_path"]).is_file())

    def test_cite_from_empty_archive_is_rejected(self):
        payload, session = self.new_session(title="NoNet", slug="nonet")
        archive_mod.publish(session, created_at=FIXED_TS)
        target = self.new_network_session(title="Consumer", slug="consumer")
        with self.assertRaises(ArchiveError) as caught:
            archive_mod.cite(target, refs.ArchiveRef(session, "v1"))
        self.assertIn("没有可引用的节点", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
