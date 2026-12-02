"""v0 读取器单测：类型映射、记录解析、失败容忍、过滤与只读身份。

fixture 全量对账（2618/320、锚点记录数）在联邦根 ``tests/test_v0_scan.py``；
本文件只覆盖业务包内可独立构造的语义。
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from study_arca.migrate import ScanResult, scan
from study_arca.migrate.v0.types import EXTRA_TYPES, TYPE_TABLE, UNKNOWN, classify


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TypeTableTests(unittest.TestCase):
    def test_type_table_has_50_entries(self) -> None:
        self.assertEqual(50, len(TYPE_TABLE))

    def test_every_registered_type_has_a_classifiable_sample(self) -> None:
        for name, sample, _rule in TYPE_TABLE:
            with self.subTest(type=name):
                schema = "sa.workspace/1" if name == "project-workspace" else None
                self.assertEqual(name, classify(sample, schema=schema))

    def test_unregistered_extension_is_unknown_not_guessed(self) -> None:
        self.assertEqual(UNKNOWN, classify("mystery/blob.zzz"))

    def test_dotfiles_are_config_not_unknown(self) -> None:
        self.assertEqual("config-dotfile", classify(".gitignore"))
        self.assertEqual("config-dotfile", classify(".gitattributes"))
        self.assertEqual("config-dotfile", classify("analysis/datasets/.gitkeep"))

    def test_extra_types_are_documented(self) -> None:
        self.assertGreaterEqual(len(EXTRA_TYPES), 10)
        names = {name for name, _ in EXTRA_TYPES}
        self.assertIn("asset-binary", names)
        table_names = {name for name, _sample, _rule in TYPE_TABLE}
        self.assertIn("project-markdown", table_names)


class ScanSyntheticTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.project = self.root / "p-demo"
        self.project.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_project(self) -> None:
        _write_json(
            self.project / "project.json",
            {"id": "p-demo", "title": "demo", "status": "active"},
        )
        _write_json(
            self.project / "research" / "cycle.json",
            {
                "schema": "sa.research/1",
                "project": "p-demo",
                "records": [
                    {"id": "q-mvp-001", "type": "question", "text": "?"},
                    {"id": "a-mvp-001", "type": "artifact", "path": "x", "sha256": "0" * 64},
                ],
            },
        )
        _write_json(
            self.project / "analysis" / "findings" / "claims.json",
            {"claims": [{"id": "c-0001", "statement": "s"}]},
        )
        _write_json(
            self.project / "outputs" / "registry.json",
            {"schema": "sa.outputs/1", "records": [{"id": "o-x", "type": "output"}]},
        )
        _write_json(
            self.project / "brief" / "inbox" / "batch.json",
            [{"id": "r-0001", "type": "round"}, {"id": "q-0001", "type": "question"}],
        )
        _write_json(self.project / "references" / "index.json", {"references": []})
        (self.project / "report").mkdir()
        (self.project / "report" / "document.json").write_text("{}", encoding="utf-8")
        (self.project / "logo.png").write_bytes(b"\x89PNG\r\n")

    def test_scan_shape_and_record_ids(self) -> None:
        self._build_project()
        result = scan(self.root)
        self.assertIsInstance(result, ScanResult)
        data = result.to_dict()
        self.assertEqual("sa.v0-snapshot/1", data["schema"])
        self.assertEqual(1, data["totals"]["projects"])

        project = data["projects"][0]
        self.assertEqual("p-demo", project["id"])
        self.assertEqual("legacy-research", project["profile"])
        self.assertEqual(8, project["file_count"])

        records = project["records"]
        ids = {record["id"] for record in records}
        self.assertIn("q-mvp-001", ids)
        self.assertIn("a-mvp-001", ids)
        self.assertIn("c-0001", ids)
        self.assertIn("o-x", ids)
        self.assertIn("r-0001", ids)
        # 原 id + 域：q-0001 与 q-mvp-001 同前缀不同域，必须并存
        brief = [r for r in records if r["domain"] == "brief-inbox"]
        self.assertEqual(2, len(brief))
        self.assertEqual({"r-0001", "q-0001"}, {r["id"] for r in brief})

        types = {item["path"]: item["type"] for item in project["files"]}
        self.assertEqual("project-legacy", types["project.json"])
        self.assertEqual("record-cycle", types["research/cycle.json"])
        self.assertEqual("findings-claims", types["analysis/findings/claims.json"])
        self.assertEqual("outputs-registry", types["outputs/registry.json"])
        self.assertEqual("report-document", types["report/document.json"])
        self.assertEqual("asset-binary", types["logo.png"])

    def test_file_hashes_and_sizes_match_disk(self) -> None:
        self._build_project()
        project = scan(self.root)["projects"][0]
        by_path = {item["path"]: item for item in project["files"]}
        for rel, entry in by_path.items():
            self.assertEqual(_sha256(self.project / rel), entry["sha256"])
            self.assertEqual((self.project / rel).stat().st_size, entry["bytes"])

    def test_modern_project_profile_from_schema(self) -> None:
        _write_json(
            self.project / "project.json",
            {"id": "p-demo", "schema": "sa.workspace/1", "workspace_type": "synthesis"},
        )
        project = scan(self.root)["projects"][0]
        self.assertEqual("modern-synthesis", project["profile"])
        types = {item["path"]: item["type"] for item in project["files"]}
        self.assertEqual("project-workspace", types["project.json"])

    def test_parse_failure_is_tolerated_with_error_marker(self) -> None:
        self._build_project()
        (self.project / "analysis" / "findings" / "claims.json").write_text("{not json", encoding="utf-8")
        project = scan(self.root)["projects"][0]
        errors = [record for record in project["records"] if record["kind"] == "parse-error"]
        self.assertEqual(1, len(errors))
        self.assertIn("raw_base64", errors[0])
        self.assertEqual("analysis/findings/claims.json", errors[0]["source"])
        # 其他容器仍被解析，不中断整体
        self.assertTrue(any(record["kind"] == "cycle.question" for record in project["records"]))
        self.assertTrue(any(record["kind"] == "project" for record in project["records"]))

    def test_jsonl_line_failure_is_tolerated(self) -> None:
        self._build_project()
        (self.project / "search").mkdir()
        (self.project / "search" / "queries.jsonl").write_text(
            '{"ts":"t","tool":"x"}\nnot-json\n', encoding="utf-8"
        )
        project = scan(self.root)["projects"][0]
        kinds = [record["kind"] for record in project["records"]]
        self.assertEqual(1, kinds.count("search-query"))
        self.assertEqual(1, kinds.count("parse-error"))
        error = next(record for record in project["records"] if record["kind"] == "parse-error")
        self.assertIn("#line 2", error["source"])

    def test_project_ids_filter_and_missing_raises(self) -> None:
        self._build_project()
        other = self.root / "p-other"
        other.mkdir()
        _write_json(other / "project.json", {"id": "p-other"})
        data = scan(self.root, project_ids=["p-other"]).to_dict()
        self.assertEqual(["p-other"], [project["id"] for project in data["projects"]])
        with self.assertRaises(ValueError):
            scan(self.root, project_ids=["p-missing"])

    def test_git_head_fallback_is_read_only(self) -> None:
        self._build_project()
        git = self.project / ".git"
        (git / "refs" / "heads").mkdir(parents=True)
        (git / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
        (git / "refs" / "heads" / "master").write_text("a" * 40 + "\n", encoding="utf-8")
        project = scan(self.root)["projects"][0]
        self.assertEqual("a" * 40, project["git"]["head"])
        self.assertEqual("master", project["git"]["branch"])
        self.assertIsNone(project["git"]["worktree_dirty"])
        self.assertEqual(".git/HEAD", project["git"]["source"])

    def test_git_directory_is_not_scanned(self) -> None:
        self._build_project()
        git = self.project / ".git"
        git.mkdir()
        (git / "config").write_text("x", encoding="utf-8")
        project = scan(self.root)["projects"][0]
        self.assertFalse(any(item["path"].startswith(".git/") for item in project["files"]))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
