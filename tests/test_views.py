"""派生视图（P3.2 ④）：Space 根页索引 / 项目实体清单 / 收编覆盖矩阵。

护栏：

- **落点**：索引进 Space 根页正文、清单进项目根页正文（根页即索引，01 §2.2）；
- **幂等**：同一状态两次生成 → `content_sha256` 与磁盘字节都一致（无时间戳/无随机/排序固定）；
- **块外人工内容保留**：生成块用 H6 标记包住，手写导语不被吃掉；
- **只写一次块**：重复刷新不会堆出第二个生成块（find 到 markers 就替换）；
- **覆盖矩阵判定**：cites / 网络 refs / fork 三层信号各自独立可判；未引用的 session 保持未收编；
- **分层**：Space 根页生成块只写登记事实（名称/project_id/创建时间），不含任何业务词汇
  （实体计数/lifecycle/归档版本）；业务统计走 `project view --space`（只读、不落盘）；
- **A18**：覆盖矩阵是**只读视图**（整树字节不变），且 payload 明说不产出编排建议。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from narrative_support import NarrativeWorkspaceTest

from study_arca import views
from study_arca.cli import main
from study_arca.entity import _substrate as entity_substrate
from study_arca.network import ops as network_ops
from study_arca.session import archive as archive_mod


class BlockMergeConvergenceTests(unittest.TestCase):
    """P3.2 终修 P3-1：半截块的收敛契约（任何形态 → 下一次刷新回到单块）。"""

    NAME = "demo-block"
    BODY = "## 区块\n\n> 由命令刷新\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"

    def begin(self) -> str:
        return views._begin(self.NAME)

    def end(self) -> str:
        return views._end(self.NAME)

    def counts(self, text: str) -> tuple[int, int]:
        return text.count(self.begin()), text.count(self.end())

    def merge(self, text: str) -> str:
        return views.merge_block(text, self.NAME, self.BODY)

    def test_normal_state_is_byte_noop(self):
        text = f"人工导语\n\n{self.begin()}\n{self.BODY.rstrip()}\n{self.end()}\n\n尾注\n"
        self.assertEqual(self.merge(text), text, "正常状态必须是逐字节 no-op（幂等的基础）")

    def test_only_end_marker_converges_to_single_block(self):
        # 手工删掉 begin，只留 end（初审实测的无限堆块场景）
        text = (
            "人工导语\n\n## 区块\n\n> 由命令刷新\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
            f"{self.end()}\n\n尾注\n"
        )
        merged = self.merge(text)
        self.assertEqual(self.counts(merged), (1, 1))
        self.assertIn("人工导语", merged)
        self.assertIn("尾注", merged)
        self.assertEqual(
            merged.count("## 区块"), 1, "旧块正文残留必须与游离 end 一起清掉，只剩新块那一份"
        )

    def test_three_consecutive_refreshes_stay_single_block(self):
        text = (
            "人工导语\n\n## 区块\n\n> 由命令刷新\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
            f"{self.end()}\n\n尾注\n"
        )
        first = self.merge(text)
        self.assertEqual(self.counts(first), (1, 1))
        second = self.merge(first)
        third = self.merge(second)
        self.assertEqual(self.counts(second), (1, 1))
        self.assertEqual(self.counts(third), (1, 1))
        self.assertEqual(second, first, "收敛后不得再变化")
        self.assertEqual(third, first)
        self.assertIn("人工导语", third)
        self.assertIn("尾注", third)

    def test_only_begin_marker_converges(self):
        text = (
            "人工导语\n\n"
            f"{self.begin()}\n## 区块\n\n> 由命令刷新\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
            "\n尾注\n"
        )
        merged = self.merge(text)
        self.assertEqual(self.counts(merged), (1, 1))
        self.assertIn("人工导语", merged)
        self.assertIn("尾注", merged)
        self.assertEqual(merged.count("## 区块"), 1)

    def test_duplicate_blocks_collapse_to_first(self):
        block = f"{self.begin()}\n{self.BODY.rstrip()}\n{self.end()}\n"
        text = f"导语\n\n{block}\n中间人工\n\n{block}\n尾注\n"
        merged = self.merge(text)
        self.assertEqual(self.counts(merged), (1, 1))
        self.assertIn("导语", merged)
        self.assertIn("中间人工", merged)
        self.assertIn("尾注", merged)

    def test_whole_block_deleted_reappends_once(self):
        text = "人工导语\n\n尾注\n"
        merged = self.merge(text)
        self.assertEqual(self.counts(merged), (1, 1))
        self.assertEqual(self.merge(merged), merged)

    def test_plain_business_text_before_stray_marker_is_preserved(self):
        # 游离 end 前面是普通段落（不是生成物形状）→ 只删标记，正文不动
        text = f"人工导语第一段\n普通段落不应被当成残留\n{self.end()}\n尾注\n"
        merged = self.merge(text)
        self.assertEqual(self.counts(merged), (1, 1))
        self.assertIn("普通段落不应被当成残留", merged)


class ViewsLibraryTest(NarrativeWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.session_payload = self.new_session(title="会话甲", slug="a")
        self.session = self.entity_ref(self.session_payload)
        self.other = self.entity_ref(self.new_session(title="会话乙", slug="b"))
        self.section = self.entity_ref(
            self.new_entity(
                "section",
                title="第一节",
                slug="s1",
                cites=[{"kind": "session", "id": self.session.entity_id}],
            )
        )
        self.chapter = self.entity_ref(self.new_entity("chapter", title="第一章", slug="c1"))
        self.book = self.entity_ref(self.new_entity("book", title="书", slug="b1"))

    # -- 工具 ---------------------------------------------------------------

    def space(self):
        return self.project.space_ref

    def project_root_page_id(self) -> str:
        from study_arca import refs

        return refs.read_project_record(self.project.root)["root_page_id"]

    def space_root_page_id(self) -> str:
        model, _page_paths = entity_substrate.load_model(self.space())
        return model.root_page_id

    def page_text(self, page_id: str) -> str:
        model, _page_paths = entity_substrate.load_model(self.space())
        return model.pages[page_id].content

    def tree_bytes(self, root: Path) -> dict[str, bytes]:
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    def page_file(self, page_id: str) -> Path:
        model, page_paths = entity_substrate.load_model(self.space())
        relative = page_paths[page_id]
        return self.space().root / relative / "index.md"

    # -- Space 根页索引 -----------------------------------------------------

    def test_project_index_renders_registry_facts(self):
        payload = views.space_index(self.space())
        self.assertEqual(payload["status"], "committed")
        self.assertEqual(payload["command"], "project index")
        self.assertEqual(payload["count"], 1)
        row = payload["projects"][0]
        self.assertEqual(row["project_id"], self.project.project_id)
        self.assertEqual(row["name"], "Demo Project")
        self.assertTrue(row["created_at"], "索引只带登记事实：创建时间来自 record.json")
        self.assertNotIn("status_line", row, "业务统计列已从根页索引删除")
        self.assertNotIn("totals", row, "业务统计列已从根页索引删除")

        text = self.page_text(self.space_root_page_id())
        self.assertIn("###### sa:generated:space-index:begin", text)
        self.assertIn("###### sa:generated:space-index:end", text)
        self.assertIn(self.project.project_id, text)
        self.assertIn("Demo Project", text)
        self.assertIn(f"创建 {row['created_at'][:10]}", text)
        self.assertNotIn("个实体", text, "Space 根页不得出现实体计数")

    def test_project_index_does_not_scan_entities(self):
        """承载层索引只读 record.json：实体卡一次都不加载。"""

        with patch.object(
            views, "_entity_rows", side_effect=AssertionError("index 不应遍历实体")
        ):
            payload = views.space_index(self.space())
        self.assertEqual(payload["count"], 1)

    def test_project_index_block_has_no_business_vocabulary(self):
        """护栏：生成块内容不得含业务层词汇（Space = 承载层书架）。"""

        views.space_index(self.space())
        text = self.page_text(self.space_root_page_id())
        begin = views._begin(views.SPACE_INDEX_BLOCK)
        end = views._end(views.SPACE_INDEX_BLOCK)
        block = text[text.index(begin) + len(begin) : text.index(end)]
        lowered = block.lower()
        for word in (
            "active",
            "suspended",
            "archived",
            "lifecycle",
            "archive_versions",
            "by_lifecycle",
            "session",
            "section",
            "chapter",
            "book",
            "totals",
            "实体",
            "挂起",
            "归档",
            "活动",
            "生命周期",
        ):
            self.assertNotIn(word, lowered, f"Space 根页生成块出现业务词汇：{word!r}")
        self.assertIn("项目登记", block, "标题应表明这是登记清单")

    def test_project_index_is_idempotent(self):
        first = views.space_index(self.space())
        text_one = self.page_file(self.space_root_page_id()).read_bytes()
        second = views.space_index(self.space())
        text_two = self.page_file(self.space_root_page_id()).read_bytes()
        self.assertEqual(first["content_sha256"], second["content_sha256"])
        self.assertEqual(text_one, text_two, "同一状态两次生成必须字节一致")
        self.assertEqual(text_two.count(b"sa:generated:space-index:begin"), 1)

    def test_project_index_preserves_content_outside_block(self):
        entity_substrate.write_page_text(
            self.space(), page_id=self.space_root_page_id(), text="# 我的导语\n\n人工写的内容。\n"
        )
        views.space_index(self.space())
        first = self.page_text(self.space_root_page_id())
        views.space_index(self.space())
        second = self.page_text(self.space_root_page_id())
        self.assertIn("人工写的内容", first)
        self.assertEqual(first, second)
        self.assertEqual(second.count("sa:generated:space-index:begin"), 1)
        self.assertTrue(second.index("人工写的内容") < second.index("sa:generated:space-index:begin"))

    # -- 项目实体清单 -------------------------------------------------------

    def test_project_view_lists_all_four_kinds(self):
        payload = views.project_view(self.project)
        self.assertEqual(payload["count"], 5)
        self.assertEqual(
            payload["totals"]["by_kind"],
            {"session": 2, "section": 1, "chapter": 1, "book": 1},
        )
        text = self.page_text(self.project_root_page_id())
        for kind in ("session", "section", "chapter", "book"):
            self.assertIn(f"| {kind} |", text)
        self.assertIn(self.session.entity_id, text)
        self.assertIn(self.book.entity_id, text)
        self.assertIn("| **合计** | 5 |", text)

    def test_project_view_reports_lifecycle_and_versions(self):
        archive_mod.publish(self.section, note="拿去用")
        payload = views.project_view(self.project)
        row = next(item for item in payload["entities"] if item["kind"] == "section")
        self.assertEqual(row["lifecycle"], "archived")
        self.assertEqual(row["archive_versions"], 1)
        self.assertEqual(row["archive_current"], "v1")
        text = self.page_text(self.project_root_page_id())
        # P3.3 W12：已发布切片与生命周期分开说（旧文案 `归档 v1（共 1 版）· archived`）
        self.assertIn("已发布 v1（全部）｜ lifecycle: archived", text)
        self.assertNotIn("归档 v1（共 1 版）", text)

    def test_project_view_is_idempotent_and_keeps_manual_text(self):
        page_id = self.project_root_page_id()
        entity_substrate.write_page_text(
            self.space(), page_id=page_id, text="项目根页的人工说明。\n"
        )
        first = views.project_view(self.project)
        bytes_one = self.page_file(page_id).read_bytes()
        second = views.project_view(self.project)
        bytes_two = self.page_file(page_id).read_bytes()
        self.assertEqual(first["content_sha256"], second["content_sha256"])
        self.assertEqual(bytes_one, bytes_two)
        self.assertIn("项目根页的人工说明", bytes_two.decode("utf-8"))
        self.assertEqual(bytes_two.count(b"sa:generated:project-entities:begin"), 1)

    # -- Space 级业务汇总（只读；原根页索引的业务内容迁到这里） -------------

    def test_space_view_summarizes_business_state(self):
        report = views.space_view(self.space())
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["command"], "project view")
        self.assertEqual(report["scope"], "space")
        self.assertEqual(report["project_count"], 1)
        self.assertEqual(report["count"], 5)
        self.assertEqual(
            report["totals"]["by_kind"],
            {"session": 2, "section": 1, "chapter": 1, "book": 1},
        )
        row = report["projects"][0]
        self.assertEqual(row["project_id"], self.project.project_id)
        self.assertEqual(row["totals"]["total"], 5)
        self.assertIn("只读", report["note"])

    def test_space_view_aggregates_multiple_projects(self):
        from study_arca import arca as arca_ops

        arca_ops.new_project(self.space(), title="Empty", slug="empty")
        report = views.space_view(self.space())
        self.assertEqual(report["project_count"], 2)
        self.assertEqual(report["count"], 5, "空项目不改变实体总数")
        empty = next(item for item in report["projects"] if item["name"] == "Empty")
        self.assertEqual(empty["totals"]["total"], 0)

    def test_space_view_is_read_only_and_does_not_touch_root_page(self):
        before = self.tree_bytes(self.space().root)
        report = views.space_view(self.space())
        after = self.tree_bytes(self.space().root)
        self.assertEqual(before, after, "Space 级业务汇总是只读视图，不落盘")
        self.assertEqual(report["status"], "ok")
        self.assertNotIn(
            "sa:generated:space-index:begin",
            self.page_text(self.space_root_page_id()),
            "业务汇总不得写进承载层根页",
        )

    # -- 覆盖矩阵 -----------------------------------------------------------

    def test_coverage_matrix_marks_cited_sessions(self):
        report = views.coverage_matrix(self.project)
        self.assertEqual(report["sessions"], 2)
        self.assertEqual(report["covered"], 1)
        self.assertEqual(report["uncovered"], [self.other.entity_id])
        row = next(item for item in report["rows"] if item["session_id"] == self.session.entity_id)
        self.assertTrue(row["covered"])
        self.assertEqual(row["signals"]["cites"], [self.section.entity_id])
        self.assertIn("A18", report["note"])

    def test_coverage_matrix_counts_network_refs(self):
        network_ops.init_network(self.chapter)
        network_ops.add_node(
            self.chapter,
            type="structured",
            label="章节里的会话引用",
            refs=[{"kind": "session", "value": self.other.entity_id}],
        )
        report = views.coverage_matrix(self.project)
        row = next(item for item in report["rows"] if item["session_id"] == self.other.entity_id)
        self.assertTrue(row["covered"])
        self.assertEqual(row["signals"]["net_refs"], [self.chapter.entity_id])
        self.assertEqual(report["by_signal"]["net_refs"], 1)

    def test_coverage_matrix_counts_forks_with_version(self):
        from study_arca import refs as refs_mod

        network_ops.init_network(self.chapter)
        network_ops.init_network(self.session)
        network_ops.add_node(self.session, type="structured", label="结论节点")
        archive_mod.publish(self.session, note="v1")
        archive_mod.cite(self.chapter, refs_mod.ArchiveRef(self.session, "v1"))
        report = views.coverage_matrix(self.project)
        row = next(item for item in report["rows"] if item["session_id"] == self.session.entity_id)
        self.assertIn(f"{self.chapter.entity_id}@v1", row["signals"]["forks"])
        self.assertEqual(report["by_signal"]["forks"], 1)

    def test_project_view_recovers_from_orphan_end_marker(self):
        """端到端：手工删掉 begin 行后刷新一次收敛，且块外人工内容保留。"""

        page_id = self.project_root_page_id()
        views.project_view(self.project)
        path = self.page_file(page_id)
        original = path.read_text(encoding="utf-8")
        begin = views._begin(views.PROJECT_VIEW_BLOCK)
        end = views._end(views.PROJECT_VIEW_BLOCK)
        self.assertEqual(original.count(begin), 1)

        damaged = original.replace(begin + "\n", "") + "\n尾注（人工）\n"
        path.write_bytes(damaged.encode("utf-8"))

        payload = views.project_view(self.project)
        first = path.read_text(encoding="utf-8")
        self.assertEqual(first.count(begin), 1, "游离 end 必须收敛回单块")
        self.assertEqual(first.count(end), 1)
        self.assertIn("尾注（人工）", first)
        self.assertEqual(first.count("## 实体清单"), 1, "旧块正文残留必须清理")
        self.assertEqual(payload["count"], 5)

        views.project_view(self.project)
        views.project_view(self.project)
        final = path.read_text(encoding="utf-8")
        self.assertEqual(final.count(begin), 1)
        self.assertEqual(final.count(end), 1)
        self.assertEqual(final, first, "连续刷新不得再变")

    def test_project_index_reports_problems_key_like_project_view(self):
        """两视图 payload 口径对齐（P3.2 终修 P3-6）：都带 `problems`。

        注意：坏卡（手改字节）会让**整棵 Space 不可加载**，此时刷视图本就该拒绝写
        （`space_index` / `project_view` 会抛 SessionError）——这是正确行为，不是漏报。
        这里的 `problems` 只承载「树可加载、但个别卡业务校验不过」的少量情形。
        """

        index_payload = views.space_index(self.space())
        view_payload = views.project_view(self.project)
        self.assertIn("problems", index_payload)
        self.assertIn("problems", view_payload)
        self.assertEqual(index_payload["problems"], [])
        self.assertEqual(view_payload["problems"], [])

    def test_coverage_matrix_is_read_only(self):
        before = self.tree_bytes(self.space().root)
        report = views.coverage_matrix(self.project)
        after = self.tree_bytes(self.space().root)
        self.assertEqual(before, after, "覆盖矩阵是只读视图（A18）")
        self.assertEqual(report["status"], "ok")

    def test_coverage_without_any_narrative_layer(self):
        from study_arca import arca as arca_ops
        from study_arca import refs

        payload = arca_ops.new_project(self.space(), title="Empty Project", slug="empty")
        project = refs.resolve_project(str(self.space().root / payload["project_id"]))
        report = views.coverage_matrix(project)
        self.assertEqual(report["sessions"], 0)
        self.assertEqual(report["covered"], 0)
        self.assertEqual(report["rows"], [])


class ViewsCliTest(unittest.TestCase):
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

    def test_project_index_cli(self):
        payload = self.run_ok(["project", "index", str(self.space_root)])
        self.assertEqual(payload["command"], "project index")
        self.assertEqual(payload["count"], 1)
        text = (self.space_root / "index.md").read_text(encoding="utf-8")
        self.assertIn("sa:generated:space-index:begin", text)

    def test_project_view_and_coverage_cli(self):
        view = self.run_ok(["project", "view", str(self.project_root)])
        self.assertEqual(view["command"], "project view")
        self.assertEqual(view["count"], 0)

        code, out, err = self.run_cli(["project", "coverage", str(self.project_root)])
        self.assertEqual(code, 0, err)
        report = self.single_json(out)
        self.assertEqual(report["command"], "project coverage")
        self.assertEqual(report["sessions"], 0)
        self.assertIn("覆盖矩阵", err)

    def test_project_view_space_cli(self):
        code, out, err = self.run_cli(
            ["project", "view", "--space", str(self.space_root)]
        )
        self.assertEqual(code, 0, err)
        report = self.single_json(out)
        self.assertEqual(report["command"], "project view")
        self.assertEqual(report["scope"], "space")
        self.assertEqual(report["project_count"], 1)
        self.assertEqual(report["count"], 0)
        self.assertIn("业务汇总", err)

    def test_project_view_space_rejects_project_ref_together(self):
        code, _out, err = self.run_cli(
            ["project", "view", str(self.project_root), "--space", str(self.space_root)]
        )
        self.assertEqual(code, 2)
        self.assertIn("不可同时给出", err)

    def test_space_flag_is_view_only(self):
        code, _out, err = self.run_cli(
            ["project", "index", str(self.space_root), "--space", str(self.space_root)]
        )
        self.assertEqual(code, 2)
        self.assertIn("只用于", err)


if __name__ == "__main__":
    unittest.main()
