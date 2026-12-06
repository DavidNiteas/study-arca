"""生命周期操作面（P3.2 ①）：suspend / resume / archive_inputs / clear_archive_inputs。

护栏（一条一个用例，逐条可红）：

- 状态迁移矩阵：active→suspended→active、active→archived、suspended→archived（归档压过挂起）；
- **归档态优先**：archived 的 suspend/resume 一律拒，且拒绝时卡字节一个都不动（P2.2 口径）；
- 幂等：重复 suspend/resume 不改字节、不刷新首次时间；
- 挂起原因 `suspended_note`（P3.2 schema 演进，可选键）只在挂起期间成立，恢复即删键；
- 全走**受管写卡**：操作后 `load_space` 无 `file_hash_mismatch`（manifest 跟着更新）；
- 四级同构：session/section/chapter/book 在每个操作上行为一致。
"""

from __future__ import annotations

import copy
import unittest

from narrative_support import NarrativeWorkspaceTest

from study_arca.entity import lifecycle
from study_arca.entity.card import CardError
from study_arca.entity.errors import LifecycleError
from study_arca.session import archive as archive_mod
from study_arca.session import card as card_mod
from study_arca.session import _substrate as session_substrate


class LifecycleOpsTest(NarrativeWorkspaceTest):
    # -- 便捷 ---------------------------------------------------------------

    def card(self, entity) -> dict:
        return card_mod.load_card(entity)

    def card_bytes(self, entity) -> bytes:
        return entity.card_path.read_bytes()

    def space(self):
        return self.project.space_ref

    def all_four(self):
        """四个 kind 各一个实体（session 用 new_session，叙事级用 new_entity）。"""

        session_payload = self.new_session(title="会话", slug="life")
        session = self.session_ref(session_payload)
        yield session
        for kind in ("section", "chapter", "book"):
            payload = self.new_entity(kind, title=f"实体-{kind}", slug=f"life-{kind}")
            yield self.entity_ref(payload)

    # -- 状态迁移 -----------------------------------------------------------

    def test_suspend_then_resume_round_trip(self):
        entity = self.session_ref(self.new_session(title="会话", slug="a"))
        before = self.card(entity)
        self.assertEqual(lifecycle.derive(before), "active")

        suspended = lifecycle.suspend(entity)
        self.assertTrue(suspended["changed"])
        self.assertEqual(suspended["lifecycle"], "suspended")
        self.assertEqual(suspended["previous_lifecycle"], "active")
        self.assertIsNotNone(suspended["suspended_at"])
        after = self.card(entity)
        self.assertEqual(lifecycle.derive(after), "suspended")
        self.assertTrue(lifecycle.is_suspended(after))

        resumed = lifecycle.resume(entity)
        self.assertTrue(resumed["changed"])
        self.assertEqual(resumed["lifecycle"], "active")
        self.assertEqual(resumed["previous_lifecycle"], "suspended")
        final = self.card(entity)
        self.assertIsNone(final["lifecycle_inputs"]["suspended_at"])
        self.assertNotIn("suspended_note", final["lifecycle_inputs"])
        self.assertFalse(lifecycle.is_suspended(final))

    def test_suspend_note_is_persisted_and_cleared_on_resume(self):
        entity = self.session_ref(self.new_session(title="会话", slug="note"))
        lifecycle.suspend(entity, note="等待外部输入")
        card = self.card(entity)
        self.assertEqual(card["lifecycle_inputs"]["suspended_note"], "等待外部输入")
        self.assertEqual(lifecycle.suspended_note(card), "等待外部输入")

        lifecycle.resume(entity)
        card = self.card(entity)
        self.assertNotIn(
            "suspended_note",
            card["lifecycle_inputs"],
            "恢复后挂起原因必须一并清除（原因不能脱离挂起状态残留）",
        )

    def test_suspend_without_note_does_not_add_key(self):
        entity = self.session_ref(self.new_session(title="会话", slug="nonote"))
        lifecycle.suspend(entity)
        card = self.card(entity)
        self.assertEqual(
            set(card["lifecycle_inputs"]), {"suspended_at", "archived_at"}
        )

    def test_blank_suspend_note_is_refused(self):
        entity = self.session_ref(self.new_session(title="会话", slug="blank"))
        with self.assertRaises(LifecycleError) as caught:
            lifecycle.suspend(entity, note="   ")
        self.assertIn("--note", str(caught.exception))

    def test_operations_are_idempotent_and_keep_bytes(self):
        entity = self.session_ref(self.new_session(title="会话", slug="idem"))
        first = lifecycle.suspend(entity, note="第一次")
        snapshot = self.card_bytes(entity)
        second = lifecycle.suspend(entity)
        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(second["suspended_at"], first["suspended_at"])
        self.assertEqual(self.card_bytes(entity), snapshot, "幂等 suspend 不得重写卡字节")

        lifecycle.resume(entity)
        resumed_bytes = self.card_bytes(entity)
        again = lifecycle.resume(entity)
        self.assertFalse(again["changed"])
        self.assertEqual(self.card_bytes(entity), resumed_bytes)

    # -- 归档态优先 ---------------------------------------------------------

    def test_archived_refuses_suspend_and_resume(self):
        entity = self.session_ref(self.new_session(title="会话", slug="arch"))
        archive_mod.publish(entity)
        card = self.card(entity)
        self.assertEqual(lifecycle.derive(card), "archived")
        snapshot = self.card_bytes(entity)
        for action in (lifecycle.suspend, lifecycle.resume):
            with self.subTest(action=action.__name__):
                with self.assertRaises(LifecycleError) as caught:
                    action(entity)
                self.assertIn("已归档", str(caught.exception))
                self.assertEqual(
                    self.card_bytes(entity), snapshot, "拒绝路径不得改动卡的字节"
                )

    def test_archive_inputs_presses_archived_without_slice(self):
        entity = self.session_ref(self.new_session(title="会话", slug="input"))
        payload = lifecycle.archive_inputs(entity)
        self.assertTrue(payload["changed"])
        self.assertEqual(payload["lifecycle"], "archived")
        card = self.card(entity)
        self.assertEqual(lifecycle.derive(card), "archived")
        self.assertEqual(card["archive"], {"current": None, "versions": []})
        self.assertFalse(entity.archive_dir.exists(), "archive_inputs 不发切片")

    def test_archive_inputs_wins_over_suspended_and_is_idempotent(self):
        entity = self.session_ref(self.new_session(title="会话", slug="both"))
        lifecycle.suspend(entity, note="先挂起")
        payload = lifecycle.archive_inputs(entity)
        self.assertEqual(payload["previous_lifecycle"], "suspended")
        self.assertEqual(payload["lifecycle"], "archived")
        card = self.card(entity)
        self.assertIsNotNone(
            card["lifecycle_inputs"]["suspended_at"],
            "归档压过挂起，但挂起输入本身不丢弃（派生值才是 archived）",
        )
        again = lifecycle.archive_inputs(entity)
        self.assertFalse(again["changed"])

    def test_clear_archive_inputs_clears_pointer_keeps_versions(self):
        entity = self.session_ref(self.new_session(title="会话", slug="clear"))
        archive_mod.publish(entity, note="v1")
        card = self.card(entity)
        self.assertEqual(card["archive"]["current"], "v1")
        self.assertEqual(card["archive"]["versions"], ["v1"])

        payload = lifecycle.clear_archive_inputs(entity)
        self.assertTrue(payload["changed"])
        self.assertEqual(payload["lifecycle"], "active")
        self.assertIsNone(payload["archive_current"])
        card = self.card(entity)
        self.assertIsNone(card["lifecycle_inputs"]["archived_at"])
        self.assertEqual(card["archive"]["versions"], ["v1"], "版本链不动")
        self.assertIsNone(card["archive"]["current"])
        self.assertTrue(
            entity.archive_slice_path("v1").is_file(), "切片一个字节都不删（不可变链）"
        )
        again = lifecycle.clear_archive_inputs(entity)
        self.assertFalse(again["changed"])

    def test_clear_archive_inputs_keeps_suspended_state(self):
        entity = self.session_ref(self.new_session(title="会话", slug="clearsus"))
        lifecycle.suspend(entity, note="挂起")
        lifecycle.archive_inputs(entity)
        lifecycle.clear_archive_inputs(entity)
        card = self.card(entity)
        self.assertEqual(lifecycle.derive(card), "suspended")
        self.assertIsNotNone(card["lifecycle_inputs"]["suspended_at"])

    # -- 受管写卡 -----------------------------------------------------------

    def test_operations_are_managed_writes(self):
        import hashlib

        entity = self.session_ref(self.new_session(title="会话", slug="managed"))
        lifecycle.suspend(entity, note="受管")
        # 受管写 = manifest 跟着更新：严格加载不再报 file_hash_mismatch
        model, page_paths = session_substrate.load_model(self.space())
        relative = session_substrate.rel_posix(self.space().root, entity.root)
        owner = next(page_id for page_id, path in page_paths.items() if path == relative)
        records = [
            record
            for record in model.files.values()
            if record.owner_page_id == owner and record.filename == "session.json"
        ]
        self.assertEqual(len(records), 1)
        self.assertEqual(
            records[0].sha256, hashlib.sha256(self.card_bytes(entity)).hexdigest()
        )

    # -- 四级同构 -----------------------------------------------------------

    def test_all_four_kinds_support_suspend_resume_archive_inputs(self):
        for entity in self.all_four():
            with self.subTest(kind=entity.kind):
                before = self.card_bytes(entity)
                payload = lifecycle.suspend(entity)
                self.assertEqual(payload["kind"], entity.kind)
                self.assertEqual(payload["lifecycle"], "suspended")
                self.assertNotEqual(self.card_bytes(entity), before)

                resumed = lifecycle.resume(entity)
                self.assertEqual(resumed["lifecycle"], "active")

                archived = lifecycle.archive_inputs(entity)
                self.assertEqual(archived["lifecycle"], "archived")
                with self.assertRaises(LifecycleError):
                    lifecycle.suspend(entity)

                cleared = lifecycle.clear_archive_inputs(entity)
                self.assertEqual(cleared["lifecycle"], "active")

    # -- 卡校验（schema 演进）----------------------------------------------

    def test_suspended_note_requires_suspended_at(self):
        card = self.card(self.session_ref(self.new_session(title="会话", slug="schema")))
        broken = copy.deepcopy(card)
        broken["lifecycle_inputs"] = {"suspended_at": None, "suspended_note": "孤立原因"}
        with self.assertRaises(CardError) as caught:
            card_mod.validate_card(broken)
        self.assertIn("suspended_note", str(caught.exception))

    def test_unknown_lifecycle_field_still_rejected(self):
        card = self.card(self.session_ref(self.new_session(title="会话", slug="schema2")))
        broken = copy.deepcopy(card)
        broken["lifecycle_inputs"] = {"suspended_at": None, "archived_at": None, "why": "x"}
        with self.assertRaises(CardError):
            card_mod.validate_card(broken)


if __name__ == "__main__":
    unittest.main()
