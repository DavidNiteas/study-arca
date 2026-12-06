"""Behavioral tests for synthesis review, alignment and snapshots."""
import hashlib
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from study_arca.cli import main
from study_arca.project import ProjectError, new_project
from study_arca.synthesis import (
    apply_records,
    build_synthesis_report,
    create_snapshot,
    ledger_path,
    model_path,
    render_alignment_record,
    synthesis_status,
    validate_synthesis,
)
from study_arca.workspace import add_provided_input


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = new_project(
            "synthesis-cycle",
            "当前工作复盘",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        source = Path(self.tmp.name) / "narration.md"
        source.write_text("我负责推进接口评审。\n", encoding="utf-8")
        _, self.material = add_provided_input(
            self.project,
            source,
            role="work_record",
            authority="first_person",
            verification="self_reported",
        )
        model_file = model_path(self.project)
        model = json.loads(model_file.read_text(encoding="utf-8"))
        model["overview"] = "当前正在推进接口评审。"
        model["items"] = [{
            "id": "w-0001",
            "title": "接口评审",
            "goal": "确认接口范围",
            "status": "active",
            "progress": [],
            "outcomes": [],
            "blockers": [],
            "next_steps": [],
            "materials": [self.material["id"]],
        }]
        model_file.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")

    def _round_records(self):
        material_id = self.material["id"]
        return [
            {
                "id": "r-0001",
                "type": "round",
                "goal": "建立当前工作理解",
                "topic": "work-review",
                "topic_title": "当前工作复盘",
                "related_work_items": ["w-0001"],
            },
            {
                "id": "s-0001",
                "type": "review",
                "round": "r-0001",
                "summary": "用户正在推进接口评审。",
                "changes": ["w-0001"],
                "gaps": ["评审是否完成尚未说明"],
                "materials": [material_id],
            },
            {
                "id": "q-0001",
                "type": "question",
                "round": "r-0001",
                "text": "接口评审是否已经完成？",
                "priority": "high",
                "why": "决定当前工作状态",
            },
            {
                "id": "a-0001",
                "type": "answer",
                "round": "r-0001",
                "question": "q-0001",
                "status": "answered",
                "summary": "尚未完成。",
                "materials": [material_id],
            },
            {
                "id": "c-0001",
                "type": "correction",
                "round": "r-0001",
                "target": "w-0001",
                "summary": "状态从待确认改为进行中。",
                "materials": [material_id],
            },
            {
                "id": "g-0001",
                "type": "alignment",
                "round": "r-0001",
                "summary": "双方确认接口评审仍在进行。",
                "narrative": "用户确认接口评审仍在进行，接口范围已经明确，预计完成时间尚未提供。",
                "items": [
                    {
                        "id": "ai-0001",
                        "statement": "接口范围已经明确",
                        "status": "confirmed",
                        "materials": [material_id],
                        "related_work_items": ["w-0001"],
                    },
                    {
                        "id": "ai-0002",
                        "statement": "预计完成时间",
                        "status": "unknown",
                        "materials": [],
                        "related_work_items": ["w-0001"],
                    },
                ],
                "next_steps": ["补充排期"],
            },
        ]

    def _design_round_records(self, *, supersede=False):
        material_id = self.material["id"]
        artifact_file = self.project / "synthesis/designs/atlas-contract.md"
        artifact_file.parent.mkdir(parents=True, exist_ok=True)
        artifact_file.write_text(
            "# Atlas contract\n\nAccepted design.\n",
            encoding="utf-8",
        )
        artifact_sha = hashlib.sha256(artifact_file.read_bytes()).hexdigest()
        records = [
            {
                "id": "r-0001",
                "type": "round",
                "process": "design",
                "goal": "设计测绘图契约",
                "topic": "atlas-design",
                "topic_title": "测绘图设计",
                "related_work_items": ["w-0001"],
            },
            {
                "id": "ap-0001",
                "type": "advisory_panel",
                "round": "r-0001",
                "question": "实体和观测证据是否应分离？",
                "mandate": "从数据模型和可解释性两个视角评估",
                "mode": "heterogeneous",
                "status": "completed",
                "convened_by": "assistant_researcher",
                "members": [
                    {
                        "advisor_id": "adv-model",
                        "role": "research_advisor",
                        "mandate": "数据模型",
                        "summary": "应分离身份与观测。",
                        "uncertainties": ["聚合规则待定"],
                    },
                    {
                        "advisor_id": "adv-audit",
                        "role": "research_advisor",
                        "mandate": "证据审计",
                        "summary": "分离可保留来源链。",
                        "uncertainties": [],
                    },
                ],
                "synthesis": "两种视角均支持身份与观测分离。",
                "unresolved_disagreements": [],
                "materials": [material_id],
            },
            {
                "id": "sp-0001",
                "type": "specialist_task",
                "round": "r-0001",
                "task": "整理对象模型草案",
                "requested_by": "assistant_researcher",
                "executed_by": "research_specialist",
                "status": "completed",
                "scope": ["整理实体", "整理观测证据"],
                "summary": "形成两个对象层的草案。",
                "limitations": ["尚未定义聚合规则"],
                "unresolved": ["丰度聚合"],
                "outputs": [{
                    "path": "synthesis/designs/atlas-contract.md",
                    "sha256": artifact_sha,
                }],
                "materials": [material_id],
            },
            {
                "id": "dp-0001",
                "type": "design_proposal",
                "round": "r-0001",
                "proposed_by": "assistant_researcher",
                "panel": "ap-0001",
                "title": "身份—观测双层模型",
                "problem": "未知物与样本观测不能混为同一节点。",
                "constraints": ["保留原始观测", "支持暗物质"],
                "options": [
                    {
                        "id": "layered",
                        "summary": "实体与观测分层",
                        "tradeoffs": ["模型更复杂"],
                    },
                    {
                        "id": "flat",
                        "summary": "单一节点",
                        "tradeoffs": ["难以跨样本聚合"],
                    },
                ],
                "recommendation": "采用分层模型。",
                "risks": ["聚合规则尚未确定"],
                "tbd": ["样本丰度聚合"],
                "related_work_items": ["w-0001"],
                "materials": [material_id],
            },
            {
                "id": "da-0001",
                "type": "design_artifact",
                "round": "r-0001",
                "proposal": "dp-0001",
                "created_by": "assistant_researcher",
                "kind": "model",
                "title": "对象模型契约",
                "summary": "定义实体与观测证据两个层次。",
                "path": "synthesis/designs/atlas-contract.md",
                "sha256": artifact_sha,
                "materials": [material_id],
            },
            {
                "id": "dd-0001",
                "type": "design_decision",
                "round": "r-0001",
                "proposal": "dp-0001",
                "outcome": "accepted",
                "decided_by": "principal",
                "selected_options": ["layered"],
                "rationale": "满足可追溯和暗物质建模需求。",
                "conditions": ["聚合规则在后续轮次补齐"],
                "materials": [material_id],
            },
        ]
        if supersede:
            records.extend([
                {
                    "id": "dp-0002",
                    "type": "design_proposal",
                    "round": "r-0001",
                    "proposed_by": "assistant_researcher",
                    "title": "对象模型第二版",
                    "problem": "补齐暗物质生命周期。",
                    "constraints": ["兼容第一版"],
                    "options": [{"id": "v2", "summary": "增加生命周期字段"}],
                    "recommendation": "采用第二版。",
                    "risks": [],
                    "tbd": [],
                    "related_work_items": ["w-0001"],
                    "materials": [material_id],
                },
                {
                    "id": "dd-0002",
                    "type": "design_decision",
                    "round": "r-0001",
                    "proposal": "dp-0002",
                    "outcome": "accepted",
                    "decided_by": "principal",
                    "selected_options": ["v2"],
                    "rationale": "第二版覆盖暗物质生命周期。",
                    "supersedes": ["dp-0001"],
                    "materials": [material_id],
                },
            ])
        records.append({
            "id": "g-0001",
            "type": "alignment",
            "round": "r-0001",
            "summary": "对象模型已经设计并对齐。",
            "narrative": "采用身份—观测分层模型，并保留聚合规则 TBD。",
            "items": [{
                "id": "ai-0001",
                "statement": "采用身份—观测分层模型",
                "status": "accepted",
                "materials": [material_id],
                "related_work_items": ["w-0001"],
            }],
            "next_steps": ["补齐聚合规则"],
        })
        return records

    def test_review_alignment_snapshot_and_snapshot_bound_render(self):
        self.assertEqual(apply_records(self.project, self._round_records()), 6)
        self.assertFalse(validate_synthesis(self.project))
        status = synthesis_status(self.project)
        self.assertEqual(status["rounds"][0]["status"], "closed")
        self.assertEqual(status["rounds"][0]["topic"], "work-review")
        self.assertEqual(status["rounds"][0]["questions"][0]["answer"], "answered")
        output = StringIO()
        with redirect_stdout(output):
            exit_code = main(["synthesis", "status", str(self.project), "--json"])
        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(output.getvalue())["rounds"][0]["status"], "closed")

        snapshot_file = create_snapshot(
            self.project,
            "snap-0001",
            "第一轮对齐",
            "r-0001",
        )
        self.assertTrue(snapshot_file.is_file())
        snapshot_data = json.loads(snapshot_file.read_text(encoding="utf-8"))
        self.assertEqual(snapshot_data["topic"], "work-review")
        self.assertEqual(snapshot_data["topic_title"], "当前工作复盘")
        self.assertFalse(validate_synthesis(self.project))
        apply_records(self.project, {
            "id": "d-0001",
            "type": "decision",
            "round": "r-0001",
            "actor": "user",
            "decision": "drill_down",
            "rationale": "展开当前工作中的接口设计主题",
            "target_topic": "interface-design",
            "target_title": "接口设计",
            "materials": [self.material["id"]],
        })
        apply_records(self.project, {
            "id": "r-0002",
            "type": "round",
            "topic": "interface-design",
            "topic_title": "接口设计",
            "related_work_items": ["w-0001"],
            "parent_topic": "work-review",
            "parent_snapshot": "snap-0001",
            "goal": "展开接口设计的具体方案",
        })
        status = synthesis_status(self.project)
        self.assertEqual(status["rounds"][0]["decision"], "drill_down")
        self.assertEqual(status["rounds"][0]["children"], ["r-0002"])
        self.assertEqual(status["rounds"][1]["parent_snapshot"], "snap-0001")
        ledger = json.loads(ledger_path(self.project).read_text(encoding="utf-8"))
        snapshot_record = next(record for record in ledger["records"] if record["type"] == "snapshot")
        self.assertEqual(snapshot_record["round"], "r-0001")

        model_file = model_path(self.project)
        changed = json.loads(model_file.read_text(encoding="utf-8"))
        changed["overview"] = "这是快照之后的新工作态。"
        model_file.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")

        outputs = build_synthesis_report(self.project, snapshot_id="snap-0001")
        rendered = outputs["html"].read_text(encoding="utf-8")
        self.assertIn("当前正在推进接口评审。", rendered)
        self.assertNotIn("这是快照之后的新工作态。", rendered)
        document = json.loads(outputs["document"].read_text(encoding="utf-8"))
        self.assertEqual(document["snapshot"], "snap-0001")
        self.assertEqual(
            document["generated_from"],
            "synthesis/snapshots/snap-0001/snapshot.json",
        )

        output_file = render_alignment_record(self.project, "r-0001")
        rendered_alignment = output_file.read_text(encoding="utf-8")
        self.assertIn("# Alignment r-0001 · 当前工作复盘", rendered_alignment)
        self.assertIn("接口范围已经明确", rendered_alignment)
        self.assertIn("已确认", rendered_alignment)
        self.assertIn("展开下层主题", rendered_alignment)
        self.assertIn("`interface-design`", rendered_alignment)
        self.assertIn("../snapshots/snap-0001/snapshot.json", rendered_alignment)

    def test_alignment_requires_every_question_to_be_answered(self):
        records = self._round_records()
        records = [record for record in records if record["type"] != "answer"]
        with self.assertRaisesRegex(ProjectError, "仍有问题未回答"):
            apply_records(self.project, records)
        ledger = json.loads(ledger_path(self.project).read_text(encoding="utf-8"))
        self.assertEqual(ledger["records"], [])

    def test_snapshot_rejects_model_drift_after_alignment(self):
        apply_records(self.project, self._round_records())
        model_file = model_path(self.project)
        model = json.loads(model_file.read_text(encoding="utf-8"))
        model["overview"] = "对齐后又修改了模型。"
        model_file.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ProjectError, "对齐后已变化"):
            create_snapshot(self.project, "snap-0001", "失效快照", "r-0001")

    def test_child_round_requires_user_decision(self):
        apply_records(self.project, self._round_records())
        create_snapshot(self.project, "snap-0001", "第一轮对齐", "r-0001")
        with self.assertRaisesRegex(ProjectError, "父轮次缺少首席研究员循环出口决定"):
            apply_records(self.project, {
                "id": "r-0002",
                "type": "round",
                "topic": "interface-design",
                "topic_title": "接口设计",
                "related_work_items": ["w-0001"],
                "parent_topic": "work-review",
                "parent_snapshot": "snap-0001",
                "goal": "展开接口设计",
            })

    def test_closed_round_rejects_new_events(self):
        apply_records(self.project, self._round_records())
        with self.assertRaisesRegex(ProjectError, "已关闭轮次"):
            apply_records(self.project, {
                "id": "c-0002",
                "type": "correction",
                "round": "r-0001",
                "target": "w-0001",
                "summary": "关闭后的修正",
            })

    def test_legacy_alignment_can_still_be_rendered(self):
        records = self._round_records()
        alignment = records[-1]
        alignment.pop("narrative")
        alignment.pop("items")
        alignment["confirmed"] = ["接口范围已经明确"]
        alignment["disputed"] = []
        alignment["unknown"] = ["预计完成时间"]
        apply_records(self.project, records)
        output = render_alignment_record(self.project, "r-0001")
        rendered = output.read_text(encoding="utf-8")
        self.assertIn("接口范围已经明确", rendered)
        self.assertIn("预计完成时间", rendered)

    def test_design_round_snapshot_and_rendering(self):
        records = self._design_round_records()
        self.assertEqual(apply_records(self.project, records), len(records))
        self.assertFalse(validate_synthesis(self.project))
        status = synthesis_status(self.project)
        self.assertEqual(status["rounds"][0]["process"], "design")
        self.assertEqual(status["rounds"][0]["design_proposals"], 1)
        self.assertEqual(status["rounds"][0]["design_decisions"], 1)
        self.assertEqual(status["rounds"][0]["advisory_panels"], 1)
        self.assertEqual(status["rounds"][0]["specialist_tasks"], 1)
        self.assertEqual(
            status["design_baseline"]["proposals"][0]["effective_status"],
            "accepted",
        )

        snapshot_file = create_snapshot(
            self.project,
            "snap-design",
            "对象模型设计",
            "r-0001",
        )
        snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["baseline_kind"], "design")
        proposals = snapshot["design_baseline"]["proposals"]
        self.assertEqual(proposals[0]["effective_status"], "accepted")
        self.assertEqual(proposals[0]["decision"]["outcome"], "accepted")
        self.assertEqual(proposals[0]["artifacts"][0]["title"], "对象模型契约")

        outputs = build_synthesis_report(self.project, snapshot_id="snap-design")
        markdown = outputs["markdown"].read_text(encoding="utf-8")
        html = outputs["html"].read_text(encoding="utf-8")
        self.assertIn("设计基线", markdown)
        self.assertIn("身份—观测双层模型", markdown)
        self.assertIn("设计基线", html)

        rendered = render_alignment_record(self.project, "r-0001").read_text(encoding="utf-8")
        self.assertIn("设计记录", rendered)
        self.assertIn("身份—观测双层模型", rendered)
        self.assertIn("研究顾问委员会", rendered)
        self.assertIn("研究专员任务", rendered)
        self.assertIn("已接受设计", rendered)

    def test_mixed_round_requires_both_tracks_and_freezes_mixed_baseline(self):
        review = dict(self._round_records()[1])
        review["round"] = "r-0001"
        all_records = self._design_round_records()
        alignment = next(record for record in all_records if record["type"] == "alignment")
        design_records = [
            record for record in all_records
            if record["type"] not in {"alignment"}
        ]
        design_records[0]["process"] = "mixed"
        records = [design_records[0], review, *design_records[1:], alignment]
        apply_records(self.project, records)
        snapshot_file = create_snapshot(
            self.project,
            "snap-mixed",
            "混合基线",
            "r-0001",
        )
        snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["baseline_kind"], "mixed")

    def test_superseded_design_remains_traceable(self):
        apply_records(self.project, self._design_round_records(supersede=True))
        snapshot_file = create_snapshot(
            self.project,
            "snap-supersede",
            "替代设计",
            "r-0001",
        )
        snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
        proposals = {
            proposal["id"]: proposal
            for proposal in snapshot["design_baseline"]["proposals"]
        }
        self.assertEqual(proposals["dp-0001"]["effective_status"], "superseded")
        self.assertEqual(proposals["dp-0002"]["effective_status"], "accepted")
        self.assertEqual(
            proposals["dp-0001"]["decision"]["rationale"],
            "满足可追溯和暗物质建模需求。",
        )

    def test_design_round_rejects_non_principal_decision(self):
        records = self._design_round_records()
        decision = next(record for record in records if record["type"] == "design_decision")
        decision["decided_by"] = "assistant_researcher"
        with self.assertRaisesRegex(ProjectError, "decided_by 必须是 principal"):
            apply_records(self.project, records)

    def test_design_decision_requires_valid_selected_option(self):
        records = self._design_round_records()
        decision = next(record for record in records if record["type"] == "design_decision")
        decision["selected_options"] = ["missing-option"]
        with self.assertRaisesRegex(ProjectError, "selected_options 引用了提案中不存在的选项"):
            apply_records(self.project, records)

    def test_design_round_requires_design_record_before_alignment(self):
        records = [
            {
                "id": "r-0001",
                "type": "round",
                "process": "design",
                "goal": "只有虚空设计",
                "topic": "empty-design",
                "topic_title": "空设计",
                "related_work_items": ["w-0001"],
            },
            {
                "id": "g-0001",
                "type": "alignment",
                "round": "r-0001",
                "summary": "没有设计记录",
                "narrative": "不应通过。",
                "items": [{
                    "id": "ai-0001",
                    "statement": "无设计",
                    "status": "unknown",
                }],
            },
        ]
        with self.assertRaisesRegex(ProjectError, "至少需要一条设计记录"):
            apply_records(self.project, records)

    def test_review_round_rejects_design_records(self):
        records = self._design_round_records()
        records[0]["process"] = "review"
        review = dict(self._round_records()[1])
        records.insert(1, review)
        with self.assertRaisesRegex(ProjectError, "review 轮次不能包含设计记录"):
            apply_records(self.project, records)

    def test_advisory_panel_requires_two_independent_advisors(self):
        records = self._design_round_records()
        panel = next(record for record in records if record["type"] == "advisory_panel")
        panel["members"] = panel["members"][:1]
        with self.assertRaisesRegex(ProjectError, "至少需要两个独立研究顾问"):
            apply_records(self.project, records)

    def test_design_artifact_hash_is_checked(self):
        records = self._design_round_records()
        artifact = next(record for record in records if record["type"] == "design_artifact")
        artifact["sha256"] = "0" * 64
        with self.assertRaisesRegex(ProjectError, "sha256 与文件不一致"):
            apply_records(self.project, records)

    def test_explicit_knowledge_baseline_rejects_design_records(self):
        apply_records(self.project, self._design_round_records())
        with self.assertRaisesRegex(ProjectError, "knowledge baseline 不能"):
            create_snapshot(
                self.project,
                "snap-wrong-kind",
                "错误基线",
                "r-0001",
                baseline_kind="knowledge",
            )

    def test_model_content_can_declare_nature_role_and_lifecycle(self):
        model_file = model_path(self.project)
        model = json.loads(model_file.read_text(encoding="utf-8"))
        model["items"][0]["progress"].append({
            "text": "候选设计已经提出。",
            "layer": "inference",
            "nature": "proposal",
            "actor_role": "assistant_researcher",
            "lifecycle": "proposed",
            "materials": [self.material["id"]],
        })
        model_file.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        self.assertFalse(validate_synthesis(self.project))
        model["items"][0]["progress"][0]["nature"] = "not-a-kind"
        model_file.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(
            any("nature 非法" in error for error in validate_synthesis(self.project))
        )

    def test_mixed_round_requires_review_record(self):
        records = self._design_round_records()
        records[0]["process"] = "mixed"
        with self.assertRaisesRegex(ProjectError, "mixed 轮次至少需要一条复盘记录"):
            apply_records(self.project, records)

    def test_cli_applies_alignment_snapshot_and_build(self):
        records_file = Path(self.tmp.name) / "records.json"
        records_file.write_text(
            json.dumps(self._round_records(), ensure_ascii=False),
            encoding="utf-8",
        )
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(main(["synthesis", "apply", str(self.project), "--file", str(records_file)]), 0)
            self.assertEqual(
                main([
                    "synthesis", "snapshot", str(self.project),
                    "--round", "r-0001",
                    "--id", "snap-cli",
                    "--label", "CLI 对齐快照",
                ]),
                0,
            )
            self.assertEqual(
                main(["synthesis", "build", str(self.project), "--snapshot", "snap-cli"]),
                0,
            )
            self.assertEqual(
                main([
                    "synthesis", "decision", str(self.project),
                    "--round", "r-0001",
                    "--id", "d-cli",
                    "--decision", "exit",
                    "--rationale", "当前故事已经完成对齐",
                    "--material", self.material["id"],
                ]),
                0,
            )
        self.assertIn("已追加 6 条记录", stdout.getvalue())
        self.assertIn("已登记 r-0001 的循环决定：exit", stdout.getvalue())
        self.assertTrue((self.project / "report/index.html").is_file())

    def test_cli_freezes_design_baseline(self):
        records_file = Path(self.tmp.name) / "design-records.json"
        records_file.write_text(
            json.dumps(self._design_round_records(), ensure_ascii=False),
            encoding="utf-8",
        )
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(
                main(["synthesis", "apply", str(self.project), "--file", str(records_file)]),
                0,
            )
            self.assertEqual(
                main([
                    "synthesis", "snapshot", str(self.project),
                    "--round", "r-0001",
                    "--id", "snap-design-cli",
                    "--label", "设计基线",
                    "--baseline", "design",
                ]),
                0,
            )
        self.assertIn("snap-design-cli", stdout.getvalue())
        snapshot = json.loads(
            (self.project / "synthesis/snapshots/snap-design-cli/snapshot.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(snapshot["baseline_kind"], "design")


if __name__ == "__main__":
    unittest.main()
