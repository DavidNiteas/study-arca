"""P4.2 apply：方案落盘、alias、幂等、断点续做、材料/preserved/载荷/报告。"""

from __future__ import annotations

import copy
import io
import json
import os
import tempfile
import unittest
import zipfile
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from study_arca import arca as arca_ops, refs
from study_arca.entity import _substrate as entity_substrate
from study_arca.entity import card as card_mod
from study_arca.entity import page as page_mod
from study_arca.migrate.alias import AliasTable, resolve_legacy
from study_arca.migrate.apply import ApplyError, apply
from study_arca.migrate.plan import plan
from study_arca.migrate.report import REPORT_SCHEMA, validate_report
from study_arca.migrate.v0 import scan

V0_ID = "p-20261201-demo"
#: `study_arca.migrate.apply` 模块本体（包级属性 `apply` 是函数，不能直接 import 模块名）
APPLY_MODULE = import_module("study_arca.migrate.apply")


def _record_bytes(space_ref, file_id: str) -> bytes:
    """按 FileId 取权威字节（objects → 对象区；text → 物化视图）。"""

    model, page_paths = entity_substrate.load_model(space_ref)
    record = model.files[file_id]
    page_rel = page_paths[record.owner_page_id]
    if record.storage == "objects":
        from arca_wiki.adapters.filesystem import objects as wiki_objects

        return wiki_objects.get(str(space_ref.root), page_rel, record.sha256)
    return (space_ref.root / page_rel / "__files__" / record.path).read_bytes()


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (dict, list)):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    else:
        path.write_text(str(data), encoding="utf-8")


def _build_fixture(fixtures: Path) -> None:
    project = fixtures / V0_ID
    _write(
        project / "project.json",
        {"id": V0_ID, "title": "Demo v0", "created": "2026-12-01", "status": "delivered"},
    )
    _write(project / "brief" / "brief.md", "# 项目简报\n\n用户原文与目标。\n")
    _write(
        project / "research" / "cycle.json",
        {
            "schema": "sa.research-cycle/1",
            "records": [
                {"id": "r-001", "type": "round", "trigger": "round one", "questions": ["q-001"], "at": "2026-12-01T10:00:00+08:00"},
                {"id": "q-001", "type": "question", "text": "question one", "at": "2026-12-01T10:01:00+08:00"},
                {"id": "ans-001", "type": "answer", "question": "q-001", "summary": "answer one", "limitations": ["limit one"], "at": "2026-12-01T10:02:00+08:00"},
                {"id": "t-001", "type": "action", "round": "r-001", "task": "task one", "owner": "manager", "at": "2026-12-01T10:03:00+08:00"},
                {"id": "o-001", "type": "outcome", "action": "t-001", "summary": "outcome one", "at": "2026-12-01T10:04:00+08:00"},
                {"id": "a-001", "type": "artifact", "path": "research/artifacts/a-001/note.md", "label": "artifact one", "at": "2026-12-01T10:05:00+08:00"},
                {"id": "b-001", "type": "agreement", "question": "agreement question", "purpose": "验证迁移", "scope": "范围甲", "out_of_scope": "范围外乙", "acceptance": ["验收一", "验收二"], "approval": {"actor": "user", "statement": "同意推进"}, "at": "2026-12-01T10:06:00+08:00"},
                {"id": "d-001", "type": "discussion", "round": "r-001", "author": "用户", "feedback": "反馈正文", "disposition": "follow_up", "questions": ["q-001"], "at": "2026-12-01T10:07:00+08:00"},
            ],
        },
    )
    _write(project / "research" / "artifacts" / "a-001" / "note.md", "hello artifact")
    _write(
        project / "work-orders" / "wo-001.json",
        {"schema": "sa.work-order/1", "id": "wo-001", "title": "工单一", "goal": "目标一", "scope": ["范围一"], "acceptance": ["验收一"], "references": [], "status": "active"},
    )
    _write(
        project / "work-model" / "model.json",
        {"items": [{"id": "w-001", "title": "工作一", "goal": "目标", "status": "active", "progress": [{"text": "进展一"}]}], "unknowns": ["未知一"]},
    )
    _write(
        project / "analysis" / "findings" / "claims.json",
        {"claims": [{"id": "c-001", "statement": "断言一", "confidence": "medium", "evidence": ["s-0001"]}]},
    )
    _write(
        project / "analysis" / "findings" / "facts.json",
        {"facts": [{"id": "f-001", "metric": "指标一", "value": "1", "unit": "个", "evidence": ["s-0001"]}]},
    )
    _write(
        project / "analysis" / "findings" / "conflicts.json",
        {"conflicts": [{"id": "x-001", "topic": "冲突主题", "positions": [], "resolution": "explained"}]},
    )
    _write(
        project / "outputs" / "registry.json",
        {"records": [{"id": "o-x", "type": "output", "format": "pptx"}, {"id": "rv-x", "type": "review", "output": "o-x", "status": "passed"}]},
    )
    _write(project / "outputs" / "o-x.record.json", {"id": "o-x"})
    _write(project / "dialect" / "dialect.json", {"schema": "sa.dialect/1", "id": "d-1"})
    _write(project / "report" / "document.json", {"schema": "sa.report-document/1"})


