"""P4.2 真实 fixture：杀菌剂 plan → 局部 apply（问题/定论）→ 实体树 + 两遍 no-op。

全量 apply 会把 report/deliverables/publish 近 900 MB 打进 preserved（P4.4 才做）；
本测试取真实 plan 的 ``cycle-question`` + ``cycle-answer`` 两组，验证真实记录
落成实体树、alias 与幂等，fixture 只读。
"""

from __future__ import annotations

import copy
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
_CACHE: dict[str, object] = {}


def _snapshot():
    if "snapshot" not in _CACHE:
        _CACHE["snapshot"] = scan(FIXTURES, project_ids=[PROJECT])
    return _CACHE["snapshot"]


def _full_plan():
    if "plan" not in _CACHE:
        _CACHE["plan"] = plan(_snapshot()).to_dict()
    return _CACHE["plan"]


def _space(root: Path, cache: Path):
    arca_ops.init_arca(root / "arca", name="real", cache_path=cache)
    arca_ops.create_space(root / "arca", name="research", cache_path=cache)
    return refs.resolve_space(str(root / "arca" / "research"))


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

        scoped = copy.deepcopy(_full_plan())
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
        scoped["coverage"] = {
            "records_total": 24,
            "records_covered": 24,
            "records_low_confidence": 0,
            "records_accounted": 24,
            "groups": len(scoped["groups"]),
            "preserved_trees": 0,
            "complete": True,
        }
        scoped["projects"][0]["records"] = 24
        scoped["projects"][0]["groups"] = len(scoped["groups"])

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


