"""ACL refs 测试：三类引用对象校验 + 发现链三级。

覆盖（P2.1 任务②）：
- ArcaRef/SpaceRef/ProjectRef/SessionRef/NetworkRef 的构造与拒绝；
- `parse_arca_id`（补前缀 / 保留前缀 / 非 ASCII 稳定哈希）；
- 发现链：显式参数 > arca 短名（缓存 / 成员）> 祖先标记（先 .wiki/space.json 后 arca.json）；
- 全失败路径；
- 本机短名缓存：读写、损坏即空、可重建。
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from study_arca import arca, refs
from study_arca.refs import (
    ArcaRef,
    NetworkRef,
    ProjectRef,
    RefError,
    SessionRef,
    SpaceMember,
    SpaceRef,
)


class RefValueTests(unittest.TestCase):
    def test_arca_id_must_be_prefixed_slug(self):
        for bad in ("demo", "arca_Demo", "arca_", "arca_de mo", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(RefError):
                    ArcaRef(root=Path("."), arca_id=bad, name="x")
        ref = ArcaRef(root=Path("."), arca_id="arca_demo", name="demo")
        self.assertEqual(ref.arca_id, "arca_demo")

    def test_parse_arca_id_completes_prefix_and_keeps_existing(self):
        self.assertEqual(refs.parse_arca_id("my arca"), "arca_my-arca")
        self.assertEqual(refs.parse_arca_id("arca_keep-me"), "arca_keep-me")
        hashed = refs.parse_arca_id("我的方舟")
        self.assertTrue(hashed.startswith("arca_s"))
        self.assertEqual(len(hashed), len("arca_") + len("s") + 8)

    def test_space_ref_validates_space_id_shape(self):
        with self.assertRaises(RefError):
            SpaceRef(root=Path("."), space_id="space_ bad")  # 空格
        with self.assertRaises(RefError):
            SpaceRef(root=Path("."), space_id="demo")  # 缺前缀
        ref = SpaceRef(root=Path("."), space_id="space_ok", short_name="ok")
        self.assertEqual(ref.space_id, "space_ok")
        with self.assertRaises(RefError):
            SpaceRef(root=Path("."), short_name="Bad Name")

    def test_project_ref_requires_space_and_valid_id(self):
        space = SpaceRef(root=Path("/tmp/space"))
        with self.assertRaises(RefError):
            ProjectRef(space_ref="not-a-space", project_id="p-20261130-demo")
        for bad in ("p-2026-demo", "20261130-demo", "p-20261130-", "p-20261130-Demo", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(RefError):
                    ProjectRef(space_ref=space, project_id=bad)
        ref = ProjectRef(space_ref=space, project_id="p-20261130-demo")
        self.assertEqual(ref.root, Path("/tmp/space/p-20261130-demo"))

    def test_space_member_rejects_absolute_and_escaping_paths(self):
        with self.assertRaises(RefError):
            SpaceMember(name="x", path="/abs")
        with self.assertRaises(RefError):
            SpaceMember(name="x", path="../outside")
        with self.assertRaises(RefError):
            SpaceMember(name="Bad", path="ok")
        self.assertEqual(SpaceMember(name="ok", path="sub/ok").to_dict(), {"name": "ok", "path": "sub/ok"})

    def test_session_and_network_refs_validate_ids(self):
        for bad in ("", "Bad Id", "UPPER", "-lead"):
            with self.subTest(bad=bad):
                with self.assertRaises(RefError):
                    SessionRef(session_id=bad)
                with self.assertRaises(RefError):
                    NetworkRef(network_id=bad)
        # P2.2 收窄：session_id 必须是 ses-YYYYMMDD-<小写 slug>
        for bad in ("s-001", "ses-2026-demo", "ses-20261130-Demo"):
            with self.subTest(bad=bad):
                with self.assertRaises(RefError):
                    SessionRef(session_id=bad)
        # P2.3 定稿：network_id 收窄为 net-YYYYMMDD-<小写 slug>，与 session_id 一一派生
        for bad in ("network.main", "net-2026-demo", "net-20261130-Demo", "ses-20261130-demo"):
            with self.subTest(bad=bad):
                with self.assertRaises(RefError):
                    NetworkRef(network_id=bad)
        self.assertEqual(
            refs.network_id_for_session("ses-20261130-demo"), "net-20261130-demo"
        )
        space = SpaceRef(root=Path("/tmp/space"))
        project = ProjectRef(space_ref=space, project_id="p-20261130-demo")
        session = SessionRef(session_id="ses-20261130-demo", project_ref=project)
        network = NetworkRef(network_id="net-20261130-demo", session_ref=session)
        self.assertEqual(network.session_ref.project_ref.project_id, "p-20261130-demo")
        self.assertEqual(session.root, Path("/tmp/space/p-20261130-demo/ses-20261130-demo"))
        self.assertEqual(
            session.card_path,
            Path("/tmp/space/p-20261130-demo/ses-20261130-demo/__files__/session.json"),
        )
        self.assertEqual(
            session.network_path,
            Path("/tmp/space/p-20261130-demo/ses-20261130-demo/__files__/network.json"),
        )
        self.assertEqual(network.network_path, session.network_path)
        with self.assertRaises(RefError):
            NetworkRef(network_id="net-20261130-demo").network_path

    def test_session_ref_can_carry_explicit_root(self):
        with self.assertRaises(RefError):
            SessionRef(session_id="ses-20261130-demo").root
        explicit = SessionRef(
            session_id="ses-20261130-demo", root_dir=Path("/tmp/nested/ses-20261130-demo")
        )
        self.assertEqual(explicit.root, Path("/tmp/nested/ses-20261130-demo"))


class SpacesCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "cfg" / "spaces.json"

    def test_cache_roundtrip_and_rebuild_on_corruption(self):
        self.assertEqual(refs.load_spaces_cache(self.cache), {})
        refs.register_space_in_cache("research", Path(self.tmp.name) / "space", path=self.cache)
        self.assertEqual(
            refs.load_spaces_cache(self.cache),
            {"research": str(Path(self.tmp.name) / "space")},
        )
        self.cache.write_text("{not json", encoding="utf-8")
        self.assertEqual(refs.load_spaces_cache(self.cache), {})

    def test_default_cache_path_honours_env_override(self):
        with patch.dict(os.environ, {"SA_SPACES_CACHE": str(self.cache)}):
            self.assertEqual(refs.default_spaces_cache_path(), self.cache)


class DiscoveryChainTests(unittest.TestCase):
    """发现链三级：显式 > 短名（缓存/成员）> 祖先标记；以及全失败。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cache" / "spaces.json"
        self.arca_root = self.root / "my-arca"
        arca.init_arca(self.arca_root, name="demo", cache_path=self.cache)
        arca.create_space(self.arca_root, name="research", cache_path=self.cache)
        self.space_root = self.arca_root / "research"
        self.project = arca.new_project(
            self.space_root, title="Demo Project", slug="demo", cache_path=self.cache
        )
        self.project_root = Path(self.project["project_ref"])

    # -- 第 1 级：显式参数 -------------------------------------------------

    def test_level1_explicit_space_path(self):
        ref = refs.resolve_space(str(self.space_root))
        self.assertEqual(ref.root, self.space_root.resolve())
        self.assertEqual(ref.space_id, "space_research")

    def test_level1_explicit_arca_path(self):
        ref = refs.resolve_arca(self.arca_root)
        self.assertEqual(ref.arca_id, "arca_demo")
        self.assertEqual([member.name for member in ref.members], ["research"])

    def test_level1_explicit_project_dir(self):
        ref = refs.resolve_project(str(self.project_root))
        self.assertEqual(ref.project_id, self.project["project_id"])
        self.assertEqual(ref.space_ref.root, self.space_root.resolve())

    # -- 第 2 级：arca 短名 -------------------------------------------------

    def test_level2_short_name_from_cache(self):
        ref = refs.resolve_space("research", start=self.root, cache_path=self.cache)
        self.assertEqual(ref.root, self.space_root.resolve())
        self.assertEqual(ref.short_name, "research")

    def test_level2_short_name_from_arca_members_without_cache(self):
        missing = self.root / "no" / "spaces.json"
        ref = refs.resolve_space("research", start=self.space_root, cache_path=missing)
        self.assertEqual(ref.root, self.space_root.resolve())

    # -- P2-1 护栏：跨 arca 同短名，缓存不得压过祖先 members -----------------

    def test_short_name_prefers_ancestor_members_over_global_cache(self):
        """初审场景原样：A、B 各登记同名 `research`；缓存里 research 被 B 后写覆盖。

        在 A/docs 内解析 `research` 必须命中 A/research，不得落到 B/research。
        """

        other = self.root / "other-arca"
        arca.init_arca(other, name="other", space="research", cache_path=self.cache)
        arca.create_space(self.arca_root, name="docs", cache_path=self.cache)
        # 模拟后写覆盖：缓存里的 research 指向 B/research
        refs.register_space_in_cache("research", other / "research", path=self.cache)
        self.assertEqual(refs.load_spaces_cache(self.cache)["research"], str(other / "research"))

        resolved = refs.resolve_space(
            "research", start=self.space_root / "docs", cache_path=self.cache
        )
        self.assertEqual(resolved.root, self.space_root.resolve())
        self.assertNotEqual(resolved.root, (other / "research").resolve())

    def test_cache_pointing_outside_current_arca_is_refused(self):
        other = self.root / "other-arca"
        arca.init_arca(other, name="other", cache_path=self.cache)
        arca.create_space(other, name="scratch", cache_path=self.cache)
        with self.assertRaises(RefError) as ctx:
            refs.resolve_space("scratch", start=self.space_root, cache_path=self.cache)
        self.assertIn("跨 arca", str(ctx.exception))

    def test_cache_still_works_without_arca_context(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        resolved = refs.resolve_space("research", start=elsewhere, cache_path=self.cache)
        self.assertEqual(resolved.root, self.space_root.resolve())

    # -- 第 3 级：祖先标记 --------------------------------------------------

    def test_level3_ancestor_space_marker(self):
        nested = self.project_root / "sub" / "deeper"
        nested.mkdir(parents=True)
        ref = refs.resolve_space(None, start=nested)
        self.assertEqual(ref.root, self.space_root.resolve())

    def test_level3_ancestor_arca_single_member_falls_back(self):
        """SF-1：arca 内不指定 Space 且恰好 1 个成员 → 用该成员。"""

        ref = refs.resolve_space(None, start=self.arca_root)
        self.assertEqual(ref.root, self.space_root.resolve())
        self.assertEqual(ref.space_id, "space_research")
        self.assertEqual(ref.short_name, "research")

    def test_level3_ancestor_arca_legacy_home_still_falls_back(self):
        """SF-1 兼容：旧 arca 有名为 home 的成员 → 仍按 home 兜底（即使有其它成员）。"""

        legacy = self.root / "legacy-arca"
        arca.init_arca(legacy, name="legacy", space="home", cache_path=self.cache)
        arca.create_space(legacy, name="research", cache_path=self.cache)
        ref = refs.resolve_space(None, start=legacy)
        self.assertEqual(ref.root, (legacy / "home").resolve())
        self.assertEqual(ref.space_id, "space_home")

    def test_level3_ancestor_arca_single_member_dir_missing_is_actionable(self):
        """P3-3：唯一成员目录缺失时，报错要给出可操作的 --force 补建路径。"""

        lost = self.root / "lost-arca"
        arca.init_arca(lost, name="lost", space="research", cache_path=self.cache)
        shutil.rmtree(lost / "research")
        with self.assertRaises(RefError) as ctx:
            refs.resolve_space(None, start=lost)
        message = str(ctx.exception)
        self.assertIn("目录缺失", message)
        self.assertIn("--force", message)

    def test_level3_ancestor_arca_without_space_is_refused(self):
        """SF-1：0 个成员 → 报错并提示先 `sa space create`。"""

        empty = self.root / "empty-arca"
        arca.init_arca(empty, name="empty", cache_path=self.cache)
        with self.assertRaises(RefError) as ctx:
            refs.resolve_space(None, start=empty)
        self.assertIn("sa space create", str(ctx.exception))

    def test_level3_ancestor_arca_with_multiple_spaces_requires_explicit(self):
        """SF-1：多个成员且无 home → 报错并列出成员，要求显式指定。"""

        multi = self.root / "multi-arca"
        arca.init_arca(multi, name="multi", space="alpha", cache_path=self.cache)
        arca.create_space(multi, name="beta", cache_path=self.cache)
        with self.assertRaises(RefError) as ctx:
            refs.resolve_space(None, start=multi)
        message = str(ctx.exception)
        self.assertIn("alpha", message)
        self.assertIn("beta", message)
        self.assertIn("显式指定", message)

    def test_level3_ancestor_arca_and_project(self):
        self.assertEqual(refs.resolve_arca(None, start=self.project_root).arca_id, "arca_demo")
        found = refs.find_ancestor_project(self.project_root / "sub")
        self.assertIsNotNone(found)  # 自子目录向上找到项目根
        self.assertEqual(found.project_id, self.project["project_id"])
        found = refs.find_ancestor_project(self.project_root)
        self.assertEqual(found.project_id, self.project["project_id"])

    def test_project_by_id_under_ancestor_space(self):
        ref = refs.resolve_project(self.project["project_id"], start=self.project_root)
        self.assertEqual(ref.project_id, self.project["project_id"])

    # -- 全失败 -------------------------------------------------------------

    def test_all_levels_fail(self):
        lonely = self.root / "lonely"
        lonely.mkdir()
        with self.assertRaises(RefError):
            refs.resolve_space(None, start=lonely)
        with self.assertRaises(RefError):
            refs.resolve_arca(None, start=lonely)
        with self.assertRaises(RefError):
            refs.resolve_project(None, start=lonely)
        with self.assertRaises(RefError):
            refs.resolve_space("unknown-name", start=lonely, cache_path=self.cache)

    def test_missing_project_record_is_rejected(self):
        empty = self.root / "empty-project"
        empty.mkdir()
        with self.assertRaises(RefError):
            refs.read_project_record(empty)
        (empty / "__record__.json").write_text(json.dumps({"schema": "wrong"}), encoding="utf-8")
        with self.assertRaises(RefError):
            refs.read_project_record(empty)


if __name__ == "__main__":
    unittest.main()
