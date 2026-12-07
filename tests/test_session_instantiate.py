"""instantiate（模板 → Page 子树 + 卡）与 session 只读查询测试（P2.2 任务④）。

护栏：
- `page_policy` 三形态各自展开正确（inline 落根页 section / own-page 独立子页 / sub-pages 容器）；
- 卡落 `__files__/session.json`，parts 指向真实 Page，**卡不复制正文**；
- 未注册模板拒用（语义错误，不是崩溃）；
- **版本钉住**：模板升版后既有实例卡/Page 不变，新实例用新版本；
- 嵌套直接持有：子 session 目录在父目录内、卡记 `parent.mode=direct`；
- 生命周期三态 + resume 端到端（改输入 → 派生变化）。
"""

from __future__ import annotations

import unittest
from pathlib import Path

from session_support import FIXED_DATE, SessionWorkspaceTest, section, template_data

from study_arca import refs
from study_arca.session import _substrate
from study_arca.session import card as card_mod
from study_arca.session import instantiate as instantiate_mod
from study_arca.session import lifecycle
from study_arca.session import query
from study_arca.session.errors import SessionError


class MinimalTemplateTests(SessionWorkspaceTest):
    """最简 session = 一页（全部内容 inline）。"""

    def test_single_page_session_has_no_section_pages(self):
        self.register(
            template_data(
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.goal", "inline"),
                    section("body.progress", "inline"),
                    section("body.conclusions", "inline"),
                ]
            )
        )
        payload = self.instantiate(template_id="stl-demo", title="演示会话", slug="demo")
        session_dir = self.project_root / "ses-20261130-demo"
        self.assertTrue((session_dir / "__page__.json").is_file())
        self.assertTrue((session_dir / "__index__.md").is_file())
        self.assertEqual([child.name for child in session_dir.iterdir() if child.is_dir()], ["__files__"])
        body = (session_dir / "__index__.md").read_text(encoding="utf-8")
        for title in ("摘要", "正文", "目标与意图", "规划与进展", "结论与产出"):
            self.assertIn(f"## {title}（待填）", body)
        for part in card_mod.SKELETON_PARTS:
            descriptor = payload["card"]["parts"][part]
            self.assertEqual(descriptor["page_id"], payload["root_page_id"])
            self.assertEqual(descriptor["section"], part)