class RealFungicideFullPlanParentTests(unittest.TestCase):
    """P1-1/P2-7：真实全量分组（含 round/preserved/material/aggregate）→ apply。

    为避免测试写近 900 MB 原字节与 224 个材料，**保留全部组类型**、把非父链组
    记录截到 1-2 条；question/round/answer 全量，并把 question 组**故意排在
    round 组之前**——正是初审发现的真实记录序，用来强杀 P1-1 回归。
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.cache = cls.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(cls.cache)}, clear=False)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(cls.tmp.cleanup)
        plan_data = copy.deepcopy(_full_plan())
        plan_data["projects"] = [item for item in plan_data["projects"] if item["project_id"] == PROJECT]
        plan_data = _truncate_plan(plan_data)
        cls.space = _space(cls.root, cls.cache)
        cls.result = apply(plan_data, FIXTURES, cls.space, include_preserved=False)
        cls.report = cls.result.to_dict()
        cls.project = refs.resolve_project(cls.space.root / PROJECT)
        cls.plan_data = plan_data

    def test_report_valid_and_complete(self):
        self.assertEqual(validate_report(self.report), [])
        reconciliation = self.report["projects"][0]["reconciliation"]
        self.assertTrue(reconciliation["records_complete"])
        # 杀菌剂没有 dialect/outputs-legacy 文件，preserved 组记录为 0
        self.assertEqual(reconciliation["records_excluded_preserved"], 0)
        self.assertGreater(reconciliation["entities_created"], 20)

    def test_all_questions_have_correct_round_parent(self):
        questions = [
            item
            for group in self.plan_data["groups"]
            if group["category"] == "cycle-question"
            for item in group["per_record"]
        ]
        self.assertEqual(len(questions), 10)
        categories = [group["category"] for group in self.plan_data["groups"]]
        self.assertLess(categories.index("cycle-question"), categories.index("cycle-round"))
        for item in questions:
            question_id = resolve_legacy(
                self.project, "cycle", item["legacy_id"], kind="session"
            )
            round_id = resolve_legacy(
                self.project, "cycle", item["parent"]["legacy_id"], kind="session"
            )
            self.assertIsNotNone(question_id, item["legacy_id"])
            self.assertIsNotNone(round_id, item["parent"]["legacy_id"])
            card = card_mod.load_card(refs.resolve_entity(question_id, project=self.project))
            self.assertEqual(card["parent"]["session_id"], round_id, item["legacy_id"])

    def test_agreement_payload_real(self):
        entity_id = resolve_legacy(self.project, "cycle", "b-mvp-001", kind="session")
        entity = refs.resolve_entity(entity_id, project=self.project)
        page_id = card_mod.load_card(entity)["parts"]["body"]["page_id"]
        from study_arca.entity import page as page_mod

        text = page_mod.read_page_text(self.space, page_id)
        self.assertIn("验证专业研究反馈循环及可追溯呈现", text)
        self.assertIn("现有报告、结构库、来源记录及可复算的本地结构核对", text)
        self.assertIn("明确类别表与结构库的对应和缺项", text)
        self.assertIn("批准人：user", text)

    def test_discussion_payload_real(self):
        entity_id = resolve_legacy(self.project, "cycle", "d-mvp-001", kind="session")
        entity = refs.resolve_entity(entity_id, project=self.project)
        page_id = card_mod.load_card(entity)["parts"]["body"]["page_id"]
        from study_arca.entity import page as page_mod

        text = page_mod.read_page_text(self.space, page_id)
        self.assertIn("要求按簇展示主流骨架", text)
        self.assertIn("follow_up", text)


def _truncate_plan(plan_data: dict) -> dict:
    """保留全部组类型，截断非父链组；question/round/answer 全量。"""

    keep_full = {"cycle-question", "cycle-round", "cycle-answer"}
    cap = {"cycle-agreement": 1, "cycle-discussion": 1, "cycle-action": 1,
           "cycle-outcome": 1, "cycle-round-close": 1, "cycle-artifact": 1,
           "cycle-presentation": 1, "source": 1, "search-query": 1,
           "findings": 2, "outputs": 1, "dialect": 1, "project": 1}
    groups = []
    for group in plan_data["groups"]:
        if group["category"] not in keep_full:
            group["per_record"] = group["per_record"][: cap.get(group["category"], 1)]
        group["source"]["record_count"] = len(group["per_record"])
        group["source"]["records"] = group["source"]["records"][: len(group["per_record"])]
        group["target"]["count"] = len(group["per_record"])
        groups.append(group)
    # 强制真实记录序：question 先于 round；outcome 先于 action
    order = {"cycle-question": 0, "cycle-round": 1, "cycle-outcome": 2, "cycle-action": 3}
    groups.sort(key=lambda group: order.get(group["category"], 10))
    total = sum(group["source"]["record_count"] for group in groups)
    plan_data["groups"] = groups
    plan_data["coverage"] = {
        "records_total": total,
        "records_covered": total,
        "records_low_confidence": 0,
        "records_accounted": total,
        "groups": len(groups),
        "preserved_trees": 0,
        "complete": True,
    }
    plan_data["projects"][0]["records"] = total
    plan_data["projects"][0]["groups"] = len(groups)
    plan_data["preserved"] = []
    plan_data["low_confidence"] = []
    plan_data["degradations"] = []
    return plan_data


class MetaEngineProjectIdentityTests(unittest.TestCase):
    """P2-3：项目身份优先 v0 project.json id（MetaEngine 目录名 ≠ 真实 id）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.cache = cls.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(cls.cache)}, clear=False)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.space = _space(cls.root, cls.cache)
        cls.plan = {
            "schema": "sa.migration-plan/1",
            "generated_at": "2026-12-03T00:00:00+00:00",
            "source": {},
            "projects": [
                {
                    "project_id": "MetaEngine-checkpoint-report-20261103",
                    "project_json_id": "p-20261103-metaengine-checkpoint-report",
                    "title": "紫杉烷环境-代谢网络研究及分析工具栈",
                    "v0_git": {},
                    "groups": 0,
                    "records": 0,
                }
            ],
            "groups": [],
            "preserved": [],
            "low_confidence": [],
            "degradations": [],
            "coverage": {
                "records_total": 0,
                "records_covered": 0,
                "records_low_confidence": 0,
                "records_accounted": 0,
                "groups": 0,
                "preserved_trees": 0,
                "complete": True,
            },
        }
        cls.report = apply(cls.plan, FIXTURES, cls.space).to_dict()

    def test_project_id_matches_v0_json_id(self):
        project = self.report["projects"][0]
        self.assertEqual(project["project_id"], "p-20261103-metaengine-checkpoint-report")
        self.assertTrue((self.space.root / project["project_id"] / "record.json").is_file())
        project_ids = sorted(
            path.name for path in self.space.root.iterdir() if path.name.startswith("p-")
        )
        self.assertEqual(project_ids, ["p-20261103-metaengine-checkpoint-report"])

    def test_project_alias_resolves(self):
        project = refs.resolve_project(self.space.root / "p-20261103-metaengine-checkpoint-report")
        self.assertEqual(
            resolve_legacy(project, "project", "MetaEngine-checkpoint-report-20261103"),
            "p-20261103-metaengine-checkpoint-report",
        )
