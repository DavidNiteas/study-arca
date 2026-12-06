"""Behavioral tests for modern workspace identity and local assets."""
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from study_arca.dialect import import_dialect, promote_dialect
from study_arca.evidence import lint_project
from study_arca.dialect import init_user_dialect
from study_arca.project import ProjectError, new_project
from study_arca.synthesis import build_synthesis_report, model_path, validate_synthesis
from study_arca.workspace import (
    add_provided_input,
    add_reference,
    create_work_order,
    load_work_orders,
    set_work_order_status,
    validate_references,
    verify_reference_authorities,
)


def _git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def research(self, slug="research"):
        return new_project(slug, root=self.tmp.name, git=False, workflow="cycle")

    def test_synthesis_scaffold_has_type_specific_layout(self):
        project = new_project(
            "synthesis",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        meta = json.loads((project / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["schema"], "sa.workspace/1")
        self.assertEqual(meta["workspace_type"], "synthesis")
        self.assertEqual(meta["workflow"], "sa.synthesis/1")
        self.assertTrue((project / "brief/inbox/README.md").is_file())
        self.assertTrue((project / "work-model").is_dir())
        self.assertFalse((project / "work-model/.gitkeep").exists())
        self.assertTrue((project / "synthesis/ledger.json").is_file())
        self.assertIn(
            "sa synthesis snapshot",
            (project / "synthesis/README.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "snapshot.json",
            (project / "work-model/README.md").read_text(encoding="utf-8"),
        )
        self.assertFalse((project / "search").exists())
        self.assertFalse((project / "analysis").exists())
        self.assertFalse(lint_project(project).errors)

    def test_brief_inbox_payload_is_gitignored(self):
        project = new_project(
            "synthesis-inbox",
            root=self.tmp.name,
            git=True,
            workflow="cycle",
            workspace_type="synthesis",
        )
        dropped = project / "brief/inbox/private-note.md"
        dropped.write_text("用户暂存材料\n", encoding="utf-8")
        result = subprocess.run(
            ["git", "check-ignore", "-q", "brief/inbox/private-note.md"],
            cwd=project,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertTrue((project / "brief/inbox/README.md").is_file())

    def test_synthesis_builds_report_from_model_with_materials(self):
        project = new_project(
            "synthesis-build",
            "当前工作汇总",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        source = Path(self.tmp.name) / "update.md"
        source.write_text("完成接口评审。\n", encoding="utf-8")
        _, material = add_provided_input(
            project,
            source,
            role="work_record",
            authority="first_person",
            verification="self_reported",
        )
        model_file = model_path(project)
        model = json.loads(model_file.read_text(encoding="utf-8"))
        model.update({
            "audience": "本人",
            "overview": "本周完成接口评审。",
            "items": [{
                "id": "w-0001",
                "title": "接口评审",
                "goal": "确认接口范围",
                "status": "done",
                "progress": [{
                    "text": "完成评审",
                    "layer": "material",
                    "materials": [material["id"]],
                }],
                "outcomes": [{
                    "text": "形成评审结论",
                    "layer": "inference",
                    "materials": [material["id"]],
                }],
                "blockers": [],
                "next_steps": [{
                    "text": "等待排期",
                    "layer": "user_statement",
                    "materials": [material["id"]],
                }],
                "materials": [material["id"]],
            }],
            "unknowns": ["后续排期待确认"],
        })
        model_file.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        self.assertFalse(validate_synthesis(project))
        outputs = build_synthesis_report(project, docx=True)
        self.assertTrue(outputs["markdown"].is_file())
        self.assertTrue(outputs["html"].is_file())
        self.assertTrue(outputs["docx"].is_file())
        rendered = outputs["html"].read_text(encoding="utf-8")
        self.assertIn("接口评审", rendered)
        self.assertIn("STUDY ARCA · 工作汇总", rendered)
        self.assertNotIn("SEARCH-ANALYSIS · 研究版", rendered)
        self.assertIn('class="badge material">材料记录', rendered)
        self.assertIn('class="badge inference">代理归纳', rendered)
        self.assertIn('class="badge user_statement">用户陈述', rendered)
        self.assertIn('class="badge unknown">未知', rendered)
        self.assertNotIn('class="badge fact">事实</span>完成评审', rendered)
        self.assertNotIn("用户尚未提供可归纳的工作主题", rendered)

    def test_work_order_owner_is_enforced(self):
        project = self.research()
        path = create_work_order(project, "总结本周工作", "形成可复核的工作现状")
        self.assertEqual(path.name, "wo-0001.json")
        orders = load_work_orders(project)
        self.assertEqual(orders[0]["owner_workspace"], project.name)
        set_work_order_status(project, "wo-0001", "active")
        self.assertEqual(load_work_orders(project)[0]["status"], "active")

        order = json.loads(path.read_text(encoding="utf-8"))
        order["owner_workspace"] = "p-other"
        path.write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("owner_workspace" in error for error in lint_project(project).errors))

    def test_provided_material_hash_is_checked(self):
        project = self.research()
        material = project / "brief/provided/notes.md"
        material.write_text("本周完成接口评审。\n", encoding="utf-8")
        digest = hashlib.sha256(material.read_bytes()).hexdigest()
        manifest = project / "brief/provided/manifest.json"
        manifest.write_text(
            json.dumps({
                "schema": "sa.provided-inputs/1",
                "items": [{
                    "id": "u-0001",
                    "path": "notes.md",
                    "role": "work_record",
                    "authority": "first_person",
                    "verification": "self_reported",
                    "sha256": digest,
                }],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        self.assertFalse(lint_project(project).errors)
        material.write_text("内容被修改。\n", encoding="utf-8")
        self.assertTrue(any("sha256" in error for error in lint_project(project).errors))

    def test_workspace_dialect_cannot_claim_user_scope(self):
        project = self.research()
        path = project / "dialect/dialect.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["scope"] = "user"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("scope" in error for error in lint_project(project).errors))

    def test_user_dialect_import_is_materialized_in_workspace(self):
        project = self.research()
        source = Path(self.tmp.name) / "user-dialect.json"
        source.write_text(json.dumps({
            "schema": "sa.dialect/1",
            "id": "user-output-style",
            "scope": "user",
            "version": "1.0.0",
            "requires": {"core": ">=0.1"},
            "capabilities": ["output-style"],
            "imports": [],
        }), encoding="utf-8")
        imported = import_dialect(project, source)
        self.assertTrue(imported.is_file())
        self.assertFalse(lint_project(project).errors)
        imported.write_text("{}", encoding="utf-8")
        self.assertTrue(any("sha256" in error for error in lint_project(project).errors))

    def test_workspace_dialect_can_export_core_proposal(self):
        project = self.research()
        output = promote_dialect(
            Path(self.tmp.name),
            project,
            scope="core",
            output=Path(self.tmp.name) / "proposal",
        )
        self.assertTrue((output / "dialect/dialect.json").is_file())
        proposal = json.loads((output / "proposal.json").read_text(encoding="utf-8"))
        self.assertEqual(proposal["status"], "draft")
        self.assertIn("dialect.json", proposal["files"])

    def test_unknown_workspace_type_is_not_silently_inferred(self):
        project = self.research()
        path = project / "project.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["workspace_type"] = "future-type"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(any("workspace_type" in error for error in lint_project(project).errors))

    def test_untyped_legacy_workspace_remains_compatible(self):
        project = new_project("legacy", root=self.tmp.name, git=False, workflow="legacy")
        report = lint_project(project)
        self.assertFalse(report.errors)
        self.assertFalse(report.warnings)

    def test_add_provided_input_copies_and_records_hash(self):
        project = self.research()
        source = Path(self.tmp.name) / "weekly.md"
        source.write_text("本周完成两项工作。\n", encoding="utf-8")
        destination, item = add_provided_input(
            project,
            source,
            role="work_record",
            authority="first_person",
            verification="self_reported",
        )
        self.assertTrue(destination.is_file())
        self.assertEqual(item["id"], "u-0001")
        self.assertEqual(
            item["sha256"],
            hashlib.sha256(destination.read_bytes()).hexdigest(),
        )
        self.assertFalse(lint_project(project).errors)

    def test_reference_materializes_official_source(self):
        source = self.research("source")
        consumer = new_project(
            "consumer",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        artifact = source / "publish/v1.0/research-snapshot.json"
        artifact.parent.mkdir(parents=True)
        artifact.write_text('{"schema":"test"}', encoding="utf-8")
        ref_dir, manifest = add_reference(
            consumer,
            source,
            artifact,
            relation="evidence_from",
            artifact_id="a-source-snapshot",
        )
        self.assertEqual(manifest["id"], "ref-0001")
        self.assertTrue((ref_dir / "payload/research-snapshot.json").is_file())
        self.assertFalse(validate_references(consumer))
        authorities = verify_reference_authorities(consumer, self.tmp.name)
        self.assertEqual(authorities[0]["authority_state"], "authority_unversioned")
        payload = ref_dir / "payload/research-snapshot.json"
        payload.write_text("tampered", encoding="utf-8")
        self.assertTrue(any("copied_sha256" in error for error in validate_references(consumer)))

    def test_reference_rejects_private_source_file(self):
        source = self.research("source")
        consumer = new_project(
            "consumer",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        with self.assertRaisesRegex(ProjectError, "publish"):
            add_reference(
                consumer,
                source,
                source / "brief/brief.md",
                relation="context_from",
            )

    def test_reference_manifest_requires_provenance_fields(self):
        source = self.research("source")
        consumer = new_project(
            "consumer",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        artifact = source / "publish/v1.0/snapshot.json"
        artifact.parent.mkdir(parents=True)
        artifact.write_text("{}", encoding="utf-8")
        ref_dir, _ = add_reference(consumer, source, artifact, relation="evidence_from")
        manifest_path = ref_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.pop("source_sha256")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertTrue(
            any("source_sha256" in error for error in validate_references(consumer))
        )

    def test_dirty_git_source_is_rejected_and_hash_drift_is_reported(self):
        source = self.research("source")
        artifact = source / "publish/v1.0/snapshot.json"
        artifact.parent.mkdir(parents=True)
        artifact.write_text("first", encoding="utf-8")
        _git_repo(source)
        consumer = new_project(
            "consumer",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        add_reference(consumer, source, artifact, relation="evidence_from")
        self.assertEqual(
            verify_reference_authorities(consumer, self.tmp.name)[0]["authority_state"],
            "current",
        )
        artifact.write_text("dirty", encoding="utf-8")
        self.assertEqual(
            verify_reference_authorities(consumer, self.tmp.name)[0]["authority_state"],
            "authority_changed",
        )
        with self.assertRaisesRegex(ProjectError, "未提交"):
            add_reference(consumer, source, artifact, relation="evidence_from")

    def test_duplicate_authority_workspace_ids_are_rejected(self):
        source = self.research("source")
        duplicate = self.research("duplicate")
        data = json.loads((source / "project.json").read_text(encoding="utf-8"))
        (duplicate / "project.json").write_text(json.dumps(data), encoding="utf-8")
        consumer = new_project(
            "consumer",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        with self.assertRaisesRegex(ProjectError, "重复 workspace ID"):
            verify_reference_authorities(consumer, self.tmp.name)

    def test_work_order_cross_reference_requires_materialized_copy(self):
        project = self.research()
        path = create_work_order(project, "引用任务", "验证跨工作区引用")
        order = json.loads(path.read_text(encoding="utf-8"))
        order["references"] = [{
            "workspace": "p-other",
            "order": "wo-0001",
            "relation": "evidence_from",
        }]
        path.write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(
            any("物化跨工作区工单" in error for error in lint_project(project).errors)
        )

    def test_user_dialect_initializes_outside_tracked_core(self):
        root = Path(self.tmp.name)
        (root / "templates/dialect").mkdir(parents=True)
        (root / "templates/dialect/dialect.json").write_text("{}", encoding="utf-8")
        target = init_user_dialect(root)
        self.assertEqual(target, root / "dialect")
        self.assertTrue((target / "dialect.json").is_file())


if __name__ == "__main__":
    unittest.main()
