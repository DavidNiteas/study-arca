"""P4.3 终修护栏：材料物理名（P2-5）、缺源/sha 失配（P2-6）、迁移报告复验（P2-8）。"""

from __future__ import annotations

import copy
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from study_arca import arca as arca_ops, refs
from study_arca.migrate.apply import apply
from study_arca.migrate.report import validate_report
from study_arca.migrate.verify import verify_report

PROJECT = "p-20260101-matguard"
LONG_NAME = (
    "这是一个非常长的中文文件名用于测试字节安全截断并且还要超过八十字节的限制以及更多内容.md"
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _item(legacy_id: str, file_path: str, sha: str | None) -> dict:
    return {
        "legacy_id": legacy_id,
        "original_id": legacy_id,
        "kind": "source",
        "domain": "sources",
        "source": f"sources/{legacy_id}",
        "title": f"材料 {legacy_id}",
        "slug": f"source-{legacy_id}",
        "date": "2026-01-01",
        "mode": "material",
        "node_type": "source",
        "payload": {},
        "files": [{"path": file_path, "sha256": sha, "bytes": 1}],
    }


def _plan(items: list[dict], preserved: list[dict] | None = None) -> dict:
    return {
        "schema": "sa.migration-plan/1",
        "generated_at": "2026-12-03T00:00:00+00:00",
        "source": {},
        "projects": [
            {
                "project_id": PROJECT,
                "project_json_id": PROJECT,
                "title": "材料名护栏",
                "v0_git": {},
                "groups": 1,
                "records": len(items),
            }
        ],
        "groups": [
            {
                "group_id": f"{PROJECT}::sources",
                "project_id": PROJECT,
                "category": "source",
                "source": {
                    "record_count": len(items),
                    "records": [item["legacy_id"] for item in items],
                },
                "target": {"mode": "material", "lineage": "material", "template_id": None},
                "confidence": "high",
                "rationale": "test",
                "per_record": items,
            }
        ],
        "preserved": preserved or [],
        "low_confidence": [],
        "degradations": [],
        "coverage": {
            "records_total": len(items),
            "records_covered": len(items),
            "records_low_confidence": 0,
            "records_accounted": len(items),
            "groups": 1,
            "preserved_trees": len(preserved or []),
            "complete": True,
        },
    }


class MaterialGuardAndVerifyTests(unittest.TestCase):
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
        project_dir = cls.fixtures / PROJECT
        (project_dir / "sources" / "s-ok").mkdir(parents=True)
        (project_dir / "sources" / "s-long").mkdir(parents=True)
        (project_dir / "sources" / "s-mismatch").mkdir(parents=True)
        (project_dir / "_dev").mkdir(parents=True)
        (project_dir / "sources" / "s-ok" / "ok.md").write_text("ok", encoding="utf-8")
        (project_dir / "sources" / "s-long" / LONG_NAME).write_text(
            "long", encoding="utf-8"
        )
        (project_dir / "sources" / "s-mismatch" / "mismatch.md").write_text(
            "actual", encoding="utf-8"
        )
        (project_dir / "_dev" / "log.md").write_text("dev log", encoding="utf-8")

        ok_sha = _sha(project_dir / "sources" / "s-ok" / "ok.md")
        long_sha = _sha(project_dir / "sources" / "s-long" / LONG_NAME)
        items = [
            _item("s-ok", "sources/s-ok/ok.md", ok_sha),
            _item("s-long", f"sources/s-long/{LONG_NAME}", long_sha),
            _item("s-missing", "sources/s-missing/gone.md", "0" * 64),
            _item("s-mismatch", "sources/s-mismatch/mismatch.md", "0" * 64),
        ]
        preserved = [
            {
                "project_id": PROJECT,
                "group_id": "preserved-v0-dev",
                "label": "v0-dev",
                "source_dir": "_dev",
                "include": None,
                "reason": "test",
            }
        ]
        cls.plan = _plan(items, preserved)
        arca_ops.init_arca(cls.root / "arca", name="matguard", cache_path=cls.cache)
        arca_ops.create_space(cls.root / "arca", name="research", cache_path=cls.cache)
        cls.space = refs.resolve_space(str(cls.root / "arca" / "research"))
        cls.report = apply(cls.plan, cls.fixtures, cls.space).to_dict()
        cls.materials = {
            row["legacy_id"]: row for row in cls.report["projects"][0]["materials"]
        }

    def test_report_valid(self):
        self.assertEqual(validate_report(self.report), [])

    def test_long_chinese_name_is_physical(self):
        row = self.materials["s-long"]
        self.assertEqual(row["status"], "ok")
        entry = row["files"][0]
        path = Path(entry["path_on_disk"])
        self.assertTrue(path.is_file(), path)
        self.assertEqual(path.name, entry["filename"])
        self.assertTrue(path.name.isascii())
        self.assertLessEqual(len(path.name.encode("utf-8")), 80)
        self.assertEqual(_sha(path), entry["sha256"])

    def test_missing_source_is_low_confidence(self):
        row = self.materials["s-missing"]
        self.assertEqual(row["status"], "missing")
        self.assertEqual(row["attached_files"], 0)
        self.assertIsNone(row["file_id"])
        reasons = {
            (item["reason"], item.get("detail"))
            for item in self.report["projects"][0]["low_confidence"]
        }
        self.assertIn(("source_missing", "sources/s-missing/gone.md"), reasons)

    def test_sha_mismatch_is_low_confidence(self):
        row = self.materials["s-mismatch"]
        self.assertEqual(row["status"], "partial")
        self.assertEqual(row["sha_mismatch_files"], ["sources/s-mismatch/mismatch.md"])
        self.assertTrue(Path(row["files"][0]["path_on_disk"]).is_file())
        reasons = {
            (item["reason"], item.get("detail"))
            for item in self.report["projects"][0]["low_confidence"]
        }
        self.assertIn(("sha_mismatch", "sources/s-mismatch/mismatch.md"), reasons)

    def test_alias_keeps_original_id(self):
        from study_arca.migrate.alias import AliasTable

        project = refs.resolve_project(self.space.root / PROJECT)
        table = AliasTable.load(project)
        self.assertEqual(table.get("sources", "s-ok")["original_id"], "s-ok")
        entry = table.add("group", "synthetic", "ses-20260101-x", kind="session")
        self.assertIsNone(entry["original_id"])

    def test_verify_passes_on_real_report(self):
        result = verify_report(self.report)
        self.assertEqual(result["schema"], "study_arca.migration-verify/1")
        self.assertEqual(result["status"], "ok", result)
        layers = {row["id"]: row["status"] for row in result["layers"]}
        self.assertEqual(layers, {"L0": "ok", "L1": "ok", "L2": "ok", "L3": "ok"})

    def test_verify_cli(self):
        import contextlib
        import io
        import json as json_mod

        from study_arca.cli import main

        path = self.root / "report.json"
        path.write_text(json_mod.dumps(self.report, ensure_ascii=False), encoding="utf-8")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(main(["migrate", "verify", str(path)]), 0)
        tampered = copy.deepcopy(self.report)
        tampered["projects"][0]["entities"][0]["entity_id"] = "ses-19990101-missing"
        path.write_text(json_mod.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["migrate", "verify", str(path)]), 1)

    def test_verify_fails_on_tampered_report(self):
        tampered = copy.deepcopy(self.report)
        tampered["projects"][0]["entities"][0]["entity_id"] = "ses-19990101-missing"
        result = verify_report(tampered)
        self.assertEqual(result["status"], "fail")

        tampered = copy.deepcopy(self.report)
        tampered["projects"][0]["materials"][0]["files"][0]["sha256"] = "f" * 64
        self.assertEqual(verify_report(tampered)["status"], "fail")

        tampered = copy.deepcopy(self.report)
        tampered["projects"][0]["aliases"]["count"] = 999
        self.assertEqual(verify_report(tampered)["status"], "fail")


if __name__ == "__main__":
    unittest.main()