class PagePolicyExpansionTests(SessionWorkspaceTest):
    """三形态各自展开（同一模板里同时出现三种）。"""

    def setUp(self) -> None:
        super().setUp()
        # P3.0：sub_template 在实例化时必须可解析（硬拒未注册），先注册被引用的轮次模板
        self.register(template_data(template_id="stl-round", name="调研轮次"))
        self.register(
            template_data(
                sections=[
                    section("abstract", "inline", description="一页以内说清前因后果"),
                    section("body", "inline"),
                    section("body.goal", "inline"),
                    section("body.progress", "sub-pages", sub_template="stl-round"),
                    section("body.conclusions", "own-page"),
                    section("archive", "own-page"),
                ]
            )
        )
        self.payload = self.instantiate(template_id="stl-demo", title="调研会话", slug="survey")
        self.session_dir = self.project_root / "ses-20261130-survey"

    def test_tree_layout(self):
        self.assertTrue((self.session_dir / "__index__.md").is_file())
        self.assertTrue((self.session_dir / "__files__" / "session.json").is_file())
        self.assertTrue((self.session_dir / "progress" / "__page__.json").is_file())
        self.assertTrue((self.session_dir / "progress" / "__index__.md").is_file())
        self.assertTrue((self.session_dir / "conclusions" / "__page__.json").is_file())
        self.assertTrue((self.session_dir / "archive" / "__page__.json").is_file())

    def test_inline_sections_land_in_root_page(self):
        body = (self.session_dir / "__index__.md").read_text(encoding="utf-8")
        self.assertIn("## 摘要（待填）", body)
        self.assertIn("## 目标与意图（待填）", body)
        self.assertIn("一页以内说清前因后果", body)  # 模板级指引

    def test_own_page_and_container_placeholders(self):
        conclusions = (self.session_dir / "conclusions" / "__index__.md").read_text(encoding="utf-8")
        self.assertIn("（待填）结论与产出", conclusions)
        progress = (self.session_dir / "progress" / "__index__.md").read_text(encoding="utf-8")
        self.assertIn("子 session 承载", progress)
        self.assertIn("stl-round", progress)

    def test_card_parts_point_at_real_pages(self):
        card = card_mod.load_card(self.session_ref(self.payload))
        self.assertEqual(card["parts"]["abstract"]["section"], "abstract")
        self.assertEqual(card["parts"]["body.goal"]["section"], "body.goal")
        self.assertEqual(card["parts"]["body.progress"]["section"], None)
        model, page_paths = _substrate.load_model(refs.resolve_space(str(self.space_root)))
        for part, descriptor in card["parts"].items():
            self.assertIn(descriptor["page_id"], model.pages, part)
        self.assertEqual(page_paths[card["parts"]["body.conclusions"]["page_id"]],
                         "p-20261130-demo/ses-20261130-survey/conclusions")

    def test_card_is_file_authoritative_and_content_free(self):
        card = card_mod.load_card(self.session_ref(self.payload))
        self.assertEqual(card["schema"], "arca.session/1")
        self.assertLessEqual(set(card), set(card_mod.CARD_KEYS))
        self.assertEqual(card["template_id"], "stl-demo")
        self.assertEqual(card["template_version"], "1")
        self.assertEqual(card["lifecycle_inputs"], {"suspended_at": None})
        # 卡里没有正文：所有 part 描述符只有 page_id/section
        for descriptor in card["parts"].values():
            self.assertEqual(set(descriptor), {"page_id", "section"})
        manifest = self.read_json(self.session_dir / "__files__" / "manifest.json")
        self.assertEqual([item["path"] for item in manifest["files"]], ["session.json"])

    def test_payload_reports_pages_and_parts(self):
        self.assertEqual(self.payload["session_id"], "ses-20261130-survey")
        self.assertEqual(self.payload["template_source"], "project")
        roles = [page["role"] for page in self.payload["pages"]]
        self.assertEqual(roles.count("session-root"), 1)
        self.assertEqual(
            [page["part"] for page in self.payload["pages"] if page["role"] == "section"],
            ["body.progress", "body.conclusions", "archive"],
        )
        for part, row in self.payload["parts"].items():
            self.assertTrue(row["path"].startswith("p-20261130-demo/ses-20261130-survey"), part)


class DisciplineGuardTests(SessionWorkspaceTest):
    def test_unregistered_template_is_refused(self):
        with self.assertRaises(SessionError) as ctx:
            self.instantiate(template_id="stl-nowhere", title="x", slug="x")
        self.assertIn("未注册", str(ctx.exception))
        self.assertFalse((self.project_root / "ses-20261130-x").exists())

    def test_template_from_arca_level_is_usable(self):
        self.register(template_data(name="arca 级"), level="arca")
        payload = self.instantiate(template_id="stl-demo", title="用 arca 模板", slug="arca-tpl")
        self.assertEqual(payload["template_source"], "arca")

    def test_duplicate_slug_is_rejected(self):
        self.register()
        self.instantiate(template_id="stl-demo", title="一", slug="same")
        with self.assertRaises(SessionError):
            self.instantiate(template_id="stl-demo", title="二", slug="same")

    def test_empty_title_rejected(self):
        self.register()
        with self.assertRaises(SessionError):
            self.instantiate(template_id="stl-demo", title="   ", slug="blank")

    def test_non_ascii_title_gets_stable_slug(self):
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="中文标题")
        self.assertRegex(payload["session_id"], r"^ses-20261130-[a-z0-9][a-z0-9-]*$")


