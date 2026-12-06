"""Behavioral tests for explicit project packaging."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from study_arca.pack import pack_release
from study_arca.project import ProjectError, new_project


class PackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = new_project("pack", root=self.tmp.name, git=False, workflow="cycle")
        self.release = self.project / "publish" / "v1.0"
        self.release.mkdir(parents=True)
        (self.release / "manifest.json").write_text(
            json.dumps({"version": "v1.0"}), encoding="utf-8"
        )
        (self.release / "nested").mkdir()
        (self.release / "nested" / "报告.txt").write_text("内容", encoding="utf-8")

    def test_pack_uses_packed_directory_and_single_root(self):
        output = pack_release(self.project, "v1.0")
        expected = self.project / "publish" / "packed" / f"{self.project.name}-v1.0.zip"
        self.assertEqual(output, expected)
        with zipfile.ZipFile(output) as archive:
            names = set(archive.namelist())
        self.assertEqual(
            names,
            {
                f"{self.project.name}-v1.0/manifest.json",
                f"{self.project.name}-v1.0/nested/报告.txt",
            },
        )

    def test_existing_archive_requires_force(self):
        pack_release(self.project, "v1.0")
        with self.assertRaisesRegex(ProjectError, "--force"):
            pack_release(self.project, "v1.0")
        replaced = pack_release(self.project, "v1.0", force=True)
        self.assertTrue(replaced.is_file())

    def test_release_manifest_and_version_are_required(self):
        with self.assertRaisesRegex(ProjectError, "v<major>"):
            pack_release(self.project, "1.0")
        (self.release / "manifest.json").unlink()
        with self.assertRaisesRegex(ProjectError, "manifest"):
            pack_release(self.project, "v1.0")

    def test_pack_never_accepts_release_directory_traversal(self):
        with self.assertRaisesRegex(ProjectError, "版本必须"):
            pack_release(self.project, "../v1.0")


if __name__ == "__main__":
    unittest.main()
