"""叙事元类实体（P2.5 任务①）：四级同构的卡引擎 + 实例化。

护栏：
- section/chapter/book 各自 Page 组（摘要 + 正文）+ 卡（schema/前缀/parts 落位）；
- 四级卡共用一份实现、四个类型常量（骨架最小集按级别区分）；
- 叙事级卡白名单**没有反向引用字段**（单向性是 schema 级事实）；
- session 骨架校验不放松（P2.2 闭合面不回退）；
- 卡受管写；手改被抓；`template_sha256` 钉住。
"""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from arca_wiki.adapters.filesystem import backend as wiki_backend

from study_arca import refs
from study_arca.entity import _substrate as entity_substrate
from study_arca.entity import card as entity_card
from study_arca.entity import kinds
from study_arca.entity.errors import CardError, NarrativeError, SessionError
from study_arca.narrative import card as narrative_card
from study_arca.narrative import instantiate as narrative_instantiate
from study_arca.session import card as session_card
from study_arca.session import registry as registry_mod
from study_arca.session import template as template_mod


class SharedCardEngineTests(unittest.TestCase):
    """一个通用实体卡实现 + 四个类型常量。"""

    def test_four_kind_constants(self):
        self.assertEqual(sorted(kinds.KINDS), ["book", "chapter", "section", "session"])
        self.assertEqual(
            [kind.id_prefix for kind in (kinds.SESSION, kinds.SECTION, kinds.CHAPTER, kinds.BOOK)],
            ["ses", "sec", "ch", "bk"],
        )
        self.assertEqual(
            [kind.card_schema for kind in kinds.KINDS.values()],
            [
                "arca.session/1",
                "arca.section/1",
                "arca.chapter/1",
                "arca.book/1",
            ],
        )

    def test_skeleton_min_set_differs_by_level(self):
        # P3.1R 元类收缩：session 与叙事级同构 = 摘要 + 正文（归档可选）
        self.assertEqual(
            kinds.SESSION.skeleton_parts,
            ("abstract", "body"),
        )
        for kind in kinds.NARRATIVE_KINDS:
            self.assertEqual(kind.skeleton_parts, ("abstract", "body"))

    def test_narrative_card_does_not_require_archive(self):
        card = entity_card.new_card(
            kinds.BOOK,
            entity_id="bk-20261130-demo",
            template_id="ntl-book",
            template_version="1",
            title="书",
            parts={
                "abstract": {"page_id": "page_a", "section": "abstract"},
                "body": {"page_id": "page_b", "section": None},
            },
            created_at="2026-11-30T00:00:00+00:00",
        )
        self.assertEqual(card["archive"], {"current": None, "versions": []})
        self.assertEqual(card["cites"], [])

    def test_narrative_card_requires_abstract_and_body(self):
        for missing in ("abstract", "body"):
            with self.subTest(missing=missing):
                parts = {
                    "abstract": {"page_id": "page_a", "section": "abstract"},
                    "body": {"page_id": "page_b", "section": None},
                }
                del parts[missing]
                with self.assertRaises(CardError) as caught:
                    entity_card.new_card(
                        kinds.SECTION,
                        entity_id="sec-20261130-demo",
                        template_id="ntl-section",
                        template_version="1",
                        title="节",
                        parts=parts,
                    )
                self.assertIn("骨架", str(caught.exception))

    def test_session_card_requires_abstract_and_body(self):
        # P3.1R 元类收缩后：abstract+body 即合法（旧三段不再必需）
        legal = session_card.new_card(
            session_id="ses-20261130-demo",
            template_id="stp-topic",
            template_version="1",
            title="会话",
            parts={
                "abstract": {"page_id": "page_a", "section": "abstract"},
                "body": {"page_id": "page_b", "section": None},
            },
        )
        self.assertEqual(set(legal["parts"]), {"abstract", "body"})
        with self.assertRaises(CardError) as caught:
            session_card.new_card(
                session_id="ses-20261130-demo",
                template_id="stp-topic",
                template_version="1",
                title="会话",
                parts={"abstract": {"page_id": "page_a", "section": "abstract"}},
            )
        self.assertIn("骨架", str(caught.exception))

    def test_narrative_card_has_no_reverse_reference_field(self):
        card = entity_card.new_card(
            kinds.SECTION,
            entity_id="sec-20261130-demo",
            template_id="ntl-section",
            template_version="1",
            title="节",
            parts={
                "abstract": {"page_id": "page_a", "section": "abstract"},
                "body": {"page_id": "page_b", "section": None},
            },
        )
        for forbidden in ("cited_by", "referenced_by", "backrefs"):
            with self.subTest(field=forbidden):
                tampered = copy.deepcopy(card)
                tampered[forbidden] = ["bk-20261130-x"]
                with self.assertRaises(CardError):
                    entity_card.validate_card(tampered, kinds.SECTION)
        # 反向：session 卡也没有 cites（跨级引用只在叙事级卡上）
        s_card = session_card.new_card(
            session_id="ses-20261130-demo",
            template_id="stl-demo",
            template_version="1",
            title="会话",
            parts={
                part: {"page_id": "page_x", "section": part}
                for part in ("abstract", "body", "body.goal", "body.progress", "body.conclusions")
            },
        )
        s_card["cites"] = []
        with self.assertRaises(CardError):
            session_card.validate_card(s_card)

    def test_entity_id_prefixes_are_symmetric(self):
        for kind, bad in (
            (kinds.SECTION, "ses-20261130-demo"),
            (kinds.CHAPTER, "sec-20261130-demo"),
            (kinds.BOOK, "ch-20261130-demo"),
        ):
            with self.subTest(kind=kind.name):
                with self.assertRaises(CardError):
                    entity_card.new_card(
                        kind,
                        entity_id=bad,
                        template_id="ntl-x",
                        template_version="1",
                        title="x",
                        parts={
                            "abstract": {"page_id": "page_a", "section": "abstract"},
                            "body": {"page_id": "page_b", "section": None},
                        },
                    )


