"""生命周期操作面（1.3.0）：suspend / resume。

护栏：
- 状态迁移 active↔suspended；
- 幂等：重复 suspend/resume 不改字节、不刷新首次时间；
- 挂起原因 `suspended_note` 只在挂起期间成立，恢复即删键；
- 全走**受管写卡**（manifest 跟着更新）；
- 四级同构：session/section/chapter/book 行为一致。
"""

from __future__ import annotations

import copy
import unittest

from narrative_support import NarrativeWorkspaceTest

from study_arca.entity import lifecycle
from study_arca.entity.card import CardError
from study_arca.entity.errors import LifecycleError
from study_arca.session import card as card_mod
from study_arca.session import _substrate as session_substrate


class LifecycleOpsTest(NarrativeWorkspaceTest):
    def card(self, entity) -> dict:
        return card_mod.load_card(entity)

    def card_bytes(self, entity) -> bytes:
        return entity.card_path.read_bytes()

    def space(self):
        return self.project.space_ref

    def all_four(self):
        session_payload = self.new_session(title="会话", slug="life")
        yield self.session_ref(session_payload)
        for kind in ("section", "chapter", "book"):
            payload = self.new_entity(kind, title=f"实体-{kind}", slug=f"life-{kind}")
            yield self.entity_ref(payload)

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
        self.assertEqual(set(card["lifecycle_inputs"]), {"suspended_at"})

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

    def test_operations_are_managed_writes(self):
        import hashlib

        entity = self.session_ref(self.new_session(title="会话", slug="managed"))
        lifecycle.suspend(entity, note="受管")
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

    def test_all_four_kinds_support_suspend_resume(self):
        for entity in self.all_four():
            with self.subTest(kind=entity.kind):
                before = self.card_bytes(entity)
                payload = lifecycle.suspend(entity)
                self.assertEqual(payload["kind"], entity.kind)
                self.assertEqual(payload["lifecycle"], "suspended")
                self.assertNotEqual(self.card_bytes(entity), before)

                resumed = lifecycle.resume(entity)
                self.assertEqual(resumed["lifecycle"], "active")

    def test_suspended_note_requires_suspended_at(self):
        card = self.card(self.session_ref(self.new_session(title="会话", slug="schema")))
        broken = copy.deepcopy(card)
        broken["lifecycle_inputs"] = {"suspended_at": None, "suspended_note": "孤立原因"}
        with self.assertRaises(CardError) as caught:
            card_mod.validate_card(broken)
        self.assertIn("suspended_note", str(caught.exception))

    def test_legacy_archive_inputs_are_tolerated_and_dropped_on_save(self):
        entity = self.session_ref(self.new_session(title="会话", slug="legacy"))
        card = self.card(entity)
        card["archive"] = {"current": "v1", "versions": ["v1"]}
        card["lifecycle_inputs"]["archived_at"] = "2026-01-01T00:00:00+00:00"
        card_mod.write_card(entity, card)
        cleaned = self.card(entity)
        self.assertNotIn("archive", cleaned)
        self.assertNotIn("archived_at", cleaned["lifecycle_inputs"])
        self.assertEqual(lifecycle.derive(cleaned), "active")


if __name__ == "__main__":
    unittest.main()
