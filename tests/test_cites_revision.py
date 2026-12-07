"""cites 修订原语（P3.2 承接 P2.5 P3-3）：`cite-add` / `cite-remove`。

P2.5 的口径是「cites 创建期冻结」（backlog P3-3）；本批给出结论并实现——
**追加式修订**：`cite-add` 只加（校验与创建期同一套：结构 + 方向 + 目标存在性），
`cite-remove` 只删（**不做存在性检查**，否则目标没了就永远删不掉坏引用）。

护栏：四个叙事 kind 都能改、方向错误拒、重复拒、目标不存在拒、删不存在条目拒、
手改护栏（改完卡仍是受管写：`check` 的受管哈希项保持 ok）。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.cli import main
from study_arca.entity import card as card_mod
from study_arca.entity import check as check_mod
from study_arca.entity.errors import NarrativeError
from study_arca.narrative import cites as cites_mod


class CitesRevisionTest(NarrativeWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.session = self.session_ref(self.new_session(title="被引会话", slug="target"))
        self.section = self.entity_ref(self.new_entity("section", title="节", slug="rev-sec"))
        self.chapter = self.entity_ref(self.new_entity("chapter", title="章", slug="rev-ch"))
        self.book = self.entity_ref(self.new_entity("book", title="书", slug="rev-bk"))

    def cites_of(self, entity) -> list[dict]:
        return card_mod.load_card(entity).get("cites") or []

    def spec(self, kind: str, entity_id: str) -> str:
        return f"{kind}:{entity_id}"

    # -- add ----------------------------------------------------------------

    def test_add_appends_and_persists(self):
        payload = cites_mod.add(self.section, [self.spec("session", self.session.entity_id)])
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["added"][0]["id"], self.session.entity_id)
        self.assertEqual(self.cites_of(self.section)[0]["id"], self.session.entity_id)
        # 受管写：check 的受管哈希项不红
        report = check_mod.check_entity(self.section)
        self.assertEqual(
            {item["name"]: item["status"] for item in report["checks"]}["card_file_hash"],
            "ok",
        )
        self.assertEqual(
            {item["name"]: item["status"] for item in report["checks"]}["cites"], "ok"
        )

    def test_add_is_append_only(self):
        cites_mod.add(self.section, [self.spec("session", self.session.entity_id)])
        other = self.session_ref(self.new_session(title="第二个会话", slug="target2"))
        cites_mod.add(self.section, [self.spec("session", other.entity_id)])
        ids = [entry["id"] for entry in self.cites_of(self.section)]
        self.assertEqual(ids, [self.session.entity_id, other.entity_id])

    def test_add_records_note(self):
        cites_mod.add(
            self.section, [self.spec("session", self.session.entity_id)], note="核心依据"
        )
        self.assertEqual(self.cites_of(self.section)[0]["note"], "核心依据")

    def test_add_rejects_duplicate(self):
        cites_mod.add(self.section, [self.spec("session", self.session.entity_id)])
        with self.assertRaises(NarrativeError) as caught:
            cites_mod.add(self.section, [self.spec("session", self.session.entity_id)])
        self.assertIn("已存在", str(caught.exception))
        self.assertEqual(len(self.cites_of(self.section)), 1)

    def test_add_rejects_direction_violation(self):
        with self.assertRaises((NarrativeError, Exception)) as caught:
            cites_mod.add(self.section, [self.spec("chapter", self.chapter.entity_id)])
        self.assertIn("chapter", str(caught.exception))
        self.assertEqual(self.cites_of(self.section), [])

    def test_add_rejects_missing_target(self):
        with self.assertRaises(NarrativeError) as caught:
            cites_mod.add(self.section, [self.spec("session", "ses-20261130-ghost")])
        self.assertIn("不存在", str(caught.exception))
        self.assertEqual(self.cites_of(self.section), [])

    def test_add_cross_project_session(self):
        """跨项目 cite：目标 session 在另一个项目里，存在性必须走 `__files__` 定位。

        回归 P1：`_exists` 曾用字面量 `"files"` 拼卡路径，跨项目叙事级 cite-add
        永远报「目标不存在」。本用例先在同 Space 下建第二个项目并实例化 session，
        再让本节引用它（带 `project_id`）。
        """

        from session_support import FIXED_DATE, template_data

        from study_arca import arca as arca_ops
        from study_arca.session import instantiate as session_instantiate
        from study_arca.session import registry as registry_mod
        from study_arca.session import template as template_mod

        payload = arca_ops.new_project(
            self.space_root, title="跨项目", slug="cross", date=FIXED_DATE
        )
        other_project = refs.resolve_project(str(self.space_root / payload["project_id"]))
        registry_mod.TemplateRegistry(project=other_project).register(
            template_mod.parse_template(template_data())
        )
        other = session_instantiate.instantiate(
            other_project,
            template_id="stl-demo",
            title="外部会话",
            slug="foreign",
            date=FIXED_DATE,
        )
        spec = f"session:{other['session_id']}:{payload['project_id']}"
        result = cites_mod.add(self.section, [spec])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["cites"][0]["project_id"], payload["project_id"])
        # 存在性确实解析到同一目标：重复 spec 判重复（而不是又一次「不存在」）
        with self.assertRaises(NarrativeError):
            cites_mod.add(self.section, [spec])

    def test_add_requires_a_spec(self):
        with self.assertRaises(NarrativeError):
            cites_mod.add(self.section, [])

    def test_add_on_session_is_refused(self):
        with self.assertRaises(NarrativeError) as caught:
            cites_mod.add(self.session, [self.spec("session", self.session.entity_id)])
        self.assertIn("没有 cites", str(caught.exception))

    # -- remove -------------------------------------------------------------

    def test_remove_deletes_entry(self):
        cites_mod.add(self.section, [self.spec("session", self.session.entity_id)])
        payload = cites_mod.remove(self.section, [self.spec("session", self.session.entity_id)])
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["removed"][0]["id"], self.session.entity_id)
        self.assertEqual(self.cites_of(self.section), [])

    def test_remove_keeps_other_entries(self):
        other = self.session_ref(self.new_session(title="别的会话", slug="target3"))
        cites_mod.add(
            self.section,
            [self.spec("session", self.session.entity_id), self.spec("session", other.entity_id)],
        )
        cites_mod.remove(self.section, [self.spec("session", other.entity_id)])
        self.assertEqual([entry["id"] for entry in self.cites_of(self.section)], [self.session.entity_id])

    def test_remove_unknown_entry_is_refused(self):
        with self.assertRaises(NarrativeError) as caught:
            cites_mod.remove(self.section, [self.spec("session", self.session.entity_id)])
        self.assertIn("无法删除", str(caught.exception))

    def test_remove_works_even_when_target_is_gone(self):
        cites_mod.add(self.section, [self.spec("session", self.session.entity_id)])
        shutil.rmtree(self.session.root)
        payload = cites_mod.remove(self.section, [self.spec("session", self.session.entity_id)])
        self.assertEqual(payload["count"], 0)
        self.assertEqual(self.cites_of(self.section), [])

    # -- 四级（三级叙事）同构 -----------------------------------------------

    def test_every_narrative_kind_supports_revision(self):
        # chapter 可引 section+session；book 可引 chapter/section/session
        targets = {
            "section": [("session", self.session.entity_id)],
            "chapter": [
                ("session", self.session.entity_id),
                ("section", self.section.entity_id),
            ],
            "book": [
                ("session", self.session.entity_id),
                ("section", self.section.entity_id),
                ("chapter", self.chapter.entity_id),
            ],
        }
        entities = {"section": self.section, "chapter": self.chapter, "book": self.book}
        for kind, specs in targets.items():
            entity = entities[kind]
            with self.subTest(kind=kind):
                added = cites_mod.add(entity, [self.spec(*item) for item in specs])
                self.assertEqual(added["count"], len(specs))
                removed = cites_mod.remove(
                    entity, [self.spec(*specs[-1])]
                )
                self.assertEqual(removed["count"], len(specs) - 1)


class CitesRevisionCliTest(unittest.TestCase):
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
        from session_support import template_data
        from narrative_support import narrative_template

        tpl = self.root / "tpl.json"
        tpl.write_text(json.dumps(template_data(), ensure_ascii=False), encoding="utf-8")
        self.run_ok(["template", "register", str(self.project_root), "--file", str(tpl)])
        for kind in ("section", "chapter", "book"):
            path = self.root / f"ntl-{kind}.json"
            path.write_text(
                json.dumps(narrative_template(kind), ensure_ascii=False), encoding="utf-8"
            )
            self.run_ok(["template", "register", str(self.project_root), "--file", str(path)])

        session = self.run_ok(
            [
                "session",
                "new",
                str(self.project_root),
                "--template",
                "stl-demo",
                "--title",
                "会话",
                "--slug",
                "c-target",
            ]
        )
        self.session_id = session["session_id"]
        section = self.run_ok(
            [
                "section",
                "new",
                str(self.project_root),
                "--template",
                "ntl-section",
                "--title",
                "节",
                "--slug",
                "cli",
            ]
        )
        self.section_dir = Path(section["entity_ref"])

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

    def test_cite_add_and_remove_cli(self):
        added = self.run_ok(
            [
                "section",
                "cite-add",
                str(self.section_dir),
                "--cite",
                f"session:{self.session_id}",
                "--note",
                "核心",
            ]
        )
        self.assertEqual(added["command"], "section cite-add")
        self.assertEqual(added["count"], 1)
        self.assertEqual(added["cites"][0]["note"], "核心")

        removed = self.run_ok(
            [
                "section",
                "cite-remove",
                str(self.section_dir),
                "--cite",
                f"session:{self.session_id}",
            ]
        )
        self.assertEqual(removed["command"], "section cite-remove")
        self.assertEqual(removed["count"], 0)

    def test_cite_add_duplicate_exits_2(self):
        self.run_ok(
            [
                "section",
                "cite-add",
                str(self.section_dir),
                "--cite",
                f"session:{self.session_id}",
            ]
        )
        code, out, err = self.run_cli(
            [
                "section",
                "cite-add",
                str(self.section_dir),
                "--cite",
                f"session:{self.session_id}",
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("已存在", err)

    def test_cite_add_requires_flag(self):
        code, out, err = self.run_cli(["section", "cite-add", str(self.section_dir)])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("--cite", err)


if __name__ == "__main__":
    unittest.main()