class _ApplyBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.cache = cls.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(cls.cache)}, clear=False)
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.fixtures = cls.root / "fixtures"
        _build_fixture(cls.fixtures)
        cls.snapshot = scan(cls.fixtures)
        cls.plan = plan(cls.snapshot)
        cls.apply_plan = copy.deepcopy(cls.plan.to_dict())

    @classmethod
    def _new_space(cls, name: str):
        arca_ops.init_arca(cls.root / f"{name}-arca", name=name, cache_path=cls.cache)
        arca_ops.create_space(cls.root / f"{name}-arca", name="research", cache_path=cls.cache)
        return refs.resolve_space(str(cls.root / f"{name}-arca" / "research"))


class ApplySyntheticTests(_ApplyBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.space_root = cls.root / "arca" / "research"
        arca_ops.init_arca(cls.root / "arca", name="demo", cache_path=cls.cache)
        arca_ops.create_space(cls.root / "arca", name="research", cache_path=cls.cache)
        cls.result = apply(cls.plan, cls.fixtures, cls.space_root)
        cls.report = cls.result.to_dict()
        cls.project_ref = refs.resolve_project(cls.space_root / V0_ID)

    def _entity(self, entity_id: str):
        return refs.resolve_entity(entity_id, project=self.project_ref)

    def _part_text(self, entity_id: str, part: str) -> str:
        entity = self._entity(entity_id)
        page_id = card_mod.load_card(entity)["parts"][part]["page_id"]
        return page_mod.read_page_text(self.project_ref.space_ref, page_id)

    def test_report_schema_valid(self):
        self.assertEqual(self.report["schema"], REPORT_SCHEMA)
        self.assertEqual(validate_report(self.report), [])

    def test_project_legacy_status_lands(self):
        record = refs.read_project_record(self.project_ref.root)
        self.assertEqual(record.get("legacy_status"), "delivered")
        self.assertEqual(record.get("lifecycle"), "archived")
        report_project = self.report["projects"][0]
        self.assertEqual(report_project["project_legacy"]["v0_status"], "delivered")
        self.assertEqual(report_project["project_legacy"]["lifecycle"], "archived")
        listed = arca_ops.list_projects(self.project_ref.space_ref)["projects"]
        row = next(item for item in listed if item["project_id"] == V0_ID)
        self.assertEqual(row["legacy_status"], "delivered")
        self.assertEqual(row["lifecycle"], "archived")

    def test_document_lands_as_material_file_and_node(self):
        report_project = self.report["projects"][0]
        documents = report_project["documents"]
        brief_docs = [doc for doc in documents if doc["path"] == "brief/brief.md"]
        self.assertEqual(len(brief_docs), 1)
        doc = brief_docs[0]
        self.assertEqual(doc["category"], "brief")
        self.assertEqual(doc["status"], "ok")
        path = Path(doc["path_on_disk"])
        self.assertTrue(path.is_file(), path)
        self.assertIn("用户原文", path.read_text(encoding="utf-8"))
        self.assertEqual(report_project["reconciliation"]["documents"], len(documents))
        # P4.5 A1：project.json 本体进 documents（category=project-meta）
        meta_docs = [doc for doc in documents if doc["category"] == "project-meta"]
        self.assertEqual([doc["path"] for doc in meta_docs], ["project.json"])
        nodes = []
        for net_path in self.project_ref.root.glob("**/__files__/network.json"):
            for node in json.loads(net_path.read_text(encoding="utf-8"))["nodes"]:
                if (node.get("props") or {}).get("legacy_domain") == "v0-doc":
                    nodes.append(node)
        self.assertEqual(
            [node["props"]["legacy_id"] for node in nodes], ["brief/brief.md", "project.json"]
        )
        meta_node = next(
            node for node in nodes if node["props"]["legacy_id"] == "project.json"
        )
        self.assertEqual(meta_node["props"]["category"], "project-meta")

    def test_project_identity_承接(self):
        project = self.report["projects"][0]
        self.assertEqual(project["project_id"], V0_ID)
        self.assertTrue(project["project_created"])
        self.assertEqual(project["v0_project_id"], V0_ID)

    def test_session_entities_created_from_plan(self):
        ids = {item["legacy_id"]: item for item in self.report["projects"][0]["entities"]}
        for legacy_id in ("r-001", "q-001", "t-001", "b-001", "d-001", "wo-001"):
            self.assertIn(legacy_id, ids)
        self.assertTrue(ids["q-001"]["entity_id"].startswith("ses-20261201-"))
        self.assertEqual(ids["q-001"]["lineage"], "topic")

    def test_question_is_child_of_round(self):
        question = self._entity("ses-20261201-cycle-question-q-001")
        card = card_mod.load_card(question)
        self.assertEqual(card["parent"]["session_id"], "task-20261201-cycle-round-r-001")

    def test_answer_appended_to_question(self):
        question = self._entity("ses-20261201-cycle-question-q-001")
        text = self._part_text(question.entity_id, "body")
        self.assertIn("answer one", text)
        self.assertIn("limit one", text)
        self.assertIn("<!-- legacy:cycle:ans-001 -->", text)
        self.assertEqual(
            resolve_legacy(self.project_ref, "cycle", "ans-001"), question.entity_id
        )

    def test_agreement_payload_written_to_body(self):
        text = self._part_text("ses-20261201-cycle-agreement-b-001", "body")
        self.assertIn("验证迁移", text)
        self.assertIn("范围甲", text)
        self.assertIn("验收一", text)
        self.assertIn("批准人：user", text)

    def test_discussion_payload_written_to_body(self):
        text = self._part_text("ses-20261201-cycle-discussion-d-001", "body")
        self.assertIn("反馈正文", text)
        self.assertIn("follow_up", text)

    def test_outcome_payload_written_to_conclusions(self):
        text = self._part_text("task-20261201-cycle-action-t-001", "conclusions")
        self.assertIn("outcome one", text)

    def test_work_order_payload_written(self):
        text = self._part_text("task-20261201-work-order-wo-001", "goal")
        self.assertIn("目标一", text)
        conclusions = self._part_text("task-20261201-work-order-wo-001", "conclusions")
        self.assertIn("验收一", conclusions)

    def test_work_model_and_findings_written(self):
        work_model = resolve_legacy(self.project_ref, "work-model", "w-001")
        self.assertIsNotNone(work_model)
        text = self._part_text(work_model, "progress")
        self.assertIn("工作一", text)
        self.assertIn("active", text)
        findings_id = AliasTable.load(self.project_ref).resolve(
            "group", "findings", kind="aggregate-anchor"
        )
        claim_text = self._part_text(findings_id, "progress")
        self.assertIn("断言一", claim_text)
        self.assertIn("s-0001", claim_text)

    def test_findings_node_carries_props(self):
        findings_id = AliasTable.load(self.project_ref).resolve(
            "group", "findings", kind="aggregate-anchor"
        )
        entity = self._entity(findings_id)
        network = json.loads((entity.root / "__files__" / "network.json").read_text(encoding="utf-8"))
        node = next(item for item in network["nodes"] if item["props"].get("legacy_id") == "c-001")
        self.assertEqual(node["type"], "structured")
        self.assertEqual(node["props"]["confidence"], "medium")
        self.assertEqual(node["props"]["evidence"], ["s-0001"])

    def test_material_attached_and_alias_points_to_file(self):
        file_id = resolve_legacy(self.project_ref, "cycle", "a-001", kind="file")
        self.assertTrue(file_id.startswith("file_"))
        component_id = AliasTable.load(self.project_ref).resolve(
            "group", "materials", kind="materials-component"
        )
        self.assertIsNotNone(component_id)
        component = self._entity(component_id)
        self.assertTrue((component.root / "__files__" / "research__artifacts__a-001__note.md").is_file())

    def test_material_network_node(self):
        component_id = AliasTable.load(self.project_ref).resolve(
            "group", "materials", kind="materials-component"
        )
        component = self._entity(component_id)
        network = json.loads((component.root / "__files__" / "network.json").read_text(encoding="utf-8"))
        nodes = [node for node in network["nodes"] if node["props"].get("legacy_id") == "a-001"]
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["type"], "material")
        self.assertEqual(nodes[0]["refs"][0]["kind"], "file")

    def test_preserved_archives_roundtrip(self):
        preserved = {item["label"]: item for item in self.report["projects"][0]["preserved"]}
        archive_bytes = _record_bytes(
            self.project_ref.space_ref, preserved["v0-report"]["file_id"]
        )
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            self.assertEqual(archive.namelist(), ["document.json"])
            self.assertIn("sa.report-document", archive.read("document.json").decode("utf-8"))
        self.assertGreater(preserved["v0-report"]["file_count"], 0)

    def test_original_record_containers_preserved(self):
        labels = {item["label"] for item in self.report["projects"][0]["preserved"]}
        for label in (
            "v0-cycle-records",
            "v0-work-model-records",
            "v0-findings-records",
            "v0-outputs-registry",
        ):
            self.assertIn(label, labels)

    def test_legacy_outputs_alias_points_to_preserved_zip(self):
        preserved = {item["label"]: item for item in self.report["projects"][0]["preserved"]}
        self.assertEqual(
            resolve_legacy(self.project_ref, "outputs-legacy", "o-x", kind="preserved"),
            preserved["v0-outputs-legacy"]["file_id"],
        )

    def test_reconciliation_counts(self):
        reconciliation = self.report["projects"][0]["reconciliation"]
        self.assertEqual(reconciliation["records_total"], 19)
        self.assertEqual(reconciliation["records_accounted"], 19)
        self.assertEqual(reconciliation["records_excluded_preserved"], 0)
        self.assertTrue(reconciliation["records_complete"])
        self.assertGreaterEqual(reconciliation["aliases"], 22)
        self.assertEqual(reconciliation["entities_created"], self.report["totals"]["entities_created"])

    def test_version_chain_summary_present(self):
        project_vc = self.report["projects"][0]["version_chain"]
        self.assertIn("blobs", project_vc)
        self.assertIn("objects_bytes", project_vc)
        self.assertIn("large_text_registered", project_vc)
        self.assertIn("rejected", project_vc)
        totals = self.report["totals"]["version_chain"]
        self.assertGreaterEqual(totals["blobs"], 1, "fixture 含 preserved zip（blob）")
        self.assertGreater(totals["objects_bytes"], 0)
        self.assertGreaterEqual(totals["large_text_registered"], 0)
        self.assertEqual(totals["rejected"], 0)
        self.assertIn("fail-stop", totals["rejected_note"])

    def test_alias_domains_cover_all_landing_kinds(self):
        domains = self.report["projects"][0]["aliases"]["by_domain"]
        for domain in ("project", "cycle", "work-orders", "work-model", "findings", "outputs", "outputs-legacy", "dialect"):
            self.assertIn(domain, domains)

    def test_report_groups_carry_confidence_and_rationale(self):
        groups = self.report["projects"][0]["groups"]
        self.assertTrue(groups)
        for group in groups:
            self.assertIn(group["confidence"], ("high", "medium", "low"))
            self.assertTrue(group["rationale"])


