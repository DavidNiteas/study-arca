"""P3.3 入口层修复批（W1–W12）的护栏：Page 原语 / 无模板编排 / 归档选择 / 助手 / 日期。

设计权威：`research/p33-business-walkthrough.md` §4（W1–W12 原文）+ 01 §2.10；本批任务书
的三条用户裁定（W1 从 Page 层实现 + session 透传 / W2 现在打通 / W3 修机制不绕行）。

覆盖：
- W1 `attach_file`（Page 级原语）+ 同名更新 + 大文件 + 受管哈希一致 + 材料段联动；
- W3 `section/chapter/book new` 无模板（元类骨架）+ 卡 schema 演进 + 带模板不回归；
- W4 `write_body`（受管写 + revision 冲突）；
- W8 `archive --nodes` 显式节点集；
- W9 `is_component_card` / `is_component_ref` 公开助手；
- W11 CLI `--date`（四级对称）；
- W12 归档摘要两维度文案；
- W7 `network lint` 孤立 gap info。
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from session_support import FIXED_DATE, SessionWorkspaceTest, section, template_data

from study_arca import refs
from study_arca.cli import main
from study_arca.entity import _substrate as entity_substrate
from study_arca.entity import attach_file, is_component_card, is_component_ref, write_body
from study_arca.entity import archive as archive_mod
from study_arca.entity import card as entity_card
from study_arca.entity import check as check_mod
from study_arca.entity import kinds
from study_arca.entity.errors import ArchiveError, CardError, NarrativeError, SessionError
from study_arca.narrative import instantiate as narrative_instantiate
from study_arca.network import lint as network_lint
from study_arca.network import ops as network_ops

#: 材料特征片段（与 builtin ftl-material 同形态的最小版）
FTL_MATERIAL = {
    "schema": "arca.session-template/1",
    "id": "ftl-mat",
    "name": "材料",
    "description": "材料特征（测试用最小版）。",
    "version": "1",
    "entity_kind": "session",
    "role": "feature",
    "tag": "material",
    "sections": [
        {
            "part": "materials",
            "required": True,
            "page_policy": "inline",
            "title": "材料",
        }
    ],
}

#: 话题 ⊕ 材料组合入口（测试用）
MATERIAL_ENTRY = {
    "schema": "arca.session-template/1",
    "id": "stp-mat",
    "name": "带料话题",
    "description": "话题 ⊕ 材料（测试用最小版）。",
    "version": "1",
    "entity_kind": "session",
    "role": "entry",
    "tag": "topic",
    "features": ["ftl-mat@1"],
    "sections": [
        {"part": "abstract", "required": True, "page_policy": "inline"},
        {"part": "body", "required": True, "page_policy": "inline"},
    ],
}


def _root_page_text(session: refs.SessionRef) -> str:
    model, _paths = entity_substrate.load_model(session.project_ref.space_ref)
    page_id = entity_substrate.owner_page_id(
        session.project_ref.space_ref, _paths, session.root
    )
    return model.pages[page_id].content


class AttachFileTests(SessionWorkspaceTest):
    """W1：Page 层挂载原语（entity.attach_file）+ 材料段联动。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(FTL_MATERIAL)
        self.register(MATERIAL_ENTRY)
        payload = self.instantiate(
            template_id="stp-mat", title="带料话题", slug="with-material"
        )
        self.session = self.session_ref(payload)
        self.payload = payload

    def _write_source(self, name: str, data: bytes) -> Path:
        path = self.root / "sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_attach_returns_identity_and_keeps_managed_hash(self):
        source = self._write_source("data.json", b'{"k": 1}\n')
        receipt = attach_file(self.session, source)

        self.assertTrue(receipt["file_id"].startswith("file_"))
        self.assertEqual(receipt["size"], source.stat().st_size)
        self.assertEqual(
            receipt["sha256"], __import__("hashlib").sha256(source.read_bytes()).hexdigest()
        )
        self.assertTrue((self.session.root / "files" / "data.json").is_file())
        # 受管写一致：load_space 不报 hash mismatch（能 load 即无结构错误）
        model, _paths = entity_substrate.load_model(self.session.project_ref.space_ref)
        record = next(
            item for item in model.files.values() if item.file_id == receipt["file_id"]
        )
        self.assertEqual(record.sha256, receipt["sha256"])
        self.assertEqual(record.filename, "data.json")
        manifest = json.loads(
            (self.session.root / "files" / "manifest.json").read_text(encoding="utf-8")
        )
        declared = {item["path"] for item in manifest["files"]}
        self.assertIn("data.json", {Path(p).name for p in declared})

    def test_attach_auto_registers_materials_paragraph(self):
        source = self._write_source("evidence.pdf", b"%PDF-1.7 test")
        receipt = attach_file(self.session, source)
        self.assertTrue(receipt["materials_registered"], receipt)
        text = _root_page_text(self.session)
        self.assertIn("{#materials}", text)
        self.assertIn("`evidence.pdf`", text)
        self.assertIn(receipt["sha256"][:12], text)
        report = check_mod.check_entity(self.session)
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_attach_same_name_updates_single_record(self):
        first = attach_file(self.session, self._write_source("dup.json", b"one"))
        second = attach_file(self.session, self._write_source("dup.json", b"two-two"))

        self.assertTrue(second["updated"])
        self.assertEqual(first["file_id"], second["file_id"])
        model, _paths = entity_substrate.load_model(self.session.project_ref.space_ref)
        same_name = [
            item for item in model.files.values() if item.filename == "dup.json"
        ]
        self.assertEqual(len(same_name), 1)
        self.assertEqual(same_name[0].sha256, second["sha256"])
        # 材料段不重复登记（同文件名但 sha 变了会再登记一次；这里缺省登记了第一条）
        text = _root_page_text(self.session)
        self.assertEqual(text.count("`dup.json`"), 1)

    def test_attach_large_file(self):
        big = b"x" * 2_000_000
        receipt = attach_file(self.session, self._write_source("big.bin", big))
        self.assertEqual(receipt["size"], len(big))
        self.assertEqual(receipt["media_type"], "application/octet-stream")
        # M2 新语义：已知二进制扩展名 → blob，落 Page 自持对象区
        self.assertEqual(receipt["classification"]["kind"], "blob")
        self.assertEqual(receipt["storage"], "objects")
        model, _paths = entity_substrate.load_model(self.session.project_ref.space_ref)
        record = next(item for item in model.files.values() if item.file_id == receipt["file_id"])
        self.assertEqual(record.storage, "objects")
        object_path = (
            self.session.root
            / "files"
            / "objects"
            / record.sha256[:2]
            / record.sha256[2:4]
            / record.sha256
        )
        self.assertEqual(object_path.read_bytes(), big)
        # M2：objects 条目不再写 files/<path> 物化副本
        self.assertFalse((self.session.root / "files" / "big.bin").exists())

    def test_attach_to_explicit_page(self):
        model, paths = entity_substrate.load_model(self.session.project_ref.space_ref)
        root_page = entity_substrate.owner_page_id(
            self.session.project_ref.space_ref, paths, self.session.root
        )
        receipt = attach_file(
            self.session,
            self._write_source("on-root.txt", b"hello"),
            name="renamed.txt",
            page_id=root_page,
        )
        self.assertEqual(receipt["page_id"], root_page)
        self.assertEqual(receipt["filename"], "renamed.txt")
        self.assertTrue((self.session.root / "files" / "renamed.txt").is_file())

    def test_attach_missing_source_is_rejected(self):
        with self.assertRaises(SessionError):
            attach_file(self.session, self.root / "nope.bin")


