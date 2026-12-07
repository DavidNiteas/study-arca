"""P6.2b：报告编排域的 v1 原生链（session-network → commit → 报告 → 输出登记）。

与 `test_reporting.py`（v0 synthesis 存量链）互补：本文件只用 v1 Project
（`__record__.json` + session + network + git commit），验证：

- 报告落点 `__files__/report/rpt-NNNN/` 不污染 Space 模型（`sa project check` 仍 ok）；
- 来源三类：`commit:<project>@<commit>` / `session:<session>` / `material:<session>#<file>`；
- 哈希钉版本（发 v2 不改变已绑定 v1 的报告）与篡改检出；
- DOCX / HTML / PPTX 内容级断言；
- 统一登记落 `__files__/outputs/registry.json`，output 记 `source_basis`。
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path

from session_support import FIXED_DATE, SessionWorkspaceTest

from study_arca import commit_reader, reporting
from study_arca.cli import main
from study_arca.entity.page import attach_file
from study_arca.network import ops as network_ops
from study_arca.output_registry import output_status, registry_path

FIXED_TS = "2026-11-30T00:00:00+00:00"

try:
    import docx  # noqa: F401

    DOCX_AVAILABLE = True
except ImportError:  # pragma: no cover
    DOCX_AVAILABLE = False

try:
    from pptx import Presentation

    PPTX_AVAILABLE = True
except ImportError:  # pragma: no cover
    PPTX_AVAILABLE = False


class ReportV1Tests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="轮次一", slug="round-1")
        self.session = self.session_ref(payload)
        self.material_path = self.root / "source-note.md"
        self.material_path.write_text("# 来源摘录\n\n底座可用性的内部说明。\n", encoding="utf-8")
        self.attachment = attach_file(
            self.session, self.material_path, name="source-note.md"
        )

        network_ops.init_network(self.session, created_at=FIXED_TS)
        network_ops.add_node(
            self.session,
            type="structured",
            label="结论：底座可承载调研循环",
            props={"part": "body.conclusions", "kind": "finding.claim"},
            node_id="n-claim-01",
            created_at=FIXED_TS,
        )
        network_ops.add_node(
            self.session,
            type="material",
            label="材料：内部说明",
            props={"part": "body"},
            refs=[{"kind": "file", "value": self.attachment["sha256"], "note": "source-note.md"}],
            node_id="n-mat-01",
            created_at=FIXED_TS,
        )
        network_ops.link(
            self.session,
            rel="basis",
            from_node="n-claim-01",
            to_node="n-mat-01",
            created_at=FIXED_TS,
        )
        self.commit = self._git_commit("report v1 source")
        self.report_id = "rpt-0001"
        self.plan_file = reporting.init_report(
            self.project_root, self.report_id, "底座可用性阶段报告"
        )

    def _git_commit(self, message: str) -> str:
        def git(*args: str):
            return subprocess.run(
                ["git", "-C", str(self.project_root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

        git("add", "-A")
        result = git(
            "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-q", "-m", message
        )
        assert result.returncode == 0, result.stderr
        return git("rev-parse", "HEAD").stdout.strip()

    # -- 夹具 --------------------------------------------------------------

    def _write_plan(self, **overrides) -> dict:
        plan = reporting.load_report_plan(self.project_root, self.report_id)
        plan["brief"] = {"scenario": "组内阶段汇报", "audience": "工程团队"}
        plan["sources"] = [
            {
                "id": "s-0001",
                "kind": "commit",
                "ref": f"{self.project.project_id}@{self.commit}",
            },
            {"id": "s-0002", "kind": "session", "ref": self.session.entity_id},
            {
                "id": "s-0003",
                "kind": "material",
                "ref": f"{self.session.entity_id}#source-note.md",
            },
        ]
        plan["content_map"] = [
            {
                "id": "cm-0001",
                "source_ref": "s-0001",
                "source_item": "n-claim-01",
                "disposition": "include",
                "target_sections": ["sec-0001"],
                "release_level": "internal",
                "detail_level": "summary",
                "rationale": "结论切片是报告主张的直接依据。",
            },
            {
                "id": "cm-0002",
                "source_ref": "s-0003",
                "source_item": "source-note.md",
                "disposition": "compress",
                "target_sections": ["sec-0002"],
                "rationale": "内部说明压缩为限制段。",
            },
        ]
        plan["narrative"] = {
            "core_question": "当前底座能不能承调研循环？",
            "central_message": "底座可用；一手来源仍缺。",
            "angles": ["结论", "限制"],
            "sections": [
                {
                    "id": "sec-0001",
                    "title": "当前进展",
                    "level": 1,
                    "purpose": "给出结论与依据",
                    "blocks": [
                        {
                            "type": "paragraph",
                            "layer": "fact",
                            "text": "底座可以承载一轮调研循环。[^s-0001]",
                        },
                        {
                            "type": "list",
                            "layer": "inference",
                            "items": ["轮次 = 任务 session", "来源 = source/material 节点"],
                        },
                    ],
                },
                {
                    "id": "sec-0002",
                    "title": "限制",
                    "level": 1,
                    "purpose": "如实呈现限制",
                    "blocks": [
                        {
                            "type": "callout",
                            "layer": "unknown",
                            "text": "一手来源仍缺。[^s-0003]",
                        }
                    ],
                },
            ],
        }
        plan["footnotes"] = {"s-0001": "commit 来源", "s-0003": "材料 source-note.md"}
        plan.update(overrides)
        self.plan_file.parent.mkdir(parents=True, exist_ok=True)
        self.plan_file.write_text(
            json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return plan

    def _build(self, *formats: str) -> dict:
        return {
            fmt: reporting.build_report_output(self.project_root, self.report_id, fmt)
            for fmt in formats
        }

    def _bytes_of(self, artifact: dict) -> bytes:
        return reporting._artifact_bytes(self.project_root, artifact)

    def _git(self, *args: str):
        return subprocess.run(
            ["git", "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    # -- 落点与来源 --------------------------------------------------------

    def test_v1_report_workspace_lives_under_files(self):
        self.assertTrue(str(self.plan_file).startswith(str(self.project_root / "__files__/report")))
        self.assertFalse((self.project_root / "report").exists())
        self.assertFalse((self.project_root / "outputs").exists())
        self.assertEqual(reporting.report_status(self.project_root)["workspace"], "v1")

    def test_report_project_check_still_passes_with_report_workspace(self):
        self._write_plan()
        self._build("html")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            code = main(["project", "check", str(self.project_root)])
        self.assertEqual(code, 0)

    def test_v1_sources_resolve_commit_session_and_material(self):
        self._write_plan()
        document_file = reporting.build_report_document(self.project_root, self.report_id)
        document = json.loads(document_file.read_text(encoding="utf-8"))
        digests = {item["id"]: item for item in document["source_digests"]}
        card_file = self.session.root / "__files__/session.json"
        material_file = self.session.root / "__files__/source-note.md"
        self.assertEqual(digests["s-0001"]["kind"], "commit")
        self.assertEqual(
            digests["s-0001"]["sha256"],
            commit_reader.text_tree_hash(self.project_root, self.commit),
        )
        self.assertEqual(digests["s-0002"]["kind"], "session")
        self.assertEqual(digests["s-0002"]["sha256"], reporting._digest_file(card_file))
        self.assertEqual(digests["s-0003"]["kind"], "material")
        self.assertEqual(
            digests["s-0003"]["sha256"], reporting._digest_file(material_file)
        )
        self.assertEqual(
            digests["s-0001"]["locator"],
            f"{self.project.project_id}@{self.commit}",
        )

    def test_commit_source_pins_hash_across_later_commits(self):
        plan = self._write_plan()
        first = reporting.resolve_report_sources(self.project_root, plan)
        pinned = {item["id"]: item["sha256"] for item in first}["s-0001"]
        (self.project_root / "later.md").write_text("later\n", encoding="utf-8")
        self._git_commit("later")
        second = reporting.resolve_report_sources(self.project_root, plan)
        self.assertEqual({item["id"]: item["sha256"] for item in second}["s-0001"], pinned)
        self.assertEqual(reporting.validate_report(self.project_root, self.report_id), [])

    def test_v1_rejects_bad_or_foreign_sources(self):
        plan = self._write_plan()
        plan["sources"][0]["ref"] = f"{self.project.project_id}@{'0' * 40}"
        errors = reporting.validate_report_plan(self.project_root, plan)
        self.assertTrue(any("commit 不可达" in error for error in errors), errors)

        plan = self._write_plan()
        plan["sources"][0]["ref"] = f"{self.session.entity_id}"
        errors = reporting.validate_report_plan(self.project_root, plan)
        self.assertTrue(any("<project>@<commit>" in error for error in errors), errors)

        plan = self._write_plan()
        plan["sources"][0] = {"id": "s-0001", "kind": "snapshot", "ref": "snap-0001"}
        errors = reporting.validate_report_plan(self.project_root, plan)
        self.assertTrue(any("只在 synthesis" in error for error in errors), errors)

        plan = self._write_plan()
        plan["sources"][2]["ref"] = f"{self.session.entity_id}#missing.md"
        errors = reporting.validate_report_plan(self.project_root, plan)
        self.assertTrue(any("未登记的材料" in error for error in errors), errors)

    def test_material_tamper_is_detected(self):
        plan = self._write_plan()
        self.assertEqual(reporting.validate_report_plan(self.project_root, plan), [])
        (self.session.root / "__files__/source-note.md").write_text("tampered\n", encoding="utf-8")
        errors = reporting.validate_report_plan(self.project_root, plan)
        self.assertTrue(any("哈希与 manifest 不一致" in error for error in errors), errors)

    # -- 三格式内容 --------------------------------------------------------

    def test_docx_contains_title_paragraphs_citation_and_sources(self):
        if not DOCX_AVAILABLE:
            self.skipTest("python-docx not installed")
        self._write_plan()
        artifact = self._build("docx")["docx"]["artifact"]
        # v1 交付物：对象区登记，不是物化路径
        self.assertEqual(artifact["storage"], "objects")
        self.assertTrue(artifact["file_id"].startswith("file_"))
        document = docx.Document(BytesIO(self._bytes_of(artifact)))
        texts = [paragraph.text for paragraph in document.paragraphs]
        self.assertIn("底座可用性阶段报告", texts)
        self.assertTrue(any("当前进展" in text for text in texts))
        self.assertTrue(any("底座可以承载一轮调研循环" in text for text in texts))
        self.assertIn("来源与引用", texts)
        self.assertTrue(any(self.commit[:12] in text for text in texts))
        self.assertTrue(any("source-note.md" in text for text in texts))
        superscripts = [
            run for paragraph in document.paragraphs for run in paragraph.runs
            if run.font.superscript and run.text == "s-0001"
        ]
        self.assertTrue(superscripts, "DOCX 引用编号应为上标")

    def test_html_contains_sections_citations_and_is_self_contained(self):
        self._write_plan()
        built = self._build("html")["html"]["artifact"]
        text = built.read_text(encoding="utf-8")
        self.assertIn('id="sec-0001"', text)
        self.assertIn('class="doc-section level-1"', text)
        self.assertIn('class="cite', text)
        self.assertIn('id="ref-s-0001"', text)
        self.assertNotRegex(text, r'(?:src|href)="https?://')
        from study_arca.report_outputs import inspect_report_output

        inspection = inspect_report_output(built)
        self.assertTrue(inspection["self_contained"])
        self.assertEqual(inspection["sections"], 2)

    def test_pptx_has_cover_and_section_slides_with_text(self):
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        self._write_plan()
        outputs = self._build("pptx")["pptx"]
        artifact = outputs["artifact"]
        self.assertEqual(artifact["storage"], "objects")
        presentation = Presentation(BytesIO(self._bytes_of(artifact)))
        self.assertGreaterEqual(len(presentation.slides), 3)
        slide_texts = [
            "\n".join(shape.text for shape in slide.shapes if shape.has_text_frame)
            for slide in presentation.slides
        ]
        self.assertIn("底座可用性阶段报告", slide_texts[0])
        self.assertTrue(any("当前进展" in text for text in slide_texts[1:]))
        self.assertTrue(any("底座可以承载一轮调研循环" in text for text in slide_texts))
        self.assertTrue(any("[s-0001]" in text for text in slide_texts))
        self.assertFalse(any("[^s-" in text for text in slide_texts))
        notes = [
            slide.notes_slide.notes_text_frame.text
            for slide in presentation.slides
            if slide.has_notes_slide
        ]
        self.assertIn("给出结论与依据", notes)

    # -- 版本化交付物落位（v1-git） ----------------------------------------

    def test_no_page_context_rejects_deliverable_without_visible_write(self):
        from study_arca.project import ProjectError

        record_file = self.project_root / "__record__.json"
        record = json.loads(record_file.read_text(encoding="utf-8"))
        record.pop("root_page_id", None)
        record_file.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(ProjectError, "session/page"):
            reporting._publish_deliverable(
                self.project_root,
                filename="rpt-0001-docx.docx",
                payload=b"PK\x03\x04",
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        self.assertEqual(list(self.project_root.rglob("*.docx")), [])

    def test_deliverables_live_in_objects_and_stay_out_of_git(self):
        self._write_plan()
        built: dict[str, dict] = {}
        if DOCX_AVAILABLE:
            built["docx"] = self._build("docx")["docx"]
        if PPTX_AVAILABLE:
            built["pptx"] = self._build("pptx")["pptx"]
        self.assertTrue(built, "至少一个渲染器应可用")
        manifest = json.loads(
            (reporting.report_dir(self.project_root, self.report_id) / "manifest.json")
            .read_text(encoding="utf-8")
        )
        index = {item["id"]: item for item in manifest["artifacts"]}
        for fmt, output in built.items():
            artifact = output["artifact"]
            self.assertEqual(artifact["storage"], "objects")
            self.assertTrue(artifact["file_id"])
            self.assertNotIn("path", artifact, "版本化交付物不得登记物化路径")
            entry = index[f"{self.report_id}-{fmt}"]
            self.assertEqual(entry["file_id"], artifact["file_id"])
            self.assertEqual(entry["filename"], f"{self.report_id}-{fmt}{'.docx' if fmt == 'docx' else '.pptx'}")
            object_path = Path(output["object_path"])
            self.assertTrue(object_path.is_file())
            relative = object_path.relative_to(self.project_root).as_posix()
            self.assertEqual(self._git("check-ignore", "-q", relative).returncode, 0, relative)
            self.assertFalse(relative.startswith("__files__/report/"))
        status = self._git("status", "--porcelain", "--untracked-files=all").stdout
        self.assertNotIn(".docx", status)
        self.assertNotIn(".pptx", status)
        self.assertNotIn("__files__/objects", status)
        self.assertNotIn("/plans/", status)
        self.assertNotIn("/previews/", status)
        self.assertNotIn("/artifacts/", status)
        if "docx" in built:
            output_id = reporting.register_report_output(
                self.project_root, self.report_id, "docx"
            )
            data = json.loads(
                registry_path(self.project_root).read_text(encoding="utf-8")
            )
            record = next(item for item in data["records"] if item["id"] == output_id)
            self.assertEqual(record["file_id"], built["docx"]["artifact"]["file_id"])
            self.assertEqual(record["filename"], built["docx"]["artifact"]["filename"])

    def test_binary_preview_is_derived_usable_and_git_ignored(self):
        if not PPTX_AVAILABLE:
            self.skipTest("python-pptx not installed")
        self._write_plan()
        self._build("pptx")
        preview = self.project_root / "__temp__" / "contact-sheet.png"
        preview.parent.mkdir(parents=True, exist_ok=True)
        preview.write_bytes(b"\x89PNG\r\n\x1a\nbinary-preview")
        reporting.register_report_output(
            self.project_root, self.report_id, "pptx", preview=preview
        )
        destination = (
            reporting.report_dir(self.project_root, self.report_id)
            / "previews"
            / "contact-sheet.png"
        )
        self.assertTrue(destination.is_file(), "二进制预览应可用（派生件，不拒绝）")
        relative = destination.relative_to(self.project_root).as_posix()
        self.assertEqual(self._git("check-ignore", "-q", relative).returncode, 0, relative)
        status = self._git("status", "--porcelain", "--untracked-files=all").stdout
        self.assertNotIn("contact-sheet.png", status)

    def test_legacy_archives_dirs_are_tolerated(self):
        """存量归档目录保留但不再写入：v1 的 `__files__/report/<id>/archives/` 与旧项目的
        `archive/reports/` 都在 load 时被忽略，不报未登记，也不改写既有字节。"""
        self._write_plan()
        archives = reporting.report_dir(self.project_root, self.report_id) / "archives"
        archives.mkdir(parents=True, exist_ok=True)
        (archives / "pre-v1.0-development.manifest.json").write_text(
            json.dumps(
                {"schema": "sa.report-development-archive/1", "files": []},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (archives / "pre-v1.0-development.zip").write_bytes(b"PK\x03\x04legacy-v1")

        status = reporting.report_status(self.project_root)
        report = next(item for item in status["reports"] if item["id"] == self.report_id)
        self.assertEqual(report["status"], "ready", report.get("errors"))
        self.assertEqual(reporting.validate_report(self.project_root, self.report_id), [])
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            code = main(["project", "check", str(self.project_root)])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        self.assertEqual(
            (archives / "pre-v1.0-development.zip").read_bytes(), b"PK\x03\x04legacy-v1"
        )

        # 旧（非 v1）项目：项目根 `archive/reports/<id>/` 同样被忽略
        from study_arca.project import new_project

        legacy = new_project(
            "legacy-archive",
            "旧归档",
            root=self.root / "legacy",
            git=True,
            workflow="cycle",
            workspace_type="synthesis",
        )
        legacy_archive = legacy / "archive" / "reports" / "rpt-0001"
        legacy_archive.mkdir(parents=True, exist_ok=True)
        (legacy_archive / "pre-v1.0-development.zip").write_bytes(b"PK\x03\x04legacy-old")
        legacy_status = reporting.report_status(legacy)
        self.assertNotEqual(legacy_status["workspace"], "v1")
        self.assertEqual(legacy_status["reports"], [])
        self.assertEqual(
            (legacy_archive / "pre-v1.0-development.zip").read_bytes(),
            b"PK\x03\x04legacy-old",
        )

    # -- 登记 --------------------------------------------------------------

    def test_cli_report_build_routes_deliverables_to_objects(self):
        formats = [
            fmt
            for fmt, ok in (("docx", DOCX_AVAILABLE), ("pptx", PPTX_AVAILABLE))
            if ok
        ]
        if not formats:
            self.skipTest("no renderer installed")
        self._write_plan()
        with redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()):
            self.assertEqual(
                main(
                    [
                        "report",
                        "build",
                        str(self.project_root),
                        "--id",
                        self.report_id,
                        *[item for fmt in formats for item in ("--format", fmt)],
                    ]
                ),
                0,
            )
        text = stdout.getvalue()
        for fmt in formats:
            self.assertIn(f"{fmt}.artifact:", text)
            self.assertIn("__files__/objects", text)
        status = self._git("status", "--porcelain", "--untracked-files=all").stdout
        for fmt in formats:
            self.assertNotIn(f".{fmt}", status)
        self.assertNotIn("__files__/objects", status)

    def test_registers_into_files_outputs_registry_with_source_basis(self):
        self._write_plan()
        self._build("docx", "html")
        output_id = reporting.register_report_output(self.project_root, self.report_id, "html")
        self.assertEqual(output_id, "o-rpt-0001-html")
        path = registry_path(self.project_root)
        self.assertEqual(path, self.project_root / "__files__/outputs/registry.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        record = next(item for item in data["records"] if item["id"] == output_id)
        self.assertIn(
            f"commit:{self.project.project_id}@{self.commit}", record["source_basis"]
        )
        self.assertIn(f"session:{self.session.entity_id}", record["source_basis"])
        self.assertIn(
            f"material:{self.session.entity_id}#source-note.md", record["source_basis"]
        )
        status = output_status(self.project_root)
        self.assertEqual(status["outputs"][0]["report"], self.report_id)

    def test_cli_report_flow_on_v1_project(self):
        self._write_plan()
        with redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()):
            self.assertEqual(
                main(["report", "validate", str(self.project_root), "--id", self.report_id]), 0
            )
            self.assertEqual(
                main(["report", "document", str(self.project_root), "--id", self.report_id]), 0
            )
            self.assertEqual(
                main([
                    "report", "build", str(self.project_root),
                    "--id", self.report_id, "--format", "html",
                ]),
                0,
            )
            self.assertEqual(
                main([
                    "report", "register", str(self.project_root),
                    "--id", self.report_id, "--format", "html",
                ]),
                0,
            )
            self.assertEqual(main(["report", "status", str(self.project_root)]), 0)
            self.assertEqual(main(["output", "lint", str(self.project_root)]), 0)
        self.assertIn("已登记输出：o-rpt-0001-html", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
