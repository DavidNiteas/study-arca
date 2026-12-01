"""Session 卡（`arca.session/1`）字段契约测试（P2.2 任务①②）。

护栏：
- 卡键**恰好**等于白名单（无 kind / 无状态字段 / 无风格字段 / 无闭合判据字段）；
- 卡**不复制正文**（parts 只有 `page_id` + `section` 两个键）；
- 骨架两部分（abstract+body）必须齐（缺一即拒）；session_id 双谱系 `ses-`/`task-`；
- 归档索引只留结构（`current` 必须来自 `versions`）；
- 生命周期只存输入；派生规则与 `resume` 语义在 lifecycle 测试里钉；
- P3.1R：`features` 可选（受控标签词汇）；组件卡的卡不存 `lifecycle_inputs`。
"""

from __future__ import annotations

import copy
import re
import unittest
from pathlib import Path

from study_arca.refs import SessionRef
from study_arca.session import card as card_mod
from study_arca.session import lifecycle
from study_arca.session.errors import CardError

BASE_PARTS = {
    "abstract": {"page_id": "page_root", "section": "abstract"},
    "body": {"page_id": "page_root", "section": "body"},
    "body.goal": {"page_id": "page_root", "section": "body.goal"},
    "body.progress": {"page_id": "page_progress", "section": None},
    "body.conclusions": {"page_id": "page_conclusions", "section": None},
}


def make_card(**overrides) -> dict:
    kwargs = {
        "session_id": "ses-20261130-demo",
        "template_id": "stl-demo",
        "template_version": "1",
        "title": "演示会话",
        "parts": copy.deepcopy(BASE_PARTS),
        "created_at": "2026-11-30T00:00:00+00:00",
    }
    kwargs.update(overrides)
    return card_mod.new_card(**kwargs)


