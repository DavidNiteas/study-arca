"""session / template CLI 端到端测试（P2.2 任务⑤）。

覆盖：
- `sa template register/list`：项目级与 arca 级注册、两级合并视图、骨架缺失即拒；
- `sa session new/list/show`：单行 JSON 回执、未注册模板拒绝（退出码 2）、坏卡告警；
- 与 P2.1 一致的输出纪律（单行 JSON、错误走 stderr + 退出码 2）。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from session_support import section, template_data

from study_arca.cli import main


class CliTestCase(unittest.TestCase):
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
        self.run_ok(["arca", "init", str(self.arca_root), "--name", "demo"])
        self.run_ok(["space", "create", str(self.arca_root), "--name", "research"])
        payload = self.run_ok(
            ["project", "new", str(self.space_root), "--title", "Demo", "--slug", "demo"]
        )
        self.project_root = self.space_root / payload["project_id"]
        self.project_id = payload["project_id"]
        self.files: list[Path] = []

    # -- 工具 ---------------------------------------------------------------

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_ok(self, argv: list[str]) -> dict:
        code, out, err = self.run_cli(argv)
        self.assertEqual(code, 0, err)
        return self.single_json(out)

    def single_json(self, text: str) -> dict:
        line = text.strip()
        self.assertEqual(line.count("\n"), 0, f"新 CLI 输出必须是单行 JSON：{line!r}")
        return json.loads(line)

    def write_template_file(self, data: dict | None = None, name: str = "template.json") -> Path:
        path = self.root / name
        path.write_text(json.dumps(data or template_data(), ensure_ascii=False), encoding="utf-8")
        self.files.append(path)
        return path

    def register(self, data: dict | None = None, target: Path | None = None, extra=()) -> dict:
        path = self.write_template_file(data, f"tpl-{len(self.files)}.json")
        return self.run_ok(
            ["template", "register", str(target or self.project_root), "--file", str(path), *extra]
        )


class TemplateCliTests(CliTestCase):
    def test_register_project_level_and_list(self):
        row = self.register()
        self.assertEqual(row["template_id"], "stl-demo")
        self.assertEqual(row["source"], "project")
        self.assertTrue((self.project_root / ".templates" / "stl-demo.1.json").is_file())

        listing = self.run_ok(["template", "list", str(self.project_root)])
        self.assertEqual(listing["levels"], ["project", "arca"])
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["templates"][0]["source"], "project")
        self.assertFalse(listing["templates"][0]["shadowed"])

    def test_register_arca_level_and_shadowed_view(self):
        arca_row = self.register(template_data(version="2"), target=self.arca_root)
        self.assertEqual(arca_row["source"], "arca")
        self.assertTrue((self.arca_root / "templates" / "stl-demo.2.json").is_file())
        self.register(template_data(version="1"))
        listing = self.run_ok(["template", "list", str(self.project_root)])
        by_source = {row["source"]: row for row in listing["templates"]}
        self.assertFalse(by_source["project"]["shadowed"])
        self.assertTrue(by_source["arca"]["shadowed"])

    def test_register_skeleton_gap_is_refused(self):
        data = template_data(
            sections=[
                item
                for item in template_data()["sections"]
                if item["part"] != "body"
            ]
        )
        path = self.write_template_file(data)
        code, out, err = self.run_cli(
            ["template", "register", str(self.project_root), "--file", str(path)]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("骨架", err)
        self.assertFalse((self.project_root / ".templates" / "stl-demo.1.json").exists())

    def test_register_duplicate_needs_force(self):
        self.register()
        path = self.write_template_file()
        code, _, err = self.run_cli(
            ["template", "register", str(self.project_root), "--file", str(path)]
        )
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        code, out, err = self.run_cli(
            ["template", "register", str(self.project_root), "--file", str(path), "--force"]
        )
        self.assertEqual(code, 0, err)

    def test_register_requires_file_and_valid_json(self):
        code, _, err = self.run_cli(["template", "register", str(self.project_root)])
        self.assertEqual(code, 2)
        self.assertIn("--file", err)
        broken = self.root / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        code, _, err = self.run_cli(
            ["template", "register", str(self.project_root), "--file", str(broken)]
        )
        self.assertEqual(code, 2)
        self.assertIn("不是合法 JSON", err)

    def test_list_reports_invalid_files(self):
        directory = self.project_root / ".templates"
        directory.mkdir(parents=True)
        (directory / "stl-broken.1.json").write_text("{oops", encoding="utf-8")
        listing = self.run_ok(["template", "list", str(self.project_root)])
        self.assertEqual(listing["templates"], [])
        self.assertEqual(len(listing["invalid"]), 1)


class SessionCliTests(CliTestCase):
    def test_new_returns_single_line_receipt_and_writes_tree(self):
        self.register()
        payload = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "演示会话", "--slug", "demo"]
        )
        self.assertEqual(payload["status"], "committed")
        self.assertEqual(payload["command"], "session new")
        self.assertRegex(payload["session_id"], r"^ses-\d{8}-demo$")
        session_dir = Path(payload["session_ref"])
        self.assertTrue((session_dir / "__page__.json").is_file())
        self.assertTrue((session_dir / "__files__" / "session.json").is_file())
        self.assertEqual(payload["template_version"], "1")

    def test_new_with_parent_creates_business_child_session(self):
        """P6.2a：`--parent` 把新 session 挂到父 session 下（直接持有，物理落点在父目录内）。"""

        self.register()
        parent = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "父会话", "--slug", "parent"]
        )
        child = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "子会话", "--slug", "child", "--parent", parent["session_ref"]]
        )
        parent_dir, child_dir = Path(parent["session_ref"]), Path(child["session_ref"])
        self.assertTrue(parent_dir in child_dir.parents)
        card = json.loads((child_dir / "__files__" / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(card["parent"], {"session_id": parent["session_id"], "mode": "direct"})
        # 子 session 仍进业务清单（不是组件，不透明）
        listing = self.run_ok(["session", "list", str(self.project_root)])
        self.assertEqual(listing["count"], 2)

    def test_new_with_parent_enforces_allowed_child_templates(self):
        self.register(template_data(template_id="stl-parent", allowed=["stl-only"]))
        self.register(template_data(template_id="stl-other"))
        parent = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-parent",
             "--title", "父", "--slug", "parent"]
        )
        code, out, err = self.run_cli(
            ["session", "new", str(self.project_root), "--template", "stl-other",
             "--title", "不该允许", "--slug", "nope", "--parent", parent["session_ref"]]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("不允许子模板", err)
        self.assertEqual(len(list(self.project_root.glob("ses-*nope"))), 0)

    def test_new_with_unknown_parent_fails_semantically(self):
        self.register()
        code, _, err = self.run_cli(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "子", "--slug", "child", "--parent", "ses-20260101-ghost"]
        )
        self.assertEqual(code, 2)
        self.assertIn("session 不存在", err)

    def test_new_with_unregistered_template_fails_semantically(self):
        code, out, err = self.run_cli(
            ["session", "new", str(self.project_root), "--template", "stl-ghost", "--title", "x", "--slug", "x"]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("未注册", err)
        self.assertEqual(list(self.project_root.glob("ses-*")), [])

    def test_new_requires_template_and_title(self):
        code, _, err = self.run_cli(["session", "new", str(self.project_root), "--title", "x"])
        self.assertEqual(code, 2)
        self.assertIn("--template", err)
        self.register()
        code, _, err = self.run_cli(
            ["session", "new", str(self.project_root), "--template", "stl-demo"]
        )
        self.assertEqual(code, 2)
        self.assertIn("--title", err)

    def test_list_and_show(self):
        self.register()
        created = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "甲会话", "--slug", "alpha"]
        )
        listing = self.run_ok(["session", "list", str(self.project_root)])
        self.assertEqual(listing["status"], "ok")
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["sessions"][0]["session_id"], created["session_id"])

        shown = self.run_ok(["session", "show", str(created["session_ref"])])
        self.assertEqual(shown["session_id"], created["session_id"])
        self.assertEqual(shown["lifecycle"], "active")
        self.assertEqual(len(shown["parts"]), 5)
        self.assertEqual(shown["card"]["schema"], "arca.session/1")

    def test_add_component_cli(self):
        """P3-5：组件挂载的 CLI 面（显式创建、透明、铁律报错）。"""

        self.register()
        host = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "宿主", "--slug", "host"]
        )
        self.register(
            {
                "schema": "arca.session-template/1",
                "id": "cmp-materials",
                "name": "材料库",
                "description": "组件",
                "version": "1",
                "entity_kind": "session",
                "role": "component",
                "component": True,
                "sections": [
                    section("abstract", "inline"),
                    section("body", "inline"),
                ],
            }
        )
        component = self.run_ok(
            ["session", "add-component", host["session_ref"],
             "--template", "cmp-materials", "--title", "材料库", "--slug", "lib"]
        )
        self.assertTrue(component["component"])
        self.assertNotIn("lifecycle_inputs", component["card"])
        listing = self.run_ok(["session", "list", str(self.project_root)])
        self.assertEqual([row["session_id"] for row in listing["sessions"]], [host["session_id"]])
        code, out, err = self.run_cli(["session", "suspend", component["session_ref"]])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("宿主", err)

    def test_show_by_id_from_project_directory(self):
        self.register()
        created = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "乙会话", "--slug", "beta"]
        )
        with contextlib.chdir(self.project_root):
            shown = self.run_ok(["session", "show", created["session_id"]])
        self.assertEqual(shown["session_id"], created["session_id"])

    def test_show_unknown_session_fails(self):
        code, out, err = self.run_cli(["session", "show", "ses-20261130-ghost"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("session", err)

    def test_list_warns_on_broken_card(self):
        self.register()
        self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "好的", "--slug", "good"]
        )
        broken = self.project_root / "ses-20261130-broken"
        (broken / "__files__").mkdir(parents=True)
        (broken / "__files__" / "session.json").write_text("{}", encoding="utf-8")
        code, out, err = self.run_cli(["session", "list", str(self.project_root)])
        self.assertEqual(code, 0)
        self.assertIn("[WARN]", err)
        self.assertEqual(self.single_json(out)["count"], 1)

    def test_new_inside_session_dir_prints_nested_info(self):
        """P3-6：在 session 目录内 new → INFO 说明没在父 session 下建。"""

        self.register()
        parent = self.run_ok(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "父", "--slug", "parent"]
        )
        parent_dir = Path(parent["session_ref"])
        with contextlib.chdir(parent_dir):
            code, out, err = self.run_cli(
                ["session", "new", str(self.project_root), "--template", "stl-demo",
                 "--title", "子", "--slug", "child"]
            )
        self.assertEqual(code, 0, err)
        child = self.single_json(out)
        self.assertIn("[INFO]", err)
        self.assertIn(parent["session_id"], err)
        self.assertIn("顶层 session", err)
        # 顶层建：目录直属项目，不在父 session 目录里
        self.assertEqual(Path(child["session_ref"]).parent, self.project_root)

    def test_new_outside_session_dir_has_no_nested_info(self):
        self.register()
        code, out, err = self.run_cli(
            ["session", "new", str(self.project_root), "--template", "stl-demo",
             "--title", "普通", "--slug", "plain"]
        )
        self.assertEqual(code, 0, err)
        self.assertNotIn("[INFO]", err)

    def test_duplicate_slug_fails(self):
        self.register()
        argv = ["session", "new", str(self.project_root), "--template", "stl-demo",
                "--title", "重复", "--slug", "dup"]
        self.run_ok(argv)
        code, _, err = self.run_cli(argv)
        self.assertEqual(code, 2)
        self.assertIn("已存在", err)


if __name__ == "__main__":
    unittest.main()