class NarrativeInstantiateTests(NarrativeWorkspaceTest):
    def test_section_builds_page_tree_and_card(self):
        payload = self.new_entity("section", title="第一节", slug="one")
        self.assertEqual(payload["entity_id"], "sec-20261130-one")
        root = Path(payload["entity_ref"])
        self.assertEqual(root, self.project_root / "sec-20261130-one")
        self.assertTrue((root / "page.json").is_file())
        self.assertTrue((root / "index.md").is_file())
        self.assertTrue((root / "body" / "page.json").is_file())
        self.assertTrue((root / "files" / "section.json").is_file())
        body = (root / "index.md").read_text(encoding="utf-8")
        self.assertIn("## 摘要（待填）", body)
        card = json.loads((root / "files" / "section.json").read_text(encoding="utf-8"))
        self.assertEqual(card["schema"], "arca.section/1")
        self.assertEqual(card["entity_id"], "sec-20261130-one")
        self.assertEqual(sorted(card["parts"]), ["abstract", "body"])
        self.assertNotIn("parent", card)
        self.assertEqual(card["cites"], [])

    def test_chapter_and_book_share_the_same_shape(self):
        for kind, prefix in (("chapter", "ch"), ("book", "bk")):
            with self.subTest(kind=kind):
                payload = self.new_entity(kind, title=f"演示{kind}", slug="x")
                self.assertTrue(payload["entity_id"].startswith(f"{prefix}-20261130-"))
                root = Path(payload["entity_ref"])
                self.assertTrue((root / "files" / f"{kind}.json").is_file())
                self.assertTrue((root / "body" / "page.json").is_file())
                card = payload["card"]
                self.assertEqual(card["schema"], f"arca.{kind}/1")

    def test_template_kind_mismatch_is_rejected(self):
        with self.assertRaises(NarrativeError) as caught:
            narrative_instantiate.instantiate(
                self.project,
                kind="book",
                template_id="ntl-section",
                title="错级",
                slug="wrong",
            )
        self.assertIn("section", str(caught.exception))
        # 反向：stl- 模板不能建叙事级实体
        with self.assertRaises(NarrativeError):
            narrative_instantiate.instantiate(
                self.project,
                kind="section",
                template_id="stl-demo",
                title="错族",
                slug="wrong2",
            )

    def test_duplicate_slug_is_rejected(self):
        self.new_entity("section", title="重", slug="dup")
        with self.assertRaises(SessionError):
            self.new_entity("section", title="重", slug="dup")

    def test_template_sha256_is_pinned(self):
        receipt = self.registry().load("ntl-section")
        expected = hashlib.sha256(Path(receipt.path).read_bytes()).hexdigest()
        payload = self.new_entity("section", title="钉住", slug="pin")
        self.assertEqual(payload["template_sha256"], expected)
        self.assertEqual(payload["card"]["template_sha256"], expected)

    def test_card_managed_write_and_hand_edit_is_caught(self):
        payload = self.new_entity("section", title="受管", slug="managed")
        entity = self.entity_ref(payload)
        self.publish(entity)
        digest = hashlib.sha256(entity.card_path.read_bytes()).hexdigest()
        model, _paths = entity_substrate.load_model(self.project.space_ref)
        records = [
            record
            for record in model.files.values()
            if record.filename == "section.json"
        ]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].sha256, digest)
        loaded = wiki_backend.load_space(str(self.project.space_ref.root))
        self.assertEqual(tuple(loaded.errors), (), "受管写后 Space 不应有任何哈希错误")

        # 手改卡 → manifest sha 不匹配被抓
        card = json.loads(entity.card_path.read_text(encoding="utf-8"))
        card["title"] = "手改标题"
        entity.card_path.write_text(
            json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        loaded = wiki_backend.load_space(str(self.project.space_ref.root))
        self.assertIn("file_hash_mismatch", [item.code for item in loaded.errors])


class NarrativeTemplateSkeletonTests(NarrativeWorkspaceTest):
    def test_ntl_template_requires_abstract_and_body(self):
        for missing in ("abstract", "body"):
            with self.subTest(missing=missing):
                sections = [
                    item
                    for item in [
                        {"part": "abstract", "page_policy": "inline", "required": True},
                        {"part": "body", "page_policy": "own-page", "required": True},
                    ]
                    if item["part"] != missing
                ]
                with self.assertRaises(template_mod.TemplateError) as caught:
                    self.register_narrative(
                        "section",
                        data={
                            "schema": template_mod.TEMPLATE_SCHEMA,
                            "id": "ntl-bad",
                            "name": "缺骨架",
                            "description": "x",
                            "version": "1",
                            "entity_kind": "section",
                            "sections": sections,
                        },
                    )
                self.assertIn("骨架", str(caught.exception))

    def test_narrative_template_may_include_archive(self):
        data = {
            "schema": template_mod.TEMPLATE_SCHEMA,
            "id": "ntl-with-archive",
            "name": "带归档",
            "description": "x",
            "version": "1",
            "entity_kind": "chapter",
            "sections": [
                {"part": "abstract", "page_policy": "inline", "required": True},
                {"part": "body", "page_policy": "own-page", "required": True},
                {"part": "archive", "page_policy": "own-page"},
            ],
        }
        template = template_mod.parse_template(data)
        self.assertEqual(template.entity_kind, "chapter")
        self.assertIsNotNone(template.section("archive"))

    def test_template_prefix_must_match_family(self):
        bad_stl = {
            "schema": template_mod.TEMPLATE_SCHEMA,
            "id": "stl-narrative",
            "name": "x",
            "description": "x",
            "version": "1",
            "entity_kind": "section",
            "sections": [
                {"part": "abstract", "page_policy": "inline"},
                {"part": "body", "page_policy": "own-page"},
            ],
        }
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad_stl)
        bad_ntl = dict(bad_stl, id="ntl-session", entity_kind="session")
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(bad_ntl)


if __name__ == "__main__":
    unittest.main()