class CardShapeTests(unittest.TestCase):
    def test_card_keys_are_exactly_the_whitelist(self):
        card = make_card()
        self.assertLessEqual(set(card), set(card_mod.CARD_KEYS))
        self.assertTrue(set(card) >= set(card_mod.CARD_REQUIRED_KEYS))
        # 红线字段名不得出现在白名单里（A17 kind 退役 + 归档替代闭合）
        self.assertEqual(set(card) & {"kind", "status", "style", "closure"}, set())

    def test_card_carries_no_content(self):
        card = make_card()
        for part, descriptor in card["parts"].items():
            self.assertEqual(set(descriptor), {"page_id", "section"}, part)
        self.assertEqual(card["archive"], {"current": None, "versions": []})
        self.assertEqual(
            card["lifecycle_inputs"], {"suspended_at": None, "archived_at": None}
        )
        self.assertIsNone(card["parent"])

    def test_new_card_rejects_unknown_top_level_key(self):
        for forbidden in ("kind", "status", "style", "closure", "body"):
            with self.subTest(key=forbidden):
                card = make_card()
                card[forbidden] = "x"
                with self.assertRaises(CardError):
                    card_mod.validate_card(card)

    def test_missing_skeleton_part_is_rejected(self):
        for part in card_mod.SKELETON_PARTS:
            with self.subTest(part=part):
                parts = copy.deepcopy(BASE_PARTS)
                del parts[part]
                with self.assertRaises(CardError) as ctx:
                    make_card(parts=parts)
                self.assertIn("骨架", str(ctx.exception))

    def test_part_descriptor_rejects_extra_keys(self):
        parts = copy.deepcopy(BASE_PARTS)
        parts["body.goal"]["content"] = "正文不该进卡"
        with self.assertRaises(CardError):
            make_card(parts=parts)

    def test_part_names_must_follow_part_vocabulary(self):
        parts = copy.deepcopy(BASE_PARTS)
        parts["notes"] = {"page_id": "page_x", "section": None}
        with self.assertRaises(CardError):
            make_card(parts=parts)
        # 合法扩展：body.* 与 extra.*
        for part in ("body.method", "extra.risk"):
            with self.subTest(part=part):
                extended = copy.deepcopy(BASE_PARTS)
                extended[part] = {"page_id": "page_x", "section": None}
                self.assertIn(part, make_card(parts=extended)["parts"])

    def test_session_id_narrowed_to_ses_prefix(self):
        for bad in ("s-001", "demo", "ses-2026-demo", "ses-20261130-Demo", "ses-20261130-"):
            with self.subTest(bad=bad):
                with self.assertRaises(CardError):
                    make_card(session_id=bad)
        self.assertEqual(make_card(session_id="ses-20261130-ok")["session_id"], "ses-20261130-ok")
        # P3.1R 双谱系：任务会话 id 前缀 `task-` 同样合法
        self.assertEqual(make_card(session_id="task-20261130-ok")["session_id"], "task-20261130-ok")

    def test_features_field_is_controlled_vocabulary(self):
        card = make_card(features=["topic", "survey"])
        self.assertEqual(card["features"], ["topic", "survey"])
        with self.assertRaises(CardError):
            make_card(features=["topic", "unknown"])
        with self.assertRaises(CardError):
            make_card(features=["topic", "topic"])

    def test_template_id_and_title_are_required(self):
        with self.assertRaises(CardError):
            make_card(template_id="demo")
        with self.assertRaises(CardError):
            make_card(title="  ")

    def test_parent_accepts_direct_and_reference_modes_only(self):
        for mode in ("direct", "reference"):
            with self.subTest(mode=mode):
                card = make_card(parent={"session_id": "ses-20261130-parent", "mode": mode})
                self.assertEqual(card["parent"]["mode"], mode)
        with self.assertRaises(CardError):
            make_card(parent={"session_id": "ses-20261130-parent", "mode": "hold"})
        with self.assertRaises(CardError):
            make_card(parent={"session_id": "bad", "mode": "direct"})
        with self.assertRaises(CardError):
            make_card(parent={"session_id": "ses-20261130-parent", "mode": "direct", "x": 1})

    def test_archive_index_rules(self):
        good = {"current": "v2", "versions": ["v1", "v2"]}
        self.assertEqual(make_card(archive=good)["archive"], good)
        with self.assertRaises(CardError):
            make_card(archive={"current": "v3", "versions": ["v1", "v2"]})
        with self.assertRaises(CardError):
            make_card(archive={"current": None, "versions": ["v1", "v1"]})
        with self.assertRaises(CardError):
            make_card(archive={"current": None, "versions": ["1"]})
        with self.assertRaises(CardError):
            make_card(archive={"current": "v1", "versions": ["v1"], "extra": 1})

    def test_lifecycle_inputs_are_timestamps_or_null(self):
        inputs = {"suspended_at": "2026-11-30T01:00:00+00:00", "archived_at": None}
        self.assertEqual(make_card(lifecycle_inputs=inputs)["lifecycle_inputs"], inputs)
        with self.assertRaises(CardError):
            make_card(lifecycle_inputs={"suspended_at": "yesterday"})
        with self.assertRaises(CardError):
            make_card(lifecycle_inputs={"suspended_at": None, "archived_at": None, "x": None})
        # `null 域`（整个对象为 null）也是合法形态：校验放行，派生按「无输入」处理
        card = make_card()
        card["lifecycle_inputs"] = None
        card_mod.validate_card(card)
        self.assertEqual(lifecycle.derive(card), "active")

    def test_created_at_must_be_iso(self):
        with self.assertRaises(CardError):
            make_card(created_at="not-a-time")

    def test_card_bytes_roundtrip(self):
        card = make_card()
        payload = card_mod.card_bytes(card)
        import json

        self.assertEqual(json.loads(payload.decode("utf-8")), card)
        self.assertTrue(payload.endswith(b"\n"))


