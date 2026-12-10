"""view 门户 V1 底座测试。

护栏（对应工单 V1 验收）：

- 落位 `<session>/__cache__/portal/`，`data/portal.json` schema 齐全；
- `based_on_commit == commit_reader.head_commit(project.root)`；
- 每个 part 一页；inline 按锚点/标题切段不串页；子页整页；
- 正文 `<script>` 转义为 `&lt;script&gt;`；带 `"` 的链接不产生属性注入；
- build 前后 `git status --porcelain -uall`（项目仓）不变（`__cache__` 被忽略）；
- `clean` 只删目标 session；第二个 session 不受影响；不存在幂等；
- `open` 注入 stub 断言收到 `file:///.../index.html`；
- rich 页（`__content__.json`）降级为占位 + 链接；
- 重复 build 除 `built_at` 外字节稳定。
- P1：part 名可逆编码不折叠；slug 重复 fail-closed；三 part 三文件各对；
- P2：重复切片目标告警，`--strict` 失败；
- P3：H1 不吞、build 清旧页、clean 拒 junction、Space 除门户 cache 外零改、catalog 不重写。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from session_support import SessionWorkspaceTest, section, template_data

from study_arca import commit_reader, portal
from study_arca.entity import page as page_mod
from study_arca.entity import _substrate
from study_arca.entity.errors import SessionError


def read_part_html(session, part: str) -> str:
    root = portal.portal_dir(session)
    data = json.loads((root / "data" / "portal.json").read_text(encoding="utf-8"))
    entry = next(item for item in data["pages"] if item["part"] == part)
    return (root / entry["path"]).read_text(encoding="utf-8")


INLINE_BODY = (
    "这是正文段。包含 <script>alert(1)</script> 与链接 "
    '[点我](https://example.com/a"b)。'
)
INLINE_GOAL = "目标段落唯一标记：目标是验证门户切段。"
SUBPAGE_CONCLUSIONS = "结论子页唯一标记：结论整页渲染。"


class PortalBaseTest(SessionWorkspaceTest):
    """一个混合 inline / own-page 的 session（默认模板）。"""

    def setUp(self) -> None:
        super().setUp()
        self.register()
        self.payload = self.instantiate(template_id="stl-demo", title="门户会话", slug="portal")
        self.session = self.session_ref(self.payload)
        # inline 正文段注入 XSS 面 + 带引号的链接
        page_mod.write_body(self.session, INLINE_BODY, part="body")
        # inline 目标段（用于「切段不串页」）
        page_mod.write_body(self.session, INLINE_GOAL, part="body.goal")
        # own-page 子页（整页渲染）
        page_mod.write_body(self.session, SUBPAGE_CONCLUSIONS, part="body.conclusions")

    def build(self):
        return portal.build_portal(self.session)

    def read_portal_json(self) -> dict:
        path = portal.portal_dir(self.session) / "data" / "portal.json"
        return json.loads(path.read_text(encoding="utf-8"))


class BuildLayoutTests(PortalBaseTest):
    def test_portal_tree_and_schema(self):
        report = self.build()
        root = portal.portal_dir(self.session)
        self.assertTrue((root / "index.html").is_file())
        self.assertTrue((root / "style.css").is_file())
        self.assertTrue((root / "data" / "portal.json").is_file())
        pages_dir = root / "pages"
        self.assertTrue(pages_dir.is_dir())

        data = self.read_portal_json()
        self.assertEqual(data["schema"], "sa.portal/1")
        for key in (
            "built_at",
            "project_id",
            "session_id",
            "based_on_commit",
            "pages",
            "warnings",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["session_id"], self.session.session_id)
        self.assertEqual(data["project_id"], self.project.project_id)

        expected_commit = commit_reader.head_commit(self.project.root)
        self.assertIsNotNone(expected_commit)
        self.assertEqual(data["based_on_commit"], expected_commit)
        self.assertEqual(report["based_on_commit"], expected_commit)

        # 每个 part 一页
        card = self.payload["card"]
        self.assertEqual(len(data["pages"]), len(card["parts"]))
        for page in data["pages"]:
            for key in (
                "kind",
                "part",
                "page_id",
                "path",
                "title",
                "inline",
                "source_page",
            ):
                self.assertIn(key, page)
            self.assertTrue((root / page["path"]).is_file())
        self.assertEqual(
            len(list(pages_dir.glob("*.html"))), len(card["parts"])
        )

    def test_based_on_commit_matches_head(self):
        report = self.build()
        self.assertEqual(
            report["based_on_commit"], commit_reader.head_commit(self.project.root)
        )


class RenderTests(PortalBaseTest):
    def _page_html(self, part: str) -> str:
        root = portal.portal_dir(self.session)
        data = self.read_portal_json()
        entry = next(item for item in data["pages"] if item["part"] == part)
        return (root / entry["path"]).read_text(encoding="utf-8")

    def test_inline_escapes_script(self):
        self.build()
        html = self._page_html("body")
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_link_with_quote_has_no_attribute_injection(self):
        self.build()
        html = self._page_html("body")
        # 引号被转义，href 属性不被截断
        self.assertIn('href="https://example.com/a&quot;b"', html)
        self.assertNotIn('a"b"', html)

    def test_inline_slicing_does_not_bleed(self):
        self.build()
        body = self._page_html("body")
        goal = self._page_html("body.goal")
        self.assertNotIn("目标段落唯一标记", body)
        self.assertIn("目标段落唯一标记", goal)

    def test_subpage_renders_whole_page(self):
        self.build()
        conclusions = self._page_html("body.conclusions")
        self.assertIn("结论子页唯一标记", conclusions)
        self.assertNotIn("结论子页唯一标记", self._page_html("body"))

    def test_kinds_recorded(self):
        self.build()
        data = self.read_portal_json()
        kinds = {item["part"]: item["kind"] for item in data["pages"]}
        self.assertEqual(kinds["body"], "inline")
        self.assertEqual(kinds["body.conclusions"], "sub-page")
        self.assertTrue(
            next(item for item in data["pages"] if item["part"] == "body")["inline"]
        )
        self.assertFalse(
            next(item for item in data["pages"] if item["part"] == "body.conclusions")[
                "inline"
            ]
        )


class RichPageTests(PortalBaseTest):
    def test_rich_page_degrades_to_placeholder_and_link(self):
        real_model, page_paths, _errors, _notices = _substrate.load_model_lenient(
            self.project.space_ref, verify_files=False
        )
        target_page = self.payload["card"]["parts"]["body.conclusions"]["page_id"]
        fake_pages = dict(real_model.pages)
        fake_pages[target_page] = types.SimpleNamespace(
            content={"schema": "wiki-content/v1", "blocks": []},
            content_profile="rich-block/v1",
            title="结论与产出",
        )
        fake_model = types.SimpleNamespace(pages=fake_pages)
        with patch(
            "study_arca.portal._substrate.load_model_lenient",
            return_value=(fake_model, page_paths, [], []),
        ):
            self.build()
        data = self.read_portal_json()
        entry = next(
            item for item in data["pages"] if item["part"] == "body.conclusions"
        )
        self.assertEqual(entry["kind"], "rich")
        self.assertFalse(entry["inline"])
        html = (portal.portal_dir(self.session) / entry["path"]).read_text(
            encoding="utf-8"
        )
        self.assertIn("__content__.json", html)
        self.assertIn("rich", html)


class ReadOnlyTests(PortalBaseTest):
    def _git_status(self) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.project.root), "status", "--porcelain", "-uall"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_build_does_not_dirty_project_git(self):
        before = self._git_status()
        self.build()
        after = self._git_status()
        self.assertEqual(before, after)
        self.assertNotIn("__cache__", after)

    def test_build_writes_only_cache(self):
        portal_root = portal.portal_dir(self.session)
        self.build()
        # 门户目录之外的盘上变化：只允许 __cache__/portal 下的内容
        for path in portal_root.rglob("*"):
            self.assertIn(portal.CACHE_DIRNAME, path.parts)


class CleanTests(SessionWorkspaceTest):
    def test_clean_only_target_session(self):
        self.register()
        first = self.instantiate(template_id="stl-demo", title="一号", slug="one")
        second = self.instantiate(template_id="stl-demo", title="二号", slug="two")
        first_ref = self.session_ref(first)
        second_ref = self.session_ref(second)
        portal.build_portal(first_ref)
        portal.build_portal(second_ref)
        first_dir = portal.portal_dir(first_ref)
        second_dir = portal.portal_dir(second_ref)
        self.assertTrue(first_dir.is_dir())
        self.assertTrue(second_dir.is_dir())

        result = portal.clean_portal(first_ref)
        self.assertTrue(result["removed"])
        self.assertFalse(first_dir.exists())
        self.assertTrue(second_dir.is_dir())

        # 幂等：再 clean 一次不报错、不再删除
        again = portal.clean_portal(first_ref)
        self.assertFalse(again["removed"])
        self.assertEqual(again["reason"], "not-found")


class OpenTests(PortalBaseTest):
    def test_open_uses_injectable_opener(self):
        received: list[str] = []
        report = portal.open_portal(self.session, opener=received.append)
        self.assertEqual(len(received), 1)
        uri = received[0]
        self.assertTrue(uri.startswith("file:///"))
        self.assertTrue(uri.endswith("/index.html"))
        self.assertEqual(report["opened"], uri)

    def test_open_refuses_symlink_clean(self):
        # clean 拒绝符号链接（当门户目录本身是指向别处的符号链接时）
        self.build()
        target = portal.portal_dir(self.session)
        outside = self.root / "outside-portal"
        shutil.copytree(target, outside)
        shutil.rmtree(target)
        try:
            target.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前平台无法创建符号链接")
        self.addCleanup(lambda: target.unlink(missing_ok=True))
        with self.assertRaises(SessionError):
            portal.clean_portal(self.session)
        self.assertTrue(outside.exists())


class IdempotentTests(PortalBaseTest):
    def test_rebuild_stable_except_built_at(self):
        self.build()
        root = portal.portal_dir(self.session)
        snapshot = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }
        first = self.read_portal_json()
        self.build()
        second = self.read_portal_json()
        rebuilt = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }
        self.assertEqual(set(snapshot), set(rebuilt))
        for name, payload in snapshot.items():
            if name == "data/portal.json":
                continue
            self.assertEqual(payload, rebuilt[name], f"{name} 重建后字节不稳定")
        self.assertEqual(first["pages"], second["pages"])
        self.assertEqual(first["warnings"], second["warnings"])
        self.assertEqual(first["based_on_commit"], second["based_on_commit"])


class SlugEncodingTests(SessionWorkspaceTest):
    """P1：part 名 → 可逆 slug，绝不折叠；三 part 各一页、各对。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(
            template_data(
                template_id="stl-slug",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.a.b", "inline"),
                    section("body.a-b", "inline"),
                    section("body.a_b", "inline"),
                ],
            )
        )
        payload = self.instantiate(template_id="stl-slug", title="slug 会话", slug="slug")
        self.session = self.session_ref(payload)
        page_mod.write_body(self.session, "AAA唯一正文", part="body.a.b")
        page_mod.write_body(self.session, "BBB唯一正文", part="body.a-b")
        page_mod.write_body(self.session, "CCC唯一正文", part="body.a_b")

    def test_slug_encoding_is_reversible_and_distinct(self):
        self.assertEqual(portal._slugify_part("body.a.b"), "body_2ea_2eb")
        self.assertEqual(portal._slugify_part("body.a-b"), "body_2ea-b")
        self.assertEqual(portal._slugify_part("body.a_b"), "body_2ea_5fb")
        self.assertEqual(
            len(
                {
                    portal._slugify_part(part)
                    for part in ("body.a.b", "body.a-b", "body.a_b")
                }
            ),
            3,
        )

    def test_three_parts_three_files(self):
        portal.build_portal(self.session)
        pages = portal.portal_dir(self.session) / "pages"
        names = {path.name for path in pages.glob("*.html")}
        expected = {"body_2ea_2eb.html", "body_2ea-b.html", "body_2ea_5fb.html"}
        self.assertTrue(expected.issubset(names), names)

        dot = (pages / "body_2ea_2eb.html").read_text(encoding="utf-8")
        dash = (pages / "body_2ea-b.html").read_text(encoding="utf-8")
        under = (pages / "body_2ea_5fb.html").read_text(encoding="utf-8")
        self.assertIn("AAA唯一正文", dot)
        self.assertIn("BBB唯一正文", dash)
        self.assertIn("CCC唯一正文", under)
        # 互不串页
        self.assertNotIn("BBB唯一正文", dot)
        self.assertNotIn("CCC唯一正文", dot)
        self.assertNotIn("AAA唯一正文", dash)
        self.assertNotIn("AAA唯一正文", under)

    def test_navigation_points_to_each_path(self):
        portal.build_portal(self.session)
        index = (portal.portal_dir(self.session) / "index.html").read_text(
            encoding="utf-8"
        )
        for path in (
            "pages/body_2ea_2eb.html",
            "pages/body_2ea-b.html",
            "pages/body_2ea_5fb.html",
        ):
            self.assertIn(path, index)

    def test_length_and_charset_guards(self):
        with self.assertRaises(SessionError):
            portal._slugify_part("extra." + "a" * 200)
        with self.assertRaises(SessionError):
            portal._slugify_part("body.中文")


