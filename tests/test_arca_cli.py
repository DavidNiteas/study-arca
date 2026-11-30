"""arca / space / project CLI 端到端 + 旧入口处置测试（P2.1 任务③④）。

覆盖：
- `sa arca init` → `sa space create` → `sa project new/list` 端到端（单行 JSON 输出）；
- arca.json / record.json 的 schema 与字段（**无 kind**、**无 v0 逻辑子树**）；
- `sa new` 别名：弃用提示 + 语义转发；
- 8 个无等价旧入口：调用即报错（退出码 1）+ 指引文案。
"""

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from study_arca.cli import DEPRECATED_NO_EQUIVALENT, main


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cfg" / "spaces.json"
        self.env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(self.cache)}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_cli(self, argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def single_json(self, text: str):
        line = text.strip()
        self.assertEqual(line.count("\n"), 0, f"新 CLI 输出必须是单行 JSON：{line!r}")
        return json.loads(line)

    def make_arca(self, name="demo"):
        arca_root = self.root / "arca"
        code, out, err = self.run_cli(["arca", "init", str(arca_root), "--name", name])
        self.assertEqual(code, 0, err)
        return arca_root, self.single_json(out)

    def make_space(self, arca_root, name="research"):
        code, out, err = self.run_cli(["space", "create", str(arca_root), "--name", name])
        self.assertEqual(code, 0, err)
        return self.single_json(out)


class ArcaInitTests(CliTestCase):
    def test_arca_init_creates_json_and_home_space(self):
        arca_root, payload = self.make_arca("demo")
        self.assertEqual(payload["arca_id"], "arca_demo")
        self.assertEqual(payload["status"], "committed")
        meta = json.loads((arca_root / "arca.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["schema"], "sa.arca/1")
        self.assertEqual(meta["members"], [{"name": "home", "path": "home"}])
        self.assertTrue((arca_root / "home" / ".wiki" / "space.json").is_file())
        # 本机短名缓存可重建、非权威
        cache = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertEqual(cache["schema"], "sa.spaces-cache/1")
        self.assertIn("home", cache["spaces"])

    def test_arca_init_is_explicit_and_refuses_double_init(self):
        arca_root, _ = self.make_arca()
        code, out, err = self.run_cli(["arca", "init", str(arca_root)])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("已是 arca", err)

    def test_arca_init_refuses_non_empty_dir_without_force(self):
        target = self.root / "busy"
        target.mkdir()
        (target / "keep.txt").write_text("x", encoding="utf-8")
        code, _, err = self.run_cli(["arca", "init", str(target)])
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        code, _, err = self.run_cli(["arca", "init", str(target), "--force"])
        self.assertEqual(code, 0, err)
        self.assertTrue((target / "keep.txt").is_file(), "force 不得删除既有内容")

    def test_arca_id_prefix_completion_from_directory_name(self):
        _, payload = self.make_arca("My Research Arca")
        self.assertEqual(payload["arca_id"], "arca_my-research-arca")


class SpaceCreateTests(CliTestCase):
    def test_space_create_registers_member_and_cache(self):
        arca_root, _ = self.make_arca()
        payload = self.make_space(arca_root)
        self.assertEqual(payload["short_name"], "research")
        self.assertEqual(payload["space_id"], "space_research")
        self.assertTrue((arca_root / "research" / ".wiki" / "space.json").is_file())
        meta = json.loads((arca_root / "arca.json").read_text(encoding="utf-8"))
        self.assertIn({"name": "research", "path": "research"}, meta["members"])
        cache = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertEqual(cache["spaces"]["research"], str(arca_root / "research"))

    def test_space_create_rejects_duplicate_short_name(self):
        arca_root, _ = self.make_arca()
        self.make_space(arca_root)
        code, _, err = self.run_cli(["space", "create", str(arca_root), "--name", "research"])
        self.assertEqual(code, 2)
        self.assertIn("已登记同名 Space", err)

    def test_space_create_rejects_path_outside_arca(self):
        arca_root, _ = self.make_arca()
        outside = self.root / "elsewhere"
        code, _, err = self.run_cli(
            ["space", "create", str(arca_root), "--name", "ext", "--path", str(outside)]
        )
        self.assertEqual(code, 2)
        self.assertIn("arca 根内", err)
        self.assertFalse((outside / ".wiki").exists())


class ProjectCliTests(CliTestCase):
    def setUp(self):
        super().setUp()
        self.arca_root, _ = self.make_arca()
        self.space_root = self.arca_root / "research"
        self.make_space(self.arca_root)

    def test_project_new_writes_minimal_record_and_root_page(self):
        code, out, err = self.run_cli(
            ["project", "new", str(self.space_root), "--title", "Demo Project", "--slug", "demo"]
        )
        self.assertEqual(code, 0, err)
        payload = self.single_json(out)
        project_id = payload["project_id"]
        self.assertRegex(project_id, r"^p-\d{8}-demo$")
        project_root = self.space_root / project_id
        record = json.loads((project_root / "record.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(record),
            {"schema", "project_id", "name", "space_id", "root_page_id", "created_at", "legacy"},
        )
        self.assertEqual(record["schema"], "sa.project/1")
        self.assertEqual(record["space_id"], "space_research")
        self.assertFalse(record["legacy"])
        self.assertNotIn("kind", record, "A17：kind 退役，不得写进 record.json")
        # 最小根页：有 page.json/index.md，但没有 v0 逻辑子树模板
        self.assertTrue((project_root / "page.json").is_file())
        self.assertTrue((project_root / "index.md").is_file())
        self.assertFalse((project_root / "01-Brief").exists(), "v0 逻辑子树模板已废（01 §2.9）")

    def test_project_list_reports_projects(self):
        self.run_cli(["project", "new", str(self.space_root), "--title", "A", "--slug", "aaa"])
        self.run_cli(["project", "new", str(self.space_root), "--title", "B", "--slug", "bbb"])
        code, out, err = self.run_cli(["project", "list", str(self.space_root)])
        self.assertEqual(code, 0, err)
        payload = self.single_json(out)
        self.assertEqual(payload["count"], 2)
        self.assertEqual([row["name"] for row in payload["projects"]], ["A", "B"])

    def test_project_new_derives_stable_slug_for_non_ascii_title(self):
        code, _, err = self.run_cli(["project", "new", str(self.space_root), "--title", "中文标题"])
        # 中文标题走稳定哈希 slug，仍是合法 project_id
        self.assertEqual(code, 0, err)

    def test_project_new_without_title_is_usage_error(self):
        code, _, err = self.run_cli(["project", "new", str(self.space_root)])
        self.assertEqual(code, 2)
        self.assertIn("--title", err)


class LegacyEntryTests(CliTestCase):
    def test_sa_new_forwards_to_project_new(self):
        self.arca_root, _ = self.make_arca()
        self.make_space(self.arca_root)
        space_root = self.arca_root / "research"
        code, out, err = self.run_cli(
            ["new", "legacyproj", "--title", "Legacy Proj", "--root", str(space_root)]
        )
        self.assertEqual(code, 0, err)
        payload = self.single_json(out)
        self.assertEqual(payload["command"], "project new")
        self.assertIn("[DEPRECATED]", err)
        self.assertIn("sa project new", err)
        projects = [p for p in space_root.iterdir() if (p / "record.json").is_file()]
        self.assertEqual(len(projects), 1)

    def test_sa_new_program_flag_is_gone(self):
        code, out, err = self.run_cli(["new", "x", "--program", str(self.root)])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("语义已消解", err)

    def test_eight_deprecated_entries_hard_fail_with_guidance(self):
        self.assertEqual(len(DEPRECATED_NO_EQUIVALENT), 8)
        target = str(self.root / "ignored")
        argv_by_entry = {
            "program init": ["program", "init", target],
            "program attach": ["program", "attach", target],
            "program set-distribution": ["program", "set-distribution", target],
            "program clone": ["program", "clone", target],
            "program bundle": ["program", "bundle", target],
            "report archive": ["report", "archive", target, "--id", "rpt-1", "--before", "v1.0"],
            "report archive --verify": [
                "report", "archive", target, "--id", "rpt-1", "--before", "v1.0", "--verify",
            ],
            "render pptx": ["render", "pptx", target],
        }
        self.assertEqual(set(argv_by_entry), set(DEPRECATED_NO_EQUIVALENT))
        for entry, argv in argv_by_entry.items():
            with self.subTest(entry=entry):
                code, out, err = self.run_cli(argv)
                self.assertEqual(code, 1, f"{entry} 应硬失败")
                self.assertEqual(out, "")
                self.assertIn("已废弃", err)
                self.assertIn(entry, err)


if __name__ == "__main__":
    unittest.main()
