"""跨级引用（P2.5 任务③）：book→chapter→section→session **单向**。

护栏：
- book 卡 cites 含 section + session → 校验过（存在性检查通过）；
- 指向不存在的实体 → 拒；
- 单向性：下级卡（session/section）的 schema 白名单里**没有**反向引用字段；
- 只能指向下级（book 不可被引）；
- 条目字段白名单。
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.entity import card as entity_card
from study_arca.entity import kinds
from study_arca.entity.errors import CardError, NarrativeError, SessionError


def _parts() -> dict:
    return {
        "abstract": {"page_id": "page_a", "section": "abstract"},
        "body": {"page_id": "page_b", "section": None},
    }


class CrossLevelCitationTests(NarrativeWorkspaceTest):
    def test_book_cites_section_and_session(self):
        session = self.new_session(title="被引会话", slug="cited")
        section = self.new_entity("section", title="被引节", slug="cited")
        book = self.new_entity(
            "book",
            title="引用书",
            slug="ref",
            cites=[
                {"kind": "session", "id": session["session_id"], "note": "结论来源"},
                {"kind": "section", "id": section["entity_id"]},
            ],
        )
        card = book["card"]
        self.assertEqual(
            [entry["kind"] for entry in card["cites"]], ["session", "section"]
        )
        shown = self.show(self.entity_ref(book))
        self.assertEqual(shown["cites_issues"], [])
        self.assertEqual(len(shown["cites"]), 2)

    def test_missing_target_is_rejected_at_creation(self):
        with self.assertRaises(NarrativeError) as caught:
            self.new_entity(
                "book",
                title="坏引",
                slug="bad",
                cites=[{"kind": "session", "id": "ses-20261131-ghost"}],
            )
        self.assertIn("不存在", str(caught.exception))
        # 拒绝发生在落盘之前：没有残留目录
        self.assertEqual(
            list(self.project_root.glob("bk-20261130-bad")), []
        )

    def test_cite_cannot_point_upward(self):
        with self.assertRaises(CardError) as caught:
            entity_card.new_card(
                kinds.SECTION,
                entity_id="sec-20261130-x",
                template_id="ntl-section",
                template_version="1",
                title="x",
                parts=_parts(),
                cites=[{"kind": "book", "id": "bk-20261130-x"}],
            )
        self.assertIn("单向", str(caught.exception))

    def test_cite_entry_whitelist(self):
        with self.assertRaises(CardError) as caught:
            entity_card.new_card(
                kinds.BOOK,
                entity_id="bk-20261130-x",
                template_id="ntl-book",
                template_version="1",
                title="x",
                parts=_parts(),
                cites=[
                    {
                        "kind": "session",
                        "id": "ses-20261130-x",
                        "cited_by": "bk-20261130-y",
                    }
                ],
            )
        self.assertIn("未知字段", str(caught.exception))

    def test_unidirectionality_is_schema_level(self):
        # 下级卡（session）没有 cites / cited_by 任何一个字段
        session_id = self.new_session(title="下级", slug="lower")["session_id"]
        session_card = entity_card.load_card(
            refs.SessionRef(session_id, self.project, self.project_root / session_id)
        )
        self.assertNotIn("cites", session_card)
        tampered = copy.deepcopy(session_card)
        tampered["cited_by"] = [{"kind": "book", "id": "bk-20261130-x"}]
        with self.assertRaises(CardError):
            entity_card.validate_card(tampered, kinds.SESSION)
        # 叙事级下级卡同样没有反向字段
        section = self.entity_ref(self.new_entity("section", title="下级节", slug="low"))
        section_card = json.loads(section.card_path.read_text(encoding="utf-8"))
        self.assertNotIn("cited_by", section_card)
        self.assertIn("cites", section_card, "引用只写本级卡（cites 是出边，不是入边）")

    def test_cites_are_visible_on_show_without_breaking_lower_card(self):
        section = self.new_entity("section", title="普通", slug="plain")
        book = self.new_entity(
            "book",
            title="上层",
            slug="upper",
            cites=[{"kind": "section", "id": section["entity_id"]}],
        )
        # 下级实体本身不变（不知道被引用；没有反向字段写回）
        lower = json.loads(Path(section["entity_ref"], "__files__", "section.json").read_text(encoding="utf-8"))
        self.assertEqual(lower["cites"], [])
        self.assertNotIn("cited_by", lower)
        self.assertEqual(len(book["card"]["cites"]), 1)


class CiteRankTests(NarrativeWorkspaceTest):
    """P2-1 终修：严格向下链（section→{session}、chapter→{section,session}、
    book→{chapter,section,session}）；同级/向上/被引一律拒。"""

    def test_section_cites_chapter_is_rejected(self):
        chapter = self.new_entity("chapter", title="章", slug="chap")
        with self.assertRaises(SessionError) as caught:
            self.new_entity(
                "section",
                title="向上引",
                slug="up",
                cites=[{"kind": "chapter", "id": chapter["entity_id"]}],
            )
        self.assertIn("chapter", str(caught.exception))
        self.assertEqual(list(self.project_root.glob("sec-20261130-up")), [], "拒绝前不得落盘")

    def test_section_cites_section_is_rejected(self):
        other = self.new_entity("section", title="他节", slug="other")
        with self.assertRaises(SessionError) as caught:
            self.new_entity(
                "section",
                title="同级引",
                slug="peer",
                cites=[{"kind": "section", "id": other["entity_id"]}],
            )
        self.assertIn("严格单向", str(caught.exception))

    def test_chapter_cites_chapter_is_rejected(self):
        other = self.new_entity("chapter", title="他章", slug="och")
        with self.assertRaises(SessionError):
            self.new_entity(
                "chapter",
                title="同级章",
                slug="pch",
                cites=[{"kind": "chapter", "id": other["entity_id"]}],
            )

    def test_chapter_cites_section_is_accepted(self):
        section = self.new_entity("section", title="下级节", slug="low")
        chapter = self.new_entity(
            "chapter",
            title="正常章",
            slug="ok",
            cites=[{"kind": "section", "id": section["entity_id"]}],
        )
        self.assertEqual(chapter["card"]["cites"][0]["kind"], "section")
        self.assertEqual(self.show(self.entity_ref(chapter))["cites_issues"], [])

    def test_book_cites_full_downward_chain(self):
        session = self.new_session(title="底会话", slug="chain")
        section = self.new_entity("section", title="中节", slug="chain")
        chapter = self.new_entity("chapter", title="上章", slug="chain")
        book = self.new_entity(
            "book",
            title="全书",
            slug="chain",
            cites=[
                {"kind": "chapter", "id": chapter["entity_id"]},
                {"kind": "section", "id": section["entity_id"]},
                {"kind": "session", "id": session["session_id"]},
            ],
        )
        self.assertEqual(
            [entry["kind"] for entry in book["card"]["cites"]],
            ["chapter", "section", "session"],
        )
        self.assertEqual(self.show(self.entity_ref(book))["cites_issues"], [])


if __name__ == "__main__":
    unittest.main()