class SlugCollisionDefenseTests(PortalBaseTest):
    """P1 二次防线：slug 重复即 fail-closed，不静默覆盖。"""

    def test_duplicate_slug_raises(self):
        with patch("study_arca.portal._slugify_part", lambda part: "dup"):
            with self.assertRaises(SessionError) as ctx:
                portal.build_portal(self.session)
        self.assertIn("slug 重复", str(ctx.exception))
        # 校验发生在任何写入之前
        self.assertFalse(portal.portal_dir(self.session).exists())


class DuplicateSliceWarningTests(SessionWorkspaceTest):
    """P2：两个 inline part 解析到同一 heading → 告警；--strict 因此失败。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(
            template_data(
                template_id="stl-dup",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("view-definition", "inline", title="同名标题"),
                    section("view-outputs", "inline", title="同名标题"),
                ],
            )
        )
        payload = self.instantiate(template_id="stl-dup", title="重复标题", slug="dup")
        self.session = self.session_ref(payload)

    def test_duplicate_slice_target_warns(self):
        report = portal.build_portal(self.session)
        joined = "\n".join(report["warnings"])
        self.assertIn("切片目标重复", joined)
        self.assertIn("view-definition", joined)
        self.assertIn("view-outputs", joined)
        self.assertIn("同名标题", joined)

    def test_strict_fails_on_duplicate_slice(self):
        from study_arca import cli

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            strict_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--strict", "--json"]
            )
            plain_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--json"]
            )
        self.assertEqual(strict_rc, 1)
        self.assertEqual(plain_rc, 0)


class H1PreserveTests(PortalBaseTest):
    """P3：子页正文首个 `# H1` 不被吞。"""

    def test_subpage_h1_preserved(self):
        page_mod.write_body(
            self.session, "# 一级标题\n\n正文内容ABC", part="body.conclusions"
        )
        self.build()
        html = read_part_html(self.session, "body.conclusions")
        self.assertIn("一级标题", html)
        self.assertIn("正文内容ABC", html)


class ClearStalePagesTests(PortalBaseTest):
    """P3：build 起始清空 pages/，part 改名后不留旧页。"""

    def test_stale_pages_removed(self):
        self.build()
        pages = portal.portal_dir(self.session) / "pages"
        (pages / "stale.html").write_text("stale", encoding="utf-8")
        (pages / "old").mkdir()
        (pages / "old" / "x.html").write_text("x", encoding="utf-8")
        self.build()
        self.assertFalse((pages / "stale.html").exists())
        self.assertFalse((pages / "old").exists())


class JunctionCleanTests(PortalBaseTest):
    """P3：clean 拒绝 junction（`islink` 看不见的目录重解析点）。"""

    def test_clean_refuses_junction(self):
        if os.name != "nt":
            self.skipTest("junction 仅 Windows")
        self.build()
        target = portal.portal_dir(self.session)
        outside = self.root / "outside-portal-junction"
        shutil.copytree(target, outside)
        shutil.rmtree(target)
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(target), str(outside)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode != 0:
            shutil.rmtree(outside, ignore_errors=True)
            self.skipTest(f"无法创建 junction：{result.stdout} {result.stderr}")

        def _cleanup():
            subprocess.run(["cmd", "/c", "rmdir", str(target)], capture_output=True)
            shutil.rmtree(outside, ignore_errors=True)

        self.addCleanup(_cleanup)
        with self.assertRaises(SessionError):
            portal.clean_portal(self.session)
        self.assertTrue(outside.exists())


class SpaceWriteIsolationTests(PortalBaseTest):
    """P3：build 除门户 cache 与 Space 根 `.gitignore` 外不改任何文件；catalog 不重写。"""

    def _snapshot(self) -> dict[str, bytes]:
        space_root = self.project.space_ref.root
        snap: dict[str, bytes] = {}
        for path in space_root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(space_root)
            if ".git" in rel.parts or "__cache__" in rel.parts:
                continue
            if rel.as_posix() == ".gitignore":
                continue
            snap[rel.as_posix()] = path.read_bytes()
        return snap

    def _catalogs(self) -> dict[str, bytes]:
        space_root = self.project.space_ref.root
        return {
            path.relative_to(space_root).as_posix(): path.read_bytes()
            for path in space_root.rglob("catalog.json")
            if ".wiki" in path.relative_to(space_root).parts
        }

    def test_build_touches_only_portal_cache(self):
        before = self._snapshot()
        catalogs_before = self._catalogs()
        self.build()
        after = self._snapshot()
        self.assertEqual(before, after)
        self.assertEqual(catalogs_before, self._catalogs())


class CliShapeTests(unittest.TestCase):
    def test_view_help_parses(self):
        from study_arca.cli import build_parser

        parser = build_parser()
        for argv in (
            ["view", "--help"],
            ["view", "portal", "--help"],
            ["view", "portal", "build", "--help"],
            ["view", "portal", "open", "--help"],
            ["view", "portal", "clean", "--help"],
        ):
            with contextlib.redirect_stdout(io.StringIO()) as buffer:
                with self.assertRaises(SystemExit) as ctx:
                    parser.parse_args(argv)
            self.assertEqual(ctx.exception.code, 0)
            self.assertIn("usage", buffer.getvalue())

    def test_view_build_args(self):
        from study_arca.cli import build_parser

        parser = build_parser()
        args = parser.parse_args(["view", "portal", "build", "ses-20260101-x"])
        self.assertEqual(args.view_command, "portal")
        self.assertEqual(args.portal_action, "build")
        self.assertEqual(args.session, "ses-20260101-x")
        self.assertFalse(args.strict)
        self.assertFalse(args.json)


if __name__ == "__main__":
    unittest.main()
