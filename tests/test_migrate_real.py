"""P4.2 真实 fixture：杀菌剂 plan → 局部 apply（问题/定论）→ 实体树 + 两遍 no-op。

全量 apply 会把 report/deliverables/publish 近 900 MB 打进 preserved（P4.4 才做）；
本测试取真实 plan 的 ``cycle-question`` + ``cycle-answer`` 两组，验证真实记录
落成实体树、alias 与幂等，fixture 只读。
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from study_arca import arca as arca_ops, refs
from study_arca.entity import card as card_mod
from study_arca.migrate.alias import resolve_legacy
from study_arca.migrate.apply import apply
from study_arca.migrate.plan import plan
from study_arca.migrate.report import validate_report
from study_arca.migrate.v0 import scan

DEV_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = DEV_ROOT / "_fixtures"
PROJECT = "p-20261020-ag-fungicide"


class RealFungicideScopedApplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.cache = cls.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(cls.cache)}, clear=False)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(cls.tmp.cleanup)

        snapshot = scan(FIXTURES, project_ids=[PROJECT])
        scoped = plan(snapshot).to_dict()
        scoped["projects"] = [item for item in scoped["projects"] if item["project_id"] == PROJECT]
        scoped["groups"] = [
            group
            for group in scoped["groups"]
            if group["project_id"] == PROJECT
            and group["category"] in ("cycle-question", "cycle-answer")
        ]
        scoped["preserved"] = []
        scoped["low_confidence"] = []
        scoped["degradations"] = []

        arca_ops.init_arca(cls.root / "arca", name="real", cache_path=cls.cache)
        arca_ops.create_space(cls.root / "arca", name="research", cache_path=cls.cache)
        cls.space = refs.resolve_space(str(cls.root / "arca" / "research"))
        cls.result = apply(scoped, FIXTURES, cls.space)
        cls.report = cls.result.to_dict()
        cls.second = apply(scoped, FIXTURES, cls.space).to_dict()
        cls.project = refs.resolve_project(cls.space.root / PROJECT)

    def test_report_valid(self):
        self.assertEqual(validate_report(self.report), [])

    def test_ten_question_sessions_created(self):
        entities = self.report["projects"][0]["entities"]
        self.assertEqual(len(entities), 10)
        self.assertEqual(
            len({item["entity_id"] for item in entities}), 10
        )
        self.assertTrue(all(item["entity_id"].startswith("ses-") for item in entities))

    def test_fourteen_answers_appended(self):
        appends = self.report["projects"][0]["appends"]
        self.assertEqual(len(appends), 14)
        self.assertTrue(all(item["target"].startswith("ses-") for item in appends))

    def test_alias_registered_for_real_ids(self):
        self.assertIsNotNone(resolve_legacy(self.project, "cycle", "q-mvp-coverage"))
        self.assertIsNotNone(resolve_legacy(self.project, "cycle", "ans-mvp-coverage"))
        self.assertEqual(
            resolve_legacy(self.project, "cycle", "ans-mvp-coverage"),
            resolve_legacy(self.project, "cycle", "q-mvp-coverage"),
        )

    def test_entity_tree_on_disk(self):
        session_dirs = list(refs.iter_session_dirs(self.project.root))
        self.assertEqual(len(session_dirs), 10)
        for directory in session_dirs:
            self.assertTrue((directory / "files" / "session.json").is_file())

    def test_answer_text_lands_in_question_body(self):
        entity = refs.resolve_entity(
            resolve_legacy(self.project, "cycle", "q-mvp-coverage"),
            project=self.project,
        )
        card = card_mod.load_card(entity)
        page_id = card["parts"]["body"]["page_id"]
        from study_arca.entity import page as page_mod

        text = page_mod.read_page_text(self.project.space_ref, page_id)
        self.assertIn("<!-- legacy:cycle:ans-mvp-coverage -->", text)
        self.assertIn("既有报告十八组", text)

    def test_second_pass_noop(self):
        self.assertEqual(self.second["totals"]["entities_created"], 0)
        self.assertEqual(
            sum(1 for item in self.second["projects"][0]["appends"] if item["created"]), 0
        )
        self.assertEqual(self.second["totals"]["aliases"], self.report["totals"]["aliases"])