class VersionPinningTests(SessionWorkspaceTest):
    """模板新版本注册后旧实例不受影响（01 §2.9 / §5.2）。"""

    def test_old_instance_survives_new_template_version(self):
        self.register(template_data(version="1"))
        old = self.instantiate(template_id="stl-demo", title="旧实例", slug="old")
        old_dir = Path(old["session_ref"])
        old_card_bytes = (old_dir / "__files__" / "session.json").read_bytes()

        self.register(
            template_data(
                version="2",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.goal", "own-page"),
                    section("body.progress", "own-page"),
                    section("body.conclusions", "own-page"),
                ],
            )
        )
        new = self.instantiate(template_id="stl-demo", title="新实例", slug="new")

        self.assertEqual(old["template_version"], "1")
        self.assertEqual(new["template_version"], "2")
        self.assertEqual((old_dir / "__files__" / "session.json").read_bytes(), old_card_bytes)
        self.assertFalse((old_dir / "goal").exists(), "旧实例的 Page 树不随模板演进改写")
        self.assertTrue((Path(new["session_ref"]) / "goal").is_dir())

    def test_explicit_version_pin(self):
        self.register(template_data(version="1"))
        self.register(template_data(version="2"))
        payload = self.instantiate(
            template_id="stl-demo", title="钉旧版", slug="pinned", template_version="1"
        )
        self.assertEqual(payload["template_version"], "1")

    def test_card_keeps_template_identity(self):
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="实例", slug="ident")
        card = card_mod.load_card(self.session_ref(payload))
        self.assertEqual((card["template_id"], card["template_version"]), ("stl-demo", "1"))


