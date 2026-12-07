"""P4.2 M3：原字节子树打包（deterministic zip + manifest + sha256 钉住）。"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

from session_support import SessionWorkspaceTest

from study_arca.entity import _substrate
from study_arca.migrate.preserve import PreserveError, preserve_tree


class PreserveTreeTests(SessionWorkspaceTest):
    def _source(self) -> "object":
        source = self.root / "source-tree"
        (source / "sub").mkdir(parents=True)
        (source / "top.md").write_text("hello 顶层\n", encoding="utf-8")
        (source / "sub" / "data.json").write_text('{"a": 1}', encoding="utf-8")
        (source / "sub" / "blob.bin").write_bytes(b"\x00\x01\x02\xff")
        return source

    def test_roundtrip_bytes_identical(self):
        source = self._source()
        result = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        with zipfile.ZipFile(result["archive_path"]) as archive:
            self.assertEqual(sorted(archive.namelist()), ["sub/blob.bin", "sub/data.json", "top.md"])
            self.assertEqual(archive.read("top.md"), (source / "top.md").read_bytes())
            self.assertEqual(archive.read("sub/blob.bin"), b"\x00\x01\x02\xff")

    def test_sha256_pins_actual_archive(self):
        source = self._source()
        result = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        digest = hashlib.sha256(Path(result["archive_path"]).read_bytes()).hexdigest()
        self.assertEqual(result["sha256"], digest)

    def test_deterministic_two_runs(self):
        source = self._source()
        first = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        second = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertEqual(first["file_count"], 3)

    def test_second_run_short_circuits_by_sha(self):
        """P4.5 C（W14）：输入逐文件 sha 全等 → 不重压缩、不重写、复用同一 zip。"""

        source = self._source()
        first = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        zip_path = Path(first["archive_path"])
        before = zip_path.read_bytes()
        with patch(
            "study_arca.migrate.preserve._zip_bytes",
            side_effect=AssertionError("不应重新压缩"),
        ):
            second = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        self.assertTrue(second["reused"])
        self.assertFalse(second["updated"])
        self.assertEqual(second["sha256"], first["sha256"])
        self.assertEqual(second["file_id"], first["file_id"])
        self.assertIsNotNone(second["manifest_file_id"])
        self.assertEqual(zip_path.read_bytes(), before)

    def test_changed_source_repackages(self):
        source = self._source()
        first = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        (source / "top.md").write_text("hello 变更后的顶层\n", encoding="utf-8")
        second = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        self.assertFalse(second["reused"])
        self.assertNotEqual(second["sha256"], first["sha256"])

    def test_manifest_records_source_and_entries(self):
        source = self._source()
        result = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "sa.preserved-tree/1")
        self.assertEqual(manifest["source_dir"], ".")
        self.assertEqual(manifest["file_count"], 3)
        self.assertEqual(manifest["sha256"], result["sha256"])
        self.assertEqual(
            [entry["path"] for entry in manifest["entries"]],
            ["sub/blob.bin", "sub/data.json", "top.md"],
        )
        self.assertEqual(
            manifest["entries"][0]["sha256"], hashlib.sha256(b"\x00\x01\x02\xff").hexdigest()
        )

    def test_include_filter(self):
        source = self._source()
        result = preserve_tree(
            self.project, ".", label="legacy", include=["*.json"], source_root=source
        )
        self.assertEqual(result["file_count"], 1)
        with zipfile.ZipFile(result["archive_path"]) as archive:
            self.assertEqual(archive.namelist(), ["sub/data.json"])

    def test_empty_tree(self):
        source = self.root / "empty"
        source.mkdir()
        result = preserve_tree(self.project, ".", label="empty", source_root=source)
        self.assertEqual(result["file_count"], 0)
        with zipfile.ZipFile(result["archive_path"]) as archive:
            self.assertEqual(archive.namelist(), [])

    def test_missing_source_rejected(self):
        with self.assertRaises(PreserveError):
            preserve_tree(self.project, "no-such-dir", label="x", source_root=self.root)

    def test_registered_as_managed_files(self):
        source = self._source()
        result = preserve_tree(self.project, ".", label="v0-test", source_root=source)
        root_page = json.loads((self.project_root / "__record__.json").read_text(encoding="utf-8"))[
            "root_page_id"
        ]
        archive_record = _substrate.page_file_record(
            self.project.space_ref, page_id=root_page, filename=result["archive"]
        )
        manifest_record = _substrate.page_file_record(
            self.project.space_ref, page_id=root_page, filename=result["manifest"]
        )
        self.assertIsNotNone(archive_record)
        self.assertIsNotNone(manifest_record)
        self.assertEqual(archive_record.sha256, result["sha256"])

    def test_label_controls_filename(self):
        source = self._source()
        result = preserve_tree(self.project, ".", label="V0 Report!", source_root=source)
        self.assertTrue(result["archive"].startswith("preserved-v0-report"))
        self.assertTrue(result["manifest"].endswith(".manifest.json"))