class CardFileTests(unittest.TestCase):
    """`load_card` 读 `<session>/files/session.json`。"""

    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session_root = Path(self.tmp.name) / "ses-20261130-demo"
        (self.session_root / "files").mkdir(parents=True)

    def _write(self, card: dict) -> None:
        (self.session_root / "files" / "session.json").write_bytes(card_mod.card_bytes(card))

    def test_load_card_reads_and_validates(self):
        card = make_card()
        self._write(card)
        loaded = card_mod.load_card(SessionRef("ses-20261130-demo", root_dir=self.session_root))
        self.assertEqual(loaded, card)

    def test_load_card_missing_file(self):
        with self.assertRaises(CardError):
            card_mod.load_card(SessionRef("ses-20261130-demo", root_dir=self.session_root))

    def test_load_card_rejects_tampered_card(self):
        card = make_card()
        card["status"] = "closed"
        (self.session_root / "files" / "session.json").write_text(
            __import__("json").dumps(card, ensure_ascii=False), encoding="utf-8"
        )
        with self.assertRaises(CardError):
            card_mod.load_card(SessionRef("ses-20261130-demo", root_dir=self.session_root))


class LifecycleDerivationTests(unittest.TestCase):
    """任务②：派生三态 + resume（无闭合判据）。"""

    def test_three_states(self):
        self.assertEqual(lifecycle.derive(make_card()), "active")
        suspended = lifecycle.with_suspended(make_card(), at="2026-11-30T02:00:00+00:00")
        self.assertEqual(lifecycle.derive(suspended), "suspended")
        archived = lifecycle.with_archived(make_card(), at="2026-11-30T03:00:00+00:00")
        self.assertEqual(lifecycle.derive(archived), "archived")
        self.assertEqual(sorted(lifecycle.LIFECYCLE_VALUES), ["active", "archived", "suspended"])

    def test_archived_wins_over_suspended(self):
        card = lifecycle.with_suspended(make_card(), at="2026-11-30T02:00:00+00:00")
        card = lifecycle.with_archived(card, at="2026-11-30T03:00:00+00:00")
        self.assertEqual(lifecycle.derive(card), "archived")

    def test_resume_clears_only_suspension(self):
        card = lifecycle.with_suspended(make_card(), at="2026-11-30T02:00:00+00:00")
        resumed = lifecycle.with_resumed(card)
        self.assertEqual(lifecycle.derive(resumed), "active")
        self.assertIsNone(resumed["lifecycle_inputs"]["suspended_at"])
        # 归档输入不受恢复影响
        archived = lifecycle.with_archived(card, at="2026-11-30T03:00:00+00:00")
        self.assertEqual(lifecycle.derive(lifecycle.with_resumed(archived)), "archived")

    def test_inputs_are_idempotent_and_input_only(self):
        first = lifecycle.with_suspended(make_card(), at="2026-11-30T02:00:00+00:00")
        again = lifecycle.with_suspended(first, at="2026-11-30T09:00:00+00:00")
        self.assertEqual(again["lifecycle_inputs"], first["lifecycle_inputs"])
        # 派生值不落卡：卡的键集合仍在白名单内（features 可选，默认不写）
        self.assertLessEqual(set(first), set(card_mod.CARD_KEYS))
        self.assertNotIn("lifecycle", first)

    def test_lifecycle_inputs_may_be_null_domain(self):
        card = make_card(lifecycle_inputs=None)
        self.assertEqual(lifecycle.derive(card), "active")
        self.assertEqual(
            lifecycle.with_suspended(card)["lifecycle_inputs"]["suspended_at"] is not None, True
        )


class ForbiddenVocabularyTests(unittest.TestCase):
    """红线 grep：session 包不写 kind/style/status 作为卡键（A17 退役 + 状态派生）。"""

    PACKAGE = Path(__file__).resolve().parents[1] / "src" / "study_arca" / "session"
    FORBIDDEN_KEY_RE = re.compile(r'["\'](kind|status|style)["\']\s*:')

    def test_session_package_never_uses_forbidden_keys(self):
        offenders = []
        for path in sorted(self.PACKAGE.rglob("*.py")):
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if self.FORBIDDEN_KEY_RE.search(line):
                    offenders.append(f"{path.name}:{lineno}: {line.strip()}")
        self.assertEqual(offenders, [], "session 包不得出现 kind/status/style 卡键")


if __name__ == "__main__":
    unittest.main()
