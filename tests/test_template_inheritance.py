"""模板继承与组合规则（P3.0 行②③）。

护栏：

- 单层继承生效集正确：父 sections 保序，子同 part 覆盖、新 part 追加；
- `allowed_child_templates` / `constraints` 取父 ∪ 子；
- 骨架对**合并后的生效集**校验（子不能把骨架部分改成 required=false）；
- 跨级别继承拒；extends 父不存在拒（先父后子）；多层继承环检测（自环 / A→B→A）；
- 继承深度 >3 给 warning（lint info，不阻断）；
- 父被 `--force` 覆盖 → 子模板文件不变，但生效摘要变，新实例 `template_sha256` 变，
  旧实例经 `show` 检出 content_drift（沿 P2.4 漂移口径）；
- `sub_template` 注册时不可解析 → warning；可解析但方向不对 → 拒；
- 实例化时 `sub_template` 不可解析 / 方向不对 → 硬拒；
- 跨级方向：book→chapter ✓、section→chapter ✗。
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from narrative_support import narrative_template
from session_support import FIXED_DATE, SessionWorkspaceTest, section, template_data

from study_arca.entity import query as entity_query
from study_arca.entity.errors import NarrativeError
from study_arca.narrative import instantiate as narrative_instantiate
from study_arca.session import instantiate as session_instantiate
from study_arca.session import template as template_mod
from study_arca.session.errors import SessionError


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _session_template(template_id: str, sections: list[dict], **overrides) -> dict:
    allowed = overrides.pop("allowed", None)
    data = template_data(template_id=template_id, sections=sections)
    if allowed is not None:
        data["allowed_child_templates"] = allowed
    data.update(overrides)
    return data


class InheritanceMergeTests(SessionWorkspaceTest):
    def _register_base(self) -> dict:
        sections = [
            section("abstract", "inline"),
            section("body", "inline"),
            section("body.goal", "inline"),
            section("body.progress", "own-page"),
            section("body.conclusions", "own-page"),
            section("extra.risk", "own-page"),
        ]
        return self.register(
            _session_template(
                "stl-base",
                sections,
                allowed=["stl-x"],
                constraints=["evidence.required"],
            )
        )

    def test_single_layer_merge_override_and_append(self):
        base = self._register_base()
        child = self.register(
            _session_template(
                "stl-child",
                [section("body.goal", "own-page"), section("extra.method", "inline")],
                extends="stl-base@1",
                allowed=["stl-y"],
                constraints=["citation.format"],
            )
        )
        self.assertEqual(child["inherited_sha256"], base["sha256"])
        self.assertEqual(child["depth"], 1)
        self.assertNotEqual(child["effective_sha256"], child["sha256"])

        found = self.registry().load("stl-child")
        self.assertEqual(found.template.extends, "stl-base@1")
        self.assertEqual(found.depth, 1)
        self.assertEqual(
            [item.part for item in found.template.sections],
            [
                "abstract",
                "body",
                "body.goal",
                "body.progress",
                "body.conclusions",
                "extra.risk",
                "extra.method",
            ],
        )
        # 子覆盖父同 part
        self.assertEqual(found.template.section("body.goal").page_policy, "own-page")
        self.assertIsNotNone(found.template.section("extra.risk"))
        # allowed / constraints 取并集（保序去重）
        self.assertEqual(found.template.allowed_child_templates, ("stl-x", "stl-y"))
        self.assertEqual(found.template.constraints, ("evidence.required", "citation.format"))
        self.assertEqual(found.template.inherited_sha256, base["sha256"])

    def test_skeleton_validated_on_merged_effective_set(self):
        self._register_base()
        # 子把骨架部分改成 required=false：自身结构合法（extends 跳过骨架），但合并后拒
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                _session_template(
                    "stl-child",
                    [dict(section("abstract", "inline"), required=False)],
                    extends="stl-base@1",
                )
            )
        self.assertIn("骨架", str(ctx.exception))
        self.assertFalse((self.project_root / ".templates" / "stl-child.1.json").exists())

    def test_cross_kind_inheritance_is_refused(self):
        self.register(narrative_template("chapter"))
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                _session_template(
                    "stl-child",
                    [section("extra.x", "inline")],
                    extends="ntl-chapter@1",
                )
            )
        self.assertIn("跨级别继承", str(ctx.exception))

    def test_missing_parent_is_refused(self):
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                _session_template(
                    "stl-child",
                    [section("extra.x", "inline")],
                    extends="stl-ghost@1",
                )
            )
        self.assertIn("未注册", str(ctx.exception))

    def test_extends_requires_explicit_version(self):
        data = _session_template("stl-child", [section("extra.x", "inline")], extends="stl-base")
        with self.assertRaises(template_mod.TemplateError):
            template_mod.parse_template(data)

    def test_self_cycle_is_refused(self):
        self.register(_session_template("stl-a", template_data()["sections"]))
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                _session_template(
                    "stl-a",
                    [section("extra.x", "inline")],
                    extends="stl-a@1",
                ),
                force=True,
            )
        self.assertIn("成环", str(ctx.exception))

    def test_two_node_cycle_is_refused_and_disk_untouched(self):
        self.register(_session_template("stl-a", template_data()["sections"]))
        self.register(
            _session_template(
                "stl-b",
                [section("extra.b", "inline")],
                extends="stl-a@1",
            )
        )
        before = _sha(self.project_root / ".templates" / "stl-a.1.json")
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                _session_template(
                    "stl-a",
                    [section("extra.a", "inline")],
                    extends="stl-b@1",
                ),
                force=True,
            )
        self.assertIn("成环", str(ctx.exception))
        self.assertEqual(_sha(self.project_root / ".templates" / "stl-a.1.json"), before)
        self.assertIsNone(self.registry().load("stl-a").template.extends)

    def test_multi_layer_and_depth_warning(self):
        self.register(_session_template("stl-l0", template_data()["sections"]))
        parent = "stl-l0"
        for level in range(1, 5):
            receipt = self.register(
                _session_template(
                    f"stl-l{level}",
                    [section(f"extra.l{level}", "inline")],
                    extends=f"{parent}@1",
                )
            )
            parent = f"stl-l{level}"
        self.assertEqual(receipt["depth"], 4)
        self.assertTrue(
            any("继承深度" in warning for warning in receipt["warnings"]),
            receipt["warnings"],
        )
        found = self.registry().load("stl-l4")
        for level in range(1, 5):
            self.assertIsNotNone(found.template.section(f"extra.l{level}"))


class VersionInteractionTests(SessionWorkspaceTest):
    def test_grandparent_force_overwrite_changes_grandchild_effective_pin(self):
        """P2-1：extends 深链的祖先内容变化也要进 effective 摘要（P3.0 同类缺口）。"""

        grandparent = template_data(
            template_id="stl-gp", description="祖父 v1"
        )
        self.register(grandparent)
        self.register(
            _session_template(
                "stl-parent",
                [section("extra.parent", "inline")],
                extends="stl-gp@1",
            )
        )
        self.register(
            _session_template(
                "stl-grandchild",
                [section("extra.child", "inline")],
                extends="stl-parent@1",
            )
        )
        old = session_instantiate.instantiate(
            self.project,
            template_id="stl-grandchild",
            title="孙实例",
            slug="grandchild",
            date=FIXED_DATE,
        )
        before = old["template_sha256"]
        changed = dict(grandparent, description="祖父 v2（同版本覆盖）")
        self.registry().register(template_mod.parse_template(changed), force=True)
        after = self.registry().load("stl-grandchild").effective_sha256
        self.assertNotEqual(after, before)
        shown = entity_query.show_entity(self.session_ref(old))
        self.assertEqual(shown["template_drift"]["drift"], "content_drift")
        self.assertEqual(shown["template_drift"]["pinned"], before)

    def test_extends_entry_registration_warns_new_paradigm(self):
        """P3-7：extends 机器保留，但注册期提示新范式应走 features[] 组合。"""

        self.register(template_data(template_id="stl-legacy-base"))
        receipt = self.register(
            _session_template(
                "stl-legacy-child",
                [section("extra.x", "inline")],
                extends="stl-legacy-base@1",
            )
        )
        self.assertTrue(
            any("features[]" in warning for warning in receipt["warnings"]),
            receipt["warnings"],
        )

    def test_parent_force_overwrite_changes_child_effective_pin(self):
        parent_data = _session_template(
            "stl-base",
            [
                section("abstract", "inline"),
                section("body", "inline"),
                section("body.goal", "inline"),
                section("body.progress", "own-page"),
                section("body.conclusions", "own-page"),
            ],
            description="父模板 v1",
        )
        self.register(parent_data)
        self.register(
            _session_template(
                "stl-child",
                [section("extra.child", "inline")],
                extends="stl-base@1",
            )
        )
        child_path = self.project_root / ".templates" / "stl-child.1.json"
        child_bytes = child_path.read_bytes()
        old_inherited = self.registry().load("stl-child").template.inherited_sha256

        old = session_instantiate.instantiate(
            self.project, template_id="stl-child", title="旧子实例", slug="old", date=FIXED_DATE
        )

        changed = dict(parent_data, description="父模板 v2（同版本覆盖）")
        receipt = self.registry().register(template_mod.parse_template(changed), force=True)
        self.assertTrue(receipt["overwritten"])

        # 子模板文件不变；父摘要与生效摘要变化
        self.assertEqual(child_path.read_bytes(), child_bytes)
        after = self.registry().load("stl-child")
        self.assertNotEqual(after.template.inherited_sha256, old_inherited)
        self.assertNotEqual(after.effective_sha256, old["template_sha256"])

        # 新实例拿到新父内容的生效摘要
        new = session_instantiate.instantiate(
            self.project, template_id="stl-child", title="新子实例", slug="new", date=FIXED_DATE
        )
        self.assertEqual(new["template_sha256"], after.effective_sha256)
        self.assertNotEqual(new["template_sha256"], old["template_sha256"])

        # 旧实例经 show 检出漂移（沿 P2.4 口径）
        shown = entity_query.show_entity(self.session_ref(old))
        self.assertEqual(shown["template_drift"]["drift"], "content_drift")
        self.assertEqual(shown["template_drift"]["pinned"], old["template_sha256"])
        self.assertEqual(shown["template_drift"]["current"], after.effective_sha256)


class CompositionTests(SessionWorkspaceTest):
    def _session_with_sub(self, template_id: str, sub_id: str) -> dict:
        return _session_template(
            template_id,
            [
                section("abstract", "inline"),
                section("body", "inline"),
                section("body.goal", "inline"),
                section("body.progress", "sub-pages", sub_template=sub_id),
                section("body.conclusions", "own-page"),
            ],
        )

    def test_unresolved_sub_template_warns_at_registration(self):
        receipt = self.register(self._session_with_sub("stl-demo", "stl-ghost"))
        self.assertTrue(
            any("stl-ghost" in warning for warning in receipt["warnings"]),
            receipt["warnings"],
        )
        self.assertTrue((self.project_root / ".templates" / "stl-demo.1.json").is_file())

    def test_unresolved_sub_template_is_refused_at_instantiation(self):
        self.register(self._session_with_sub("stl-demo", "stl-ghost"))
        with self.assertRaises(SessionError) as ctx:
            session_instantiate.instantiate(
                self.project, template_id="stl-demo", title="x", slug="x", date=FIXED_DATE
            )
        self.assertIn("不可解析", str(ctx.exception))
        self.assertFalse((self.project_root / "ses-20261130-x").exists())

    def test_book_sub_template_chapter_is_allowed(self):
        self.register(narrative_template("chapter", template_id="ntl-chapter-a"))
        receipt = self.register(
            narrative_template(
                "book",
                template_id="ntl-book-a",
                sections=[
                    dict(section("abstract", "inline")),
                    dict(section("body", "sub-pages", sub_template="ntl-chapter-a")),
                ],
            )
        )
        self.assertEqual(receipt["warnings"], [])
        self.assertEqual(receipt["template_id"], "ntl-book-a")

    def test_section_sub_template_chapter_is_refused(self):
        self.register(narrative_template("chapter", template_id="ntl-chapter-b"))
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                narrative_template(
                    "section",
                    template_id="ntl-section-bad",
                    sections=[
                        dict(section("abstract", "inline")),
                        dict(section("body", "sub-pages", sub_template="ntl-chapter-b")),
                    ],
                )
            )
        self.assertIn("只能直接持有", str(ctx.exception))

    def test_session_sub_template_cannot_point_to_narrative(self):
        self.register(narrative_template("chapter", template_id="ntl-chapter-c"))
        with self.assertRaises(template_mod.TemplateError):
            self.register(self._session_with_sub("stl-demo", "ntl-chapter-c"))

    def test_direction_checked_again_at_instantiation_after_forward_declaration(self):
        # 先注册 section 模板，sub_template 前向声明（未注册 → warning）
        self.register(
            narrative_template(
                "section",
                template_id="ntl-section-host",
                sections=[
                    dict(section("abstract", "inline")),
                    dict(section("body", "sub-pages", sub_template="ntl-later")),
                ],
            )
        )
        # 后注册成 chapter（错误级别：section 只能直接持有 session）
        self.register(narrative_template("chapter", template_id="ntl-later"))
        with self.assertRaises((NarrativeError, SessionError)) as ctx:
            narrative_instantiate.instantiate(
                self.project,
                kind="section",
                template_id="ntl-section-host",
                title="坏方向",
                slug="bad",
                date=FIXED_DATE,
            )
        self.assertIn("只能直接持有", str(ctx.exception))


class ArcaSelfContainmentTests(SessionWorkspaceTest):
    """P2-1：arca 级模板必须自足于 arca 层（依赖的父/子模板须注册在 arca 级）。"""

    def _base_sections(self) -> list[dict]:
        return template_data()["sections"]

    def _with_sub_template(self, template_id: str, sub_id: str) -> dict:
        return _session_template(
            template_id,
            [
                section("abstract", "inline"),
                section("body", "inline"),
                section("body.goal", "inline"),
                section("body.progress", "sub-pages", sub_template=sub_id),
                section("body.conclusions", "own-page"),
            ],
        )

    def test_arca_extends_project_parent_is_refused(self):
        self.register(_session_template("stl-projonly", self._base_sections()))
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                _session_template(
                    "stl-arcachild",
                    [section("extra.x", "inline")],
                    extends="stl-projonly@1",
                ),
                level="arca",
            )
        self.assertIn("自足", str(ctx.exception))
        self.assertFalse((self.arca_root / "templates" / "stl-arcachild.1.json").exists())

    def test_arca_sub_template_project_target_is_refused(self):
        self.register(_session_template("stl-round", self._base_sections()))
        with self.assertRaises(template_mod.TemplateError) as ctx:
            self.register(
                self._with_sub_template("stl-arcahost", "stl-round"), level="arca"
            )
        self.assertIn("自足", str(ctx.exception))
        self.assertFalse((self.arca_root / "templates" / "stl-arcahost.1.json").exists())

    def test_arca_extends_arca_parent_is_allowed(self):
        self.register(_session_template("stl-arcabase", self._base_sections()), level="arca")
        receipt = self.register(
            _session_template(
                "stl-arcachild",
                [section("extra.x", "inline")],
                extends="stl-arcabase@1",
            ),
            level="arca",
        )
        self.assertEqual(receipt["source"], "arca")
        self.assertEqual(receipt["depth"], 1)

    def test_arca_unresolved_sub_template_still_warns(self):
        receipt = self.register(
            self._with_sub_template("stl-arcahost", "stl-ghost"), level="arca"
        )
        self.assertTrue(
            any("stl-ghost" in warning for warning in receipt["warnings"]),
            receipt["warnings"],
        )

    def test_project_extends_arca_parent_is_allowed(self):
        self.register(_session_template("stl-arcabase", self._base_sections()), level="arca")
        receipt = self.register(
            _session_template(
                "stl-projchild",
                [section("extra.x", "inline")],
                extends="stl-arcabase@1",
            )
        )
        self.assertEqual(receipt["source"], "project")
        self.assertEqual(receipt["depth"], 1)


if __name__ == "__main__":
    unittest.main()