class AttachPathResolutionTests(SessionWorkspaceTest):
    """P2-1 终修：回执 `path` 按**目标页**实际落点拼（own-page / 跨实体 --page 同源）。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(
            template_data(
                template_id="stl-own",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("conclusions", "own-page"),
                ],
            )
        )
        payload = self.instantiate(template_id="stl-own", title="子页挂载", slug="own-page")
        self.session = self.session_ref(payload)
        self.payload = payload

    def _source(self, name: str, data: bytes) -> Path:
        path = self.root / "sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_attach_to_own_page_returns_existing_path(self):
        page_id = self.payload["parts"]["conclusions"]["page_id"]
        receipt = attach_file(
            self.session, self._source("sub.dat", b"payload"), page_id=page_id
        )
        path = Path(receipt["path"])
        self.assertTrue(path.is_file(), f"回执 path 不存在：{path}")
        self.assertEqual(path, self.session.root / "conclusions" / "files" / "sub.dat")
        self.assertNotEqual(path, self.session.root / "files" / "sub.dat")
        # 受管写一致：能 load 且该文件在目标页名下
        model, _paths = entity_substrate.load_model(self.session.project_ref.space_ref)
        record = next(item for item in model.files.values() if item.file_id == receipt["file_id"])
        self.assertEqual(record.owner_page_id, page_id)

    def test_attach_cross_entity_page_returns_existing_path(self):
        other = self.instantiate(
            template_id="stl-own", title="另一宿主", slug="other-host"
        )
        other_root = Path(other["entity_ref"])
        other_page = other["parts"]["conclusions"]["page_id"]
        receipt = attach_file(
            self.session,
            self._source("cross.dat", b"cross"),
            name="cross.dat",
            page_id=other_page,
        )
        path = Path(receipt["path"])
        self.assertTrue(path.is_file(), f"回执 path 不存在：{path}")
        self.assertTrue(path.is_relative_to(other_root), path)
        self.assertEqual(path, other_root / "conclusions" / "files" / "cross.dat")


class PrefixDerivationTests(SessionWorkspaceTest):
    """P3-2 收紧：id 前缀只由入口模板的**根标签**派生（features 不参与）。"""

    FTL_TASK = {
        "schema": "arca.session-template/1",
        "id": "ftl-task",
        "name": "任务",
        "description": "任务三段（测试用最小版）。",
        "version": "1",
        "entity_kind": "session",
        "role": "feature",
        "tag": "task",
        "sections": [
            section("goal", "inline"),
            section("progress", "inline"),
            section("conclusions", "inline"),
        ],
    }

    def _entry(self, template_id: str, tag: str) -> dict:
        return {
            "schema": "arca.session-template/1",
            "id": template_id,
            "name": template_id,
            "description": "前缀派生测试",
            "version": "1",
            "entity_kind": "session",
            "role": "entry",
            "tag": tag,
            "features": ["ftl-task@1"],
            "sections": [
                section("abstract", "inline"),
                section("body", "inline"),
            ],
        }

    def setUp(self) -> None:
        super().setUp()
        self.register(self.FTL_TASK)
        self.register(self._entry("stp-topic-root", "topic"))
        self.register(self._entry("stp-task-root", "task"))

    def test_topic_root_with_task_feature_keeps_ses_prefix(self):
        payload = self.instantiate(
            template_id="stp-topic-root", title="话题根", slug="topic-root"
        )
        self.assertEqual(payload["session_id"], "ses-20261130-topic-root")
        # 标签集合仍含 task（段落契约照旧），只是不派生前缀
        self.assertEqual(payload["features"], ["topic", "task"])

    def test_task_root_uses_task_prefix(self):
        payload = self.instantiate(
            template_id="stp-task-root", title="任务根", slug="task-root"
        )
        self.assertEqual(payload["session_id"], "task-20261130-task-root")


class WriteBodyTests(SessionWorkspaceTest):
    """W4：正文受管写（inline 段替换 / 独立页 / revision 冲突）。"""

    def setUp(self) -> None:
        super().setUp()
        self.register()

    def test_write_body_replaces_only_body_section(self):
        payload = self.instantiate(template_id="stl-demo", title="写正文", slug="body-write")
        session = self.session_ref(payload)
        receipt = write_body(session, "这是新的正文内容。\n")

        text = _root_page_text(session)
        self.assertIn("## 正文", text)
        self.assertIn("这是新的正文内容。", text)
        self.assertIn("## 摘要", text)  # 其他段不被清掉
        self.assertTrue(receipt["page_revision"])

    def test_write_body_revision_conflict_is_rejected(self):
        payload = self.instantiate(template_id="stl-demo", title="冲突", slug="conflict")
        session = self.session_ref(payload)
        model, paths = entity_substrate.load_model(session.project_ref.space_ref)
        root_page = entity_substrate.owner_page_id(
            session.project_ref.space_ref, paths, session.root
        )
        stale = model.pages[root_page].revision

        write_body(session, "第一版正文\n", expected_revision=stale)
        with self.assertRaises(SessionError) as caught:
            write_body(session, "第二版正文\n", expected_revision=stale)
        self.assertIn("revision_conflict", str(caught.exception))

    def test_write_body_on_own_page_part(self):
        data = template_data(
            template_id="stl-standalone",
            sections=[
                section("abstract", "inline"),
                section("body", "own-page"),
            ],
        )
        self.register(data)
        payload = self.instantiate(
            template_id="stl-standalone", title="独立正文", slug="standalone"
        )
        session = self.session_ref(payload)
        write_body(session, "独立页整页正文。\n")
        body_page = payload["parts"]["body"]["page_id"]
        model, _paths = entity_substrate.load_model(session.project_ref.space_ref)
        self.assertEqual(model.pages[body_page].content.strip(), "独立页整页正文。")

    def test_write_body_unknown_part_is_rejected(self):
        payload = self.instantiate(template_id="stl-demo", title="缺段", slug="no-part")
        with self.assertRaises(SessionError):
            write_body(self.session_ref(payload), "x", part="ghost")


class SkeletonInstantiateTests(SessionWorkspaceTest):
    """W3：section/chapter/book 无模板直接按元类骨架实例化。"""

    def test_section_without_template(self):
        payload = narrative_instantiate.instantiate(
            self.project,
            kind="section",
            title="无模板编排",
            slug="plain-section",
            date=FIXED_DATE,
        )
        self.assertEqual(payload["entity_id"], "sec-20261130-plain-section")
        self.assertIsNone(payload["template_id"])
        self.assertNotIn("template_id", payload["card"])
        self.assertEqual(set(payload["parts"]), {"abstract", "body"})
        entity = refs.resolve_entity(payload["entity_id"], project=self.project)
        report = check_mod.check_entity(entity)
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))
        self.assertIn("无模板", next(
            item["detail"] for item in report["checks"] if item["name"] == "template"
        ))

    def test_chapter_and_book_without_template(self):
        for kind, prefix in (("chapter", "ch"), ("book", "bk")):
            with self.subTest(kind=kind):
                payload = narrative_instantiate.instantiate(
                    self.project,
                    kind=kind,
                    title=f"无模板{kind}",
                    slug=f"plain-{kind}",
                    date=FIXED_DATE,
                )
                self.assertEqual(payload["entity_id"], f"{prefix}-20261130-plain-{kind}")
                self.assertIsNone(payload["template_id"])
                entity = refs.resolve_entity(payload["entity_id"], project=self.project)
                self.assertEqual(
                    check_mod.check_entity(entity)["status"], "ok"
                )

    def test_narrative_with_template_still_works(self):
        from narrative_support import narrative_template

        self.register(narrative_template("section"))
        payload = narrative_instantiate.instantiate(
            self.project,
            kind="section",
            template_id="ntl-section",
            title="带模板编排",
            slug="templated",
            date=FIXED_DATE,
        )
        self.assertEqual(payload["template_id"], "ntl-section")
        self.assertIn("template_sha256", payload["card"])

    def test_session_still_requires_template(self):
        with self.assertRaises(NarrativeError):
            narrative_instantiate.instantiate(
                self.project,
                kind="session",
                title="没模板的会话",
                slug="no-template",
                date=FIXED_DATE,
            )

    def test_card_schema_evolution_by_kind(self):
        parts = {
            "abstract": {"page_id": "page_a", "section": "abstract"},
            "body": {"page_id": "page_b", "section": "body"},
        }
        # 叙事级：模板三键缺席即合法
        bare = entity_card.new_card(
            kinds.SECTION,
            entity_id="sec-20261130-bare",
            title="裸骨架",
            parts=parts,
            created_at="2026-11-30T00:00:00+00:00",
        )
        self.assertEqual(
            set(bare) & {"template_id", "template_version", "template_sha256"}, set()
        )
        entity_card.validate_card(bare, kinds.SECTION)
        # session：模板仍是必填
        with self.assertRaises(CardError):
            entity_card.new_card(
                kinds.SESSION,
                entity_id="ses-20261130-bare",
                title="裸会话",
                parts=parts,
            )

    def test_publish_skeleton_section_has_null_template(self):
        payload = narrative_instantiate.instantiate(
            self.project,
            kind="section",
            title="无模板归档",
            slug="archive-plain",
            date=FIXED_DATE,
        )
        entity = refs.resolve_entity(payload["entity_id"], project=self.project)
        published = archive_mod.publish(entity, note="裸骨架切片")
        self.assertEqual(published["version"], "v1")
        data = archive_mod.read_slice(entity, "v1")
        self.assertIsNone(data["template"]["id"])
        self.assertIsNone(data["template"]["version"])


class ArchiveNodesTests(SessionWorkspaceTest):
    """W8：`archive --nodes` 显式节点集（含与 --part 并存、未知节点拒绝）。"""

    def setUp(self) -> None:
        super().setUp()
        self.register(
            template_data(
                template_id="stl-archive",
                sections=[
                    section("abstract", "inline"),
                    section("body", "inline"),
                    section("conclusions", "inline"),
                ],
            )
        )
        payload = self.instantiate(
            template_id="stl-archive", title="归档选择", slug="nodes-select"
        )
        self.session = self.session_ref(payload)
        network_ops.init_network(self.session, created_at="2026-11-30T00:00:00+00:00")
        self.conclusion = network_ops.add_node(
            self.session,
            type="structured",
            label="结论 A",
            props={"part": "conclusions"},
        )["node"]["node_id"]
        self.gap = network_ops.add_node(
            self.session, type="gap", label="缺口 B"
        )["node"]["node_id"]
        self.other = network_ops.add_node(
            self.session, type="structured", label="别的 C", props={"part": "body"}
        )["node"]["node_id"]
        network_ops.link(
            self.session, rel="basis", from_node=self.conclusion, to_node=self.gap
        )

    def test_explicit_nodes_selects_plus_basis_closure(self):
        published = archive_mod.publish(self.session, nodes=[self.conclusion])
        self.assertFalse(published["full"])
        self.assertEqual(published["selection"], "nodes")
        self.assertEqual(published["explicit_nodes"], [self.conclusion])
        self.assertEqual(published["nodes"], 2)  # 结论 + basis 闭包里的 gap
        slice_data = archive_mod.read_slice(self.session, published["version"])
        self.assertEqual(
            {node["node_id"] for node in slice_data["nodes"]},
            {self.conclusion, self.gap},
        )
        self.assertEqual(slice_data["selection"]["node_ids"], [self.conclusion])
        # 只给 --nodes 不推进 lifecycle（部分归档，不是整归档结题）
        self.assertEqual(published["lifecycle"], "active")

    def test_nodes_prevails_over_part_auto_collection(self):
        published = archive_mod.publish(
            self.session, nodes=[self.other], parts=["conclusions"]
        )
        slice_data = archive_mod.read_slice(self.session, published["version"])
        self.assertIn(self.other, {n["node_id"] for n in slice_data["nodes"]})
        self.assertNotIn(self.conclusion, {n["node_id"] for n in slice_data["nodes"]})
        self.assertEqual(slice_data["selection"]["parts"], ["conclusions"])
        self.assertEqual(published["parts"], ["conclusions"])

    def test_unknown_node_is_rejected(self):
        with self.assertRaises(ArchiveError):
            archive_mod.publish(self.session, nodes=["n-x9999-ghost"])

    def test_summary_keeps_two_dimensions(self):
        published = archive_mod.publish(self.session, parts=["conclusions"])
        self.assertEqual(
            published["summary"],
            "已发布 v1（部分：conclusions）｜lifecycle: active",
        )


class ComponentHelperTests(SessionWorkspaceTest):
    """W9：公开助手 is_component_card / is_component_ref。"""

    def test_helpers_distinguish_component_from_business(self):
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="宿主", slug="host")
        host = self.session_ref(payload)
        from study_arca.entity import instantiate as entity_instantiate
        from study_arca.templates import template as template_mod

        component_data = {
            "schema": template_mod.TEMPLATE_SCHEMA,
            "id": "cmp-lib",
            "name": "材料库",
            "description": "组件（测试用）",
            "version": "1",
            "entity_kind": "session",
            "role": "component",
            "component": True,
            "sections": [
                {"part": "abstract", "required": True, "page_policy": "inline"},
                {"part": "body", "required": True, "page_policy": "inline"},
            ],
        }
        self.register(component_data)
        component = entity_instantiate.add_component(
            host, template_id="cmp-lib", title="库", slug="lib", date=FIXED_DATE
        )
        comp_ref = refs.resolve_entity(str(Path(component["entity_ref"])))

        self.assertTrue(is_component_card(component["card"]))
        self.assertTrue(is_component_ref(comp_ref))
        self.assertFalse(is_component_card({"template_id": "stp-topic"}))
        self.assertFalse(is_component_ref(host))


class CliEntryTests(unittest.TestCase):
    """W1/W3/W4/W8/W11 的 CLI 透传（四级对称与单行 JSON 纪律）。"""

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
        self.files: list[Path] = []

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_ok(self, argv: list[str]) -> dict:
        code, out, err = self.run_cli(argv)
        self.assertEqual(code, 0, err)
        line = out.strip()
        self.assertEqual(line.count("\n"), 0, f"新 CLI 输出必须是单行 JSON：{line!r}")
        return json.loads(line)

    def register(self, data: dict) -> dict:
        path = self.root / f"tpl-{len(self.files)}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.files.append(path)
        return self.run_ok(
            ["template", "register", str(self.project_root), "--file", str(path)]
        )

    def test_session_new_date_pins_id_and_archive_nodes_and_attach(self):
        self.register(template_data(template_id="stl-demo"))
        payload = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "钉日期",
                "--slug",
                "pinned",
                "--date",
                "2026-01-02",
            ]
        )
        self.assertEqual(payload["session_id"], "ses-20260102-pinned")

        source = self.root / "note.md"
        source.write_text("# note\n", encoding="utf-8")
        session_arg = payload["session_ref"]
        attached = self.run_ok(
            ["session", "attach", session_arg, str(source), "--as", "note.md"]
        )
        self.assertTrue(attached["file_id"].startswith("file_"))

        written = self.run_ok(
            ["session", "write-body", session_arg, "--file", str(source)]
        )
        self.assertEqual(written["part"], "body")

        session_dir = Path(payload["session_ref"])
        network_ops.init_network(refs.resolve_session(str(session_dir)))
        _stub_id = network_ops.add_node(
            refs.resolve_session(str(session_dir)), type="gap", label="缺口"
        )["node"]["node_id"]
        archived = self.run_ok(
            [
                "session",
                "archive",
                session_arg,
                "--nodes",
                _stub_id,
            ]
        )
        self.assertEqual(archived["selection"], "nodes")
        self.assertIn("已发布 v1", archived["summary"])

    def test_bad_date_is_usage_error(self):
        self.register(template_data(template_id="stl-demo"))
        code, out, err = self.run_cli(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "坏日期",
                "--date",
                "2026/01/02",
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("--date", err)

    def test_section_new_without_template_cli(self):
        payload = self.run_ok(
            [
                "section",
                "new",
                str(self.project_root),
                "--title",
                "无模板节",
                "--slug",
                "plain",
                "--date",
                "2026-02-03",
            ]
        )
        self.assertEqual(payload["entity_id"], "sec-20260203-plain")
        self.assertIsNone(payload["template_id"])

    def test_write_body_stdin(self):
        self.register(template_data(template_id="stl-demo"))
        payload = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "stdin",
                "--slug",
                "stdin-body",
            ]
        )
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO("来自 stdin 的正文\n")):
            with redirect_stdout(out), redirect_stderr(err):
                code = main(
                    [
                        "session",
                        "write-body",
                        payload["session_ref"],
                        "--stdin",
                    ]
                )
        self.assertEqual(code, 0, err.getvalue())
        session_dir = Path(payload["session_ref"])
        self.assertIn("来自 stdin 的正文", (session_dir / "index.md").read_text(encoding="utf-8"))


class NetworkLintIsolatedGapTests(SessionWorkspaceTest):
    """W7：孤立 gap 节点 → lint info（缺席也是信息）。"""

    def setUp(self) -> None:
        super().setUp()
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="孤立", slug="isolated")
        self.session = self.session_ref(payload)
        network_ops.init_network(self.session, created_at="2026-11-30T00:00:00+00:00")

    def test_isolated_gap_is_listed_as_info(self):
        network_ops.add_node(self.session, type="gap", label="没人连我")
        report = network_lint.lint_network(self.session)
        self.assertTrue(
            any("[isolated_gaps]" in item and "1 个" in item for item in report["infos"]),
            report["infos"],
        )
        self.assertEqual(report["status"], "ok")

    def test_no_isolated_gap_no_info(self):
        node = network_ops.add_node(self.session, type="gap", label="有位置")["node"][
            "node_id"
        ]
        other = network_ops.add_node(self.session, type="structured", label="依据")["node"][
            "node_id"
        ]
        network_ops.link(self.session, rel="basis", from_node=node, to_node=other)
        report = network_lint.lint_network(self.session)
        self.assertFalse(any("[isolated_gaps]" in item for item in report["infos"]), report["infos"])


if __name__ == "__main__":
    unittest.main()