class NestedDirectTests(SessionWorkspaceTest):
    """直接持有：子 session 在父 Page 树内（reference 模式留 P2.3）。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(
            template_data(
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.goal", "inline"),
                    section("body.progress", "sub-pages", sub_template="stl-round"),
                    section("body.conclusions", "own-page"),
                ],
                allowed=["stl-round"],
            )
        )
        self.register(
            template_data(
                template_id="stl-round",
                name="调研轮次",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.goal", "inline"),
                    section("body.progress", "own-page"),
                    section("body.conclusions", "own-page"),
                ],
            ),
            level="arca",
        )
        self.parent = self.instantiate(template_id="stl-demo", title="父会话", slug="parent")

    def test_child_lives_inside_parent_tree(self):
        child = instantiate_mod.add_child_session(
            self.session_ref(self.parent), template_id="stl-round", title="第一轮", slug="round-1",
            date=FIXED_DATE,
        )
        child_dir = Path(child["session_ref"])
        parent_dir = Path(self.parent["session_ref"])
        # 直接持有 = 子 session 物理目录在父 session 目录内（父模板声明 sub-pages 时挂在部分页下）
        self.assertTrue(parent_dir in child_dir.parents)
        self.assertEqual(child_dir.name, "ses-20261130-round-1")
        self.assertEqual(child["card"]["parent"], {"session_id": "ses-20261130-parent", "mode": "direct"})
        card = card_mod.load_card(refs.SessionRef(child["session_id"], self.project, child_dir))
        self.assertEqual(card["parent"]["mode"], "direct")

    def test_child_attaches_under_declared_sub_pages_part(self):
        child = instantiate_mod.add_child_session(
            self.session_ref(self.parent), template_id="stl-round", title="第一轮", slug="round-1",
            date=FIXED_DATE,
        )
        progress_page = self.parent["parts"]["body.progress"]["page_id"]
        model, _paths = instantiate_mod._substrate.load_model(refs.resolve_space(str(self.space_root)))
        child_root = model.pages[child["root_page_id"]]
        self.assertEqual(child_root.parent_id, progress_page)

    def test_parent_allowed_child_templates_enforced(self):
        self.register(
            template_data(template_id="stl-other", name="其它会话"),
            level="arca",
        )
        with self.assertRaises(SessionError) as ctx:
            instantiate_mod.add_child_session(
                self.session_ref(self.parent), template_id="stl-other", title="不该允许", slug="nope",
                date=FIXED_DATE,
            )
        self.assertIn("不允许子模板", str(ctx.exception))

    def test_child_session_id_unique_across_project(self):
        instantiate_mod.add_child_session(
            self.session_ref(self.parent), template_id="stl-round", title="第一轮", slug="same",
            date=FIXED_DATE,
        )
        with self.assertRaises(SessionError) as ctx:
            self.instantiate(template_id="stl-demo", title="顶层同 id", slug="same")
        self.assertIn("已存在", str(ctx.exception))

    def test_registered_child_template_missing_is_refused(self):
        with self.assertRaises(SessionError):
            instantiate_mod.add_child_session(
                self.session_ref(self.parent), template_id="stl-round", title="第一轮", slug="r",
                date=FIXED_DATE, template_version="7",
            )


class QueryTests(SessionWorkspaceTest):
    def test_list_includes_nested_and_reports_fields(self):
        self.register()
        self.instantiate(template_id="stl-demo", title="甲", slug="a")
        self.instantiate(template_id="stl-demo", title="乙", slug="b")
        payload = query.list_sessions(self.project)
        self.assertEqual(payload["count"], 2)
        self.assertEqual([row["session_id"] for row in payload["sessions"]],
                         ["ses-20261130-a", "ses-20261130-b"])
        row = payload["sessions"][0]
        self.assertEqual(row["lifecycle"], "active")
        self.assertEqual(row["template_id"], "stl-demo")

    def test_list_warns_on_broken_card_without_aborting(self):
        self.register()
        self.instantiate(template_id="stl-demo", title="好的", slug="good")
        broken = self.project_root / "ses-20261130-broken"
        (broken / "__files__").mkdir(parents=True)
        (broken / "__files__" / "session.json").write_text("{}", encoding="utf-8")

        import contextlib
        import io

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            payload = query.list_sessions(self.project)
        self.assertEqual(payload["count"], 1)
        self.assertIn("[WARN]", err.getvalue())
        self.assertIn("session.json", err.getvalue())

    def test_show_reports_parts_lifecycle_and_card(self):
        self.register(
            template_data(
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("body.goal", "inline"),
                    section("body.progress", "own-page"),
                    section("body.conclusions", "own-page"),
                ]
            )
        )
        created = self.instantiate(template_id="stl-demo", title="展示", slug="show")
        payload = query.show_session(self.session_ref(created))
        self.assertEqual(payload["lifecycle"], "active")
        self.assertEqual(payload["card"], created["card"])
        parts = {row["part"]: row for row in payload["parts"]}
        self.assertEqual(parts["body.progress"]["path"],
                         "p-20261130-demo/ses-20261130-show/progress")
        self.assertEqual(parts["body.progress"]["page_title"], "规划与进展")

    def test_show_warns_on_missing_part_page(self):
        """P3-4：卡内 part 落点不在 Page 树里 → stderr 告警但不中断 show。"""

        self.register()
        created = self.instantiate(template_id="stl-demo", title="缺页", slug="gap")
        session = self.session_ref(created)
        card = card_mod.load_card(session)
        card["parts"]["body.goal"] = {"page_id": "page_missing", "section": None}
        card_mod.write_card(session, card)

        import contextlib
        import io

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            payload = query.show_session(session)
        self.assertIn("[WARN]", err.getvalue())
        self.assertIn("body.goal", err.getvalue())
        self.assertIn("page_missing", err.getvalue())
        rows = {row["part"]: row for row in payload["parts"]}
        self.assertIsNone(rows["body.goal"]["path"])
        self.assertEqual(payload["session_id"], created["session_id"])

    def test_lifecycle_round_trip_through_card_file(self):
        self.register()
        created = self.instantiate(template_id="stl-demo", title="挂起", slug="susp")
        session = self.session_ref(created)
        card = card_mod.load_card(session)
        suspended = lifecycle.with_suspended(card, at="2026-11-30T04:00:00+00:00")
        card_mod.write_card(session, suspended)
        self.assertEqual(query.show_session(session)["lifecycle"], "suspended")
        resumed = lifecycle.with_resumed(card_mod.load_card(session))
        card_mod.write_card(session, resumed)
        self.assertEqual(query.show_session(session)["lifecycle"], "active")


if __name__ == "__main__":
    unittest.main()
