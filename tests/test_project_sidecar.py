"""项目 Page 目录侧车约定（P2.4 任务④，承接 P2.1 初审 D4，白名单口径）。

护栏：

- `record.json` / `.templates` 是项目 Page 目录里**允许**的非 Page 条目——承载层仍报
  `page_dir_unexpected_entry`（观察级），业务层把它归类为预期噪音并计数（噪声实测）；
- 预期外条目 → `[WARN]` 且进 `notices.unexpected`（不假装看不见）；
- 快照不含 `record.json`（语义投影只有 pages/files/relations/aliases）；
- 删 Page 场景：record 还在但没有 page.json → 列出孤儿记录并给出恢复路径（不再以
  「下次 load 报 missing_page_meta」的形式静默烂掉）。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from study_arca import arca as arca_ops
from study_arca import refs


class ProjectSidecarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(self.cache)}, clear=False)
        env.start()
        self.addCleanup(env.stop)

        self.arca_root = self.root / "arca"
        self.space_root = self.arca_root / "research"
        arca_ops.init_arca(self.arca_root, name="demo", cache_path=self.cache)
        arca_ops.create_space(self.arca_root, name="research", cache_path=self.cache)
        payload = arca_ops.new_project(
            self.space_root, title="Demo", slug="demo", date=datetime(2026, 11, 30)
        )
        self.project_root = self.space_root / payload["project_id"]

    def list_projects(self) -> tuple[dict, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            payload = arca_ops.list_projects(self.space_root)
        return payload, err.getvalue()

    def test_record_json_is_expected_sidecar_noise(self):
        payload, err = self.list_projects()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(
            [notice["code"] for notice in payload["notices"]["expected_sidecar"]],
            ["page_dir_unexpected_entry"],
        )
        self.assertEqual(
            [notice["subject"] for notice in payload["notices"]["expected_sidecar"]],
            [f"{self.project_root.name}/record.json"],
        )
        self.assertEqual(payload["notices"]["unexpected"], [], "白名单内不报预期外条目")
        self.assertEqual(payload["orphans"], [])
        self.assertEqual(payload["sidecar_whitelist"], [".templates", "record.json"])
        self.assertEqual(payload["structure_errors"], [])
        self.assertNotIn("[WARN]", err, "预期侧车噪声不该刷 WARN")
        # 噪声实测：每个项目目录恰好 1 条（record.json；.templates 被点号规则跳过）
        self.assertEqual(len(payload["notices"]["expected_sidecar"]), 1)

    def test_templates_dir_stays_out_of_notice_noise(self):
        (self.project_root / ".templates").mkdir()
        payload, _err = self.list_projects()
        self.assertEqual(len(payload["notices"]["expected_sidecar"]), 1)
        self.assertEqual(payload["notices"]["unexpected"], [])

    def test_unexpected_entry_is_reported(self):
        (self.project_root / "stray.txt").write_text("x", encoding="utf-8")
        payload, err = self.list_projects()
        subjects = [notice["subject"] for notice in payload["notices"]["unexpected"]]
        self.assertEqual(subjects, [f"{self.project_root.name}/stray.txt"])
        self.assertIn("[WARN]", err)

    def test_project_row_reports_page_and_root_page_health(self):
        payload, _err = self.list_projects()
        row = payload["projects"][0]
        self.assertTrue(row["page_present"])
        self.assertTrue(row["root_page_ok"])

    def test_orphan_record_without_page_is_reported(self):
        orphan_dir = self.space_root / "p-20260101-gone"
        orphan_dir.mkdir()
        record = {
            "schema": refs.PROJECT_SCHEMA,
            "project_id": "p-20260101-gone",
            "name": "Gone",
            "space_id": refs.space_id_at(self.space_root),
            "root_page_id": "page_gone",
            "created_at": "2026-01-01T00:00:00+00:00",
            "legacy": False,
        }
        (orphan_dir / "record.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        payload, err = self.list_projects()
        kinds = [orphan["kind"] for orphan in payload["orphans"]]
        self.assertIn("record_without_page", kinds)
        self.assertIn("[WARN]", err)
        self.assertIn("孤儿项目记录", err)
        # 列表不中断：健康项目仍在
        self.assertEqual(payload["count"], 2)
        # 且整棵 Space 的坏结构被如实给出（不是静默）
        codes = [item["code"] for item in payload["structure_errors"]]
        self.assertIn("missing_page_meta", codes)

    def test_root_page_missing_is_reported(self):
        record = refs.read_project_record(self.project_root)
        record["root_page_id"] = "page_ghost"
        (self.project_root / "record.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        payload, err = self.list_projects()
        self.assertEqual([orphan["kind"] for orphan in payload["orphans"]], ["root_page_missing"])
        self.assertIn("root_page_missing", err)

    def test_snapshot_does_not_include_record_json(self):
        from arca_wiki.actions import snapshot_into_store
        from arca_wiki.store import FilesystemStore

        record = refs.read_project_record(self.project_root)
        store = FilesystemStore.open(str(self.space_root))
        document, record_row, _result = snapshot_into_store(
            store,
            str(self.space_root),
            label="sidecar-probe",
            trigger="test",
            subtree=record["root_page_id"],
        )
        semantics = document.semantics
        filenames = [entry["filename"] for entry in semantics["files"]]
        self.assertNotIn("record.json", filenames, "record.json 不是 Page 结构对象，不进语义投影")
        self.assertTrue(
            all("record.json" not in page["title"] for page in semantics["pages"])
        )
        self.assertEqual(record_row.scope, f"subtree:{record['root_page_id']}")


if __name__ == "__main__":
    unittest.main()
