"""Behavioral tests for report development-version archiving."""
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from io import StringIO

from study_arca.cli import main
from study_arca.project import ProjectError, new_project
from study_arca.report_archive import (
    create_report_archive,
    plan_report_archive,
    verify_report_archive,
)


class ReportArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = new_project(
            "report-archive",
            "报告开发归档测试",
            root=self.tmp.name,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        self.report_id = "rpt-0001"
        self.root = self.project / "report" / self.report_id
        (self.root / "artifacts").mkdir(parents=True)
        self._write(self.root / "artifacts" / "rpt-0001-technical-v0.1.pptx", b"old-v01")
        self._write(self.root / "artifacts" / "rpt-0001-technical-v0.2.pptx", b"old-v02")
        self._write(self.root / "artifacts" / "rpt-0001-technical-v1.0.pptx", b"release")
        self._preview("v0.1", b"overview-01", b"measure-01")
        self._preview("v0.2-r2", b"overview-02", b"measure-02")
        self._preview("v1.0", b"overview-release", b"measure-release")

    def _write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def _preview(self, version, overview, measurements):
        root = self.root / "previews" / version
        self._write(root / "all-slides-overview.jpg", overview)
        self._write(root / "measurements.json", measurements)
        self._write(root / "previews" / "01.png", b"page")
        self._write(root / "contact-1.jpg", b"contact")
        self._write(root / "deck.pdf", b"pdf")

    def test_plan_includes_only_versions_before_cutoff(self):
        plan = plan_report_archive(self.project, self.report_id, "v1.0")
        self.assertEqual(plan["versions"], ["v0.1", "v0.2"])
        self.assertEqual(len(plan["artifacts"]), 2)
        self.assertEqual(len(plan["previews"]), 2)
        retained = {item["path"].name for item in plan["retained_files"]}
        self.assertIn("rpt-0001-technical-v0.1.pptx", retained)
        self.assertIn("all-slides-overview.jpg", retained)
        self.assertIn("measurements.json", retained)
        self.assertNotIn("01.png", retained)
        self.assertNotIn("deck.pdf", retained)
        self.assertTrue((self.root / "artifacts" / "rpt-0001-technical-v0.1.pptx").is_file())

    def test_apply_creates_verified_archive_and_prunes_sources(self):
        result = create_report_archive(
            self.project,
            self.report_id,
            "v1.0",
            apply=True,
        )
        archive_path = self.project / result["archive"]["path"]
        manifest_path = (
            self.project
            / "archive"
            / "reports"
            / self.report_id
            / "pre-v1.0-development.manifest.json"
        )
        self.assertTrue(archive_path.is_file())
        self.assertTrue(manifest_path.is_file())
        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
        self.assertIn(
            "rpt-0001-pre-v1.0-development/archive-info.json",
            names,
        )
        self.assertIn(
            "rpt-0001-pre-v1.0-development/report/rpt-0001/artifacts/rpt-0001-technical-v0.1.pptx",
            names,
        )
        self.assertIn(
            "rpt-0001-pre-v1.0-development/report/rpt-0001/previews/v0.1/all-slides-overview.jpg",
            names,
        )
        self.assertFalse(any(name.endswith("/previews/01.png") for name in names))
        self.assertFalse(any(name.endswith("/deck.pdf") for name in names))
        self.assertFalse((self.root / "artifacts" / "rpt-0001-technical-v0.1.pptx").exists())
        self.assertFalse((self.root / "previews" / "v0.1").exists())
        self.assertTrue((self.root / "artifacts" / "rpt-0001-technical-v1.0.pptx").is_file())
        self.assertTrue((self.root / "previews" / "v1.0" / "all-slides-overview.jpg").is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "applied")
        self.assertEqual(manifest["archive"]["sha256"], result["archive"]["sha256"])
        self.assertEqual(
            verify_report_archive(self.project, self.report_id, "v1.0")["archive"]["sha256"],
            result["archive"]["sha256"],
        )

    def test_keep_source_creates_archive_without_pruning(self):
        result = create_report_archive(
            self.project,
            self.report_id,
            "v1.0",
            apply=True,
            keep_source=True,
        )
        self.assertEqual(result["status"], "verified")
        self.assertTrue((self.root / "artifacts" / "rpt-0001-technical-v0.1.pptx").is_file())
        self.assertTrue((self.root / "previews" / "v0.1" / "deck.pdf").is_file())

    def test_full_preview_retention_archives_derived_files(self):
        result = create_report_archive(
            self.project,
            self.report_id,
            "v1.0",
            preview_retention="full",
            apply=True,
        )
        archive_path = self.project / result["archive"]["path"]
        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
        self.assertTrue(any(name.endswith("/previews/v0.1/previews/01.png") for name in names))
        self.assertTrue(any(name.endswith("/previews/v0.1/deck.pdf") for name in names))

    def test_preview_without_old_artifact_is_rejected(self):
        (self.root / "previews" / "v0.9").mkdir()
        with self.assertRaisesRegex(ProjectError, "缺少对应"):
            plan_report_archive(self.project, self.report_id, "v1.0")

    def test_existing_archive_requires_force(self):
        create_report_archive(self.project, self.report_id, "v1.0", apply=True, keep_source=True)
        with self.assertRaisesRegex(ProjectError, "--force"):
            create_report_archive(self.project, self.report_id, "v1.0", apply=True, keep_source=True)

    def test_verify_rejects_tampered_archive(self):
        result = create_report_archive(self.project, self.report_id, "v1.0", apply=True, keep_source=True)
        archive_path = self.project / result["archive"]["path"]
        with archive_path.open("ab") as handle:
            handle.write(b"tampered")
        with self.assertRaisesRegex(ProjectError, "SHA-256"):
            verify_report_archive(self.project, self.report_id, "v1.0")

    def test_cli_archive_entry_is_deprecated(self):
        """P2.1：`report archive` 无等价新命令 → 调用即报错（01 §2.8），不静默转发。"""

        stderr = StringIO()
        source = self.root / "artifacts" / "rpt-0001-technical-v0.1.pptx"
        with redirect_stderr(stderr):
            code = main([
                "report",
                "archive",
                str(self.project),
                "--id",
                self.report_id,
                "--before",
                "v1.0",
            ])
        self.assertEqual(code, 1)
        message = stderr.getvalue()
        self.assertIn("已废弃", message)
        self.assertIn("report archive", message)
        self.assertTrue(source.is_file(), "弃用入口不得产生副作用（不清理源）")
        self.assertEqual(
            list((self.project / "archive").rglob("*-development.manifest.json")), []
        )


if __name__ == "__main__":
    unittest.main()
