"""`project new` 原子写 + 同日重名（P3.2 承接 P2.1 P3-10）。

口径（施工报告 §5）：

- **先建页、后写 record**，record 用 `tmp + os.replace` 原子落盘——失败状态下
  record 要么不存在、要么完整，**绝不出现半截 JSON「坏记录」**；
- record 写失败时**尽力回滚**刚建的根页（`RemovePage` + `save(prune=True)`），
  避免残留一个同名空页把重试挡死；
- 同日重名**保持拒绝**，报错带可用 `--slug <base>-2` 建议（不自动递增：同名项目必须由人区分身份）。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from session_support import FIXED_DATE

from study_arca import arca as arca_ops
from study_arca import refs
from study_arca.project import ProjectError


class ProjectNewAtomicTests(unittest.TestCase):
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

    def new(self, **kwargs) -> dict:
        return arca_ops.new_project(
            self.space_root, date=FIXED_DATE, cache_path=self.cache, **kwargs
        )

    def space_errors(self) -> list:
        from arca_wiki.adapters.filesystem import backend as wiki_backend

        return list(wiki_backend.load_space(str(self.space_root)).errors)

    def test_record_is_complete_json_and_no_tmp_left(self):
        payload = self.new(title="Demo", slug="demo")
        record_path = self.space_root / payload["project_id"] / "__record__.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        self.assertEqual(record["project_id"], payload["project_id"])
        self.assertEqual(record["root_page_id"], payload["root_page_id"])
        self.assertEqual(
            [path.name for path in record_path.parent.glob("*.tmp")],
            [],
            "原子写完成后不得残留 *.tmp",
        )

    def test_duplicate_slug_is_refused_with_suggestion(self):
        first = self.new(title="Demo", slug="demo")
        with self.assertRaises(arca_ops.ArcaError) as caught:
            self.new(title="Demo", slug="demo")
        message = str(caught.exception)
        self.assertIn(first["project_id"], message)
        self.assertIn("--slug demo-2", message)
        self.assertIn("不自动递增", message)

    def test_suggestion_skips_taken_suffixes(self):
        self.new(title="Demo", slug="demo")
        self.new(title="Demo", slug="demo-2")
        with self.assertRaises(arca_ops.ArcaError) as caught:
            self.new(title="Demo", slug="demo")
        self.assertIn("--slug demo-3", str(caught.exception))

    def test_record_failure_rolls_back_page(self):
        with patch.object(arca_ops, "_write_json_atomic", side_effect=OSError("disk full")):
            with self.assertRaises(arca_ops.ArcaError) as caught:
                self.new(title="Demo", slug="demo")
        message = str(caught.exception)
        self.assertIn("record 写入失败", message)
        self.assertIn("清理：成功", message)

        project_dir = self.space_root / "p-20261130-demo"
        self.assertFalse(project_dir.exists(), "失败后不得残留同名项目目录")
        self.assertEqual(self.space_errors(), [], "回滚后 Space 物理树必须仍然可用")
        listing = arca_ops.list_projects(self.space_root, cache_path=self.cache)
        self.assertEqual(listing["count"], 0)

        # 失败后可以原地重试（不被同名空页挡住）
        retry = self.new(title="Demo", slug="demo")
        self.assertEqual(retry["project_id"], "p-20261130-demo")

    def test_record_failure_leaves_no_record_anywhere(self):
        with patch.object(arca_ops, "_write_json_atomic", side_effect=OSError("boom")):
            with self.assertRaises(arca_ops.ArcaError):
                self.new(title="Demo", slug="demo")
        self.assertEqual(list(self.space_root.rglob("__record__.json")), [])
        self.assertEqual(list(self.space_root.rglob("*.tmp")), [])

    def test_cli_reports_duplicate_as_project_error(self):
        from io import StringIO
        from contextlib import redirect_stderr, redirect_stdout

        from study_arca.cli import main

        argv = ["project", "new", str(self.space_root), "--title", "Demo", "--slug", "demo"]
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(argv), 0, err.getvalue())

        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("--slug demo-2", err.getvalue())


if __name__ == "__main__":
    unittest.main()