class ApplyIdempotencyTests(_ApplyBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.space = cls._new_space("idem")
        cls.first = apply(cls.plan, cls.fixtures, cls.space).to_dict()
        cls.second = apply(cls.plan, cls.fixtures, cls.space).to_dict()

    def test_second_pass_is_noop(self):
        self.assertEqual(self.second["totals"]["entities_created"], 0)
        self.assertEqual(self.second["totals"]["aliases"], self.first["totals"]["aliases"])
        self.assertFalse(self.second["projects"][0]["project_created"])
        first_zip = {item["label"]: item["sha256"] for item in self.first["projects"][0]["preserved"]}
        second_zip = {item["label"]: item["sha256"] for item in self.second["projects"][0]["preserved"]}
        self.assertEqual(first_zip, second_zip)

    def test_appends_not_duplicated(self):
        self.assertEqual(
            sum(1 for item in self.second["projects"][0]["appends"] if item["created"]), 0
        )


class ApplyResumeTests(_ApplyBase):
    def test_resume_after_injected_failure(self):
        space = self._new_space("resume")
        with self.assertRaises(ApplyError):
            apply(self.plan, self.fixtures, space, fail_after=2)
        report = apply(self.plan, self.fixtures, space).to_dict()
        ids = [item["entity_id"] for item in report["projects"][0]["entities"]]
        self.assertEqual(len(ids), len(set(ids)))
        project = refs.resolve_project(space.root / V0_ID)
        session_dirs = list(refs.iter_session_dirs(project.root))
        self.assertEqual(sum(1 for path in session_dirs if path.name.endswith("q-001")), 1)


class ApplyLowConfidenceTests(_ApplyBase):
    def test_low_confidence_carried(self):
        data = copy.deepcopy(self.apply_plan)
        data["low_confidence"] = [
            {
                "project_id": V0_ID,
                "domain": "cycle",
                "legacy_id": "q-ambiguous",
                "kind": "cycle.question",
                "source": "x",
                "reason": "语义模糊",
            }
        ]
        data["coverage"] = {
            **data["coverage"],
            "records_total": data["coverage"]["records_total"] + 1,
            "records_low_confidence": data["coverage"]["records_low_confidence"] + 1,
            "records_accounted": data["coverage"]["records_accounted"] + 1,
            "complete": True,
        }
        data["projects"][0]["records"] += 1
        for group in data["groups"]:
            if group["category"] == "cycle-question":
                group["per_record"][0]["parent"] = {"domain": "cycle", "legacy_id": "r-missing"}
                break
        report = apply(data, self.fixtures, self._new_space("low")).to_dict()
        self.assertEqual(len(report["projects"][0]["low_confidence"]), 2)
        self.assertEqual(len(report["low_confidence"]), 2)
        reasons = [item["reason"] for item in report["projects"][0]["low_confidence"]]
        self.assertTrue(any("parent_unresolved" in reason for reason in reasons))
        self.assertEqual(
            set(report["projects"][0]["reconciliation"]["unmapped"]),
            {"q-ambiguous", "q-001"},
        )


class ApplyNoPreservedTests(_ApplyBase):
    def test_include_preserved_false_excludes_preserved_records(self):
        report = apply(
            self.plan, self.fixtures, self._new_space("nopres"), include_preserved=False
        ).to_dict()
        reconciliation = report["projects"][0]["reconciliation"]
        self.assertEqual(reconciliation["records_excluded_preserved"], 2)  # outputs-legacy + dialect
        self.assertEqual(
            reconciliation["records_accounted"],
            reconciliation["records_total"] - 2,
        )
        self.assertTrue(reconciliation["records_complete"])
        self.assertEqual(report["projects"][0]["preserved"], [])


class ApplyParentNoteCleanupTests(_ApplyBase):
    def test_note_cleared_after_parent_attached(self):
        space = self._new_space("note")
        missing = copy.deepcopy(self.apply_plan)
        for group in missing["groups"]:
            if group["category"] == "cycle-question":
                group["per_record"][0]["parent"] = {"domain": "cycle", "legacy_id": "r-missing"}
                break
        first = apply(missing, self.fixtures, space).to_dict()
        self.assertEqual(len(first["projects"][0]["low_confidence"]), 1)
        project = refs.resolve_project(space.root / V0_ID)
        question_id = resolve_legacy(project, "cycle", "q-001", kind="session")
        entity = refs.resolve_entity(question_id, project=project)
        page_id = card_mod.load_card(entity)["parts"]["body"]["page_id"]
        text = page_mod.read_page_text(space, page_id)
        self.assertIn("<!-- parent-unresolved:cycle:q-001 -->", text)

        apply(self.plan, self.fixtures, space)
        question = refs.resolve_entity(
            resolve_legacy(project, "cycle", "q-001", kind="session"), project=project
        )
        page_id = card_mod.load_card(question)["parts"]["body"]["page_id"]
        text = page_mod.read_page_text(space, page_id)
        self.assertNotIn("<!-- parent-unresolved:cycle:q-001 -->", text)
        self.assertEqual(
            card_mod.load_card(question)["parent"]["session_id"],
            resolve_legacy(project, "cycle", "r-001", kind="session"),
        )


class ApplyBatchEquivalenceTests(_ApplyBase):
    """P5.0 护栏：instantiate 批化路径与逐次物化路径**等价**。

    批化 = 阶段 A 骨架在 ``_BatchWriter`` 内存累积、项目收尾一次物化（现行实现）；
    逐次 = 每次 instantiate 后立刻全量 ``save_model``（把 ``_BatchWriter.commit``
    换成「提交即落盘」复现）。两条路径对账三项必须逐条一致：

    - 实体集合与父链（每个 session 卡上的 ``parent.session_id``）；
    - alias 表（domain/legacy_id/kind + 实体类目标 id；FileId 是随机 mint，只比类）；
    - 报告 totals（实体/追加/材料/文档/保留树/alias 计数）。
    """

    @staticmethod
    def _parents(space) -> dict[str, str | None]:
        project = refs.resolve_project(space.root / V0_ID)
        parents: dict[str, str | None] = {}
        for root in refs.iter_session_dirs(project.root):
            card = card_mod.load_card(refs.resolve_entity(str(root)))
            parents[root.name] = (card.get("parent") or {}).get("session_id")
        return parents

    @staticmethod
    def _alias_rows(space) -> list[tuple]:
        project = refs.resolve_project(space.root / V0_ID)
        rows: list[tuple] = []
        for entry in AliasTable.load(project).entries:
            ref = entry["new_ref"]
            if not ref.startswith(("ses-", "task-")):
                ref = f"<{entry['kind']}>"  # FileId 随机 mint，跨 space 不可比
            rows.append((entry["domain"], entry["legacy_id"], entry["kind"], ref))
        return rows

    def test_batched_equals_per_entity_path(self):
        def _commit_now(writer, model, page_paths, blobs):
            writer.model = model
            writer.page_paths = page_paths
            writer.blobs.update(blobs)
            entity_substrate.save_model(
                writer.space,
                writer.model,
                page_paths=writer.page_paths,
                blobs=dict(writer.blobs),
            )

        batched_space = self._new_space("eq-batched")
        per_space = self._new_space("eq-per-entity")
        batched = apply(self.plan, self.fixtures, batched_space).to_dict()
        with patch.object(APPLY_MODULE._BatchWriter, "commit", _commit_now):
            per = apply(self.plan, self.fixtures, per_space).to_dict()

        self.assertEqual(batched["totals"], per["totals"])
        self.assertGreater(batched["totals"]["entities_created"], 0)
        batched_parents = self._parents(batched_space)
        self.assertEqual(batched_parents, self._parents(per_space))
        self.assertTrue(any(batched_parents.values()))  # 父链非空，防空集误判
        self.assertEqual(self._alias_rows(batched_space), self._alias_rows(per_space))
