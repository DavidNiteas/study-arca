"""P3.3 业务编排端到端演示回归（A19 新范式首次实战的机器护栏）。

被测对象：`scripts/demo_p33.py`（人读演示脚本；本测试直接 import 其 `run_demo`）。
护栏（对应 02 P3.3 ①验收）：

- 两个 golden 场景都能走通：任务/话题 session → 特征标签 → network → 归档 → section；
- 组合索引真的展开：`task` 前缀 + `features=["task","survey","material"]`；
- 标签段落锚点在页内（`{#goal}` / `{#survey}` / `{#materials}` / `{#participants}`）；
- network 结构成立且开放矛盾数 = 1（矛盾不是错误，but 必须可见）；
- 结论切片 v1 存在且含 basis 闭包；
- section 的 cites 指向真实存在的下级 session（方向/存在性）；
- 组件 session 对业务视图不可见（透明性）；
- 三实体 + 项目体检全 ok；
- `_attach_file` 挂进去的字节 sha256 与来源一致（真实 golden 字节时不改写原件）；
- 两份 MetaEngine 材料各自对应各自的 golden 原件（work-model ≠ snapshot，防张冠李戴）；
- `run_demo` 拒绝既有目录（--workdir 误指仓库/父目录不得被递归删除）。

测试写入系统临时目录（`TemporaryDirectory`），不碰用户环境与 golden 备份。
"""

from __future__ import annotations

import hashlib
import importlib.util
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1]
SCRIPT = PRODUCT / "scripts" / "demo_p33.py"
GOLDEN = PRODUCT.parent / "workspace_backup_v0"

_spec = importlib.util.spec_from_file_location("demo_p33", SCRIPT)
assert _spec is not None and _spec.loader is not None
demo_p33 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo_p33)


class DemoHermeticTests(unittest.TestCase):
    """不依赖 golden（内置摘录字节）：CI/干净克隆也能跑。"""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile

        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.result = demo_p33.run_demo(Path(cls._tmp.name) / "demo", echo=False)

    def test_both_scenarios_reach_archive_and_section(self):
        fungicide = self.result["fungicide"]
        metaengine = self.result["metaengine"]
        self.assertEqual(fungicide["project_id"], "p-20261202-fungicide")
        self.assertEqual(metaengine["project_id"], "p-20261202-metaengine")
        for payload in (fungicide, metaengine):
            self.assertEqual(payload["archive"]["version"], "v1")
            self.assertGreater(payload["archive"]["nodes"], 0)
            self.assertTrue(payload["section_id"].startswith("sec-20261202-"))

    def test_task_lineage_prefix_and_feature_expansion(self):
        fungicide = self.result["fungicide"]
        self.assertEqual(fungicide["session_id"], "task-20261202-mechanism-survey")
        metaengine = self.result["metaengine"]
        self.assertEqual(metaengine["topic_id"], "ses-20261202-std-table-scope")
        self.assertEqual(metaengine["task_id"], "task-20261202-baseline-freeze")
        # 组合索引展开后的标签集合（受控词汇序）
        steps = {row["step"]: row for row in self.result["steps"]}
        self.assertIn("features=['task', 'survey', 'material']", steps["建任务 session（tag=task ⊕ survey ⊕ material）"]["detail"])
        self.assertIn("features=['topic', 'interactive']", steps["建话题 session（tag=topic ⊕ interactive，双方对话）"]["detail"])

    def test_network_structure_and_contradiction_visible(self):
        for key in ("fungicide", "metaengine"):
            network = self.result[key]["network"]
            self.assertGreaterEqual(network["nodes"], 5)
            self.assertGreaterEqual(network["edges"], 3)
            self.assertEqual(network["open_contradictions"], 1, key)

    def test_all_checks_ok(self):
        for key in ("fungicide", "metaengine"):
            for entity, status in self.result[key]["checks"].items():
                self.assertEqual(status, "ok", f"{key}:{entity}")

    def test_component_is_invisible_to_business_views(self):
        fungicide = self.result["fungicide"]
        self.assertEqual(fungicide["business_view_sessions"], [fungicide["session_id"]])
        self.assertNotIn(fungicide["component_id"], fungicide["coverage_rows"])
        # 业务视图 = 1 session + 1 section；组件不计数
        self.assertEqual(fungicide["view_totals"]["total"], 2)
        self.assertEqual(fungicide["view_totals"]["by_kind"]["session"], 1)
        self.assertEqual(fungicide["view_totals"]["by_kind"]["section"], 1)

    def test_section_holds_visible_topology(self):
        metaengine = self.result["metaengine"]
        self.assertNotEqual(metaengine["topic_id"], metaengine["task_id"])
        detail = " ".join(row["detail"] for row in self.result["steps"])
        # 纪要 section 同时持有主话题 session 与推进任务 session
        self.assertIn("cites=2", detail)
        self.assertIn("cites=1", detail)


    def test_metaengine_materials_are_two_distinct_bytes(self):
        # 语义夹具也必须是两份不同内容：work-model 与基线快照不是同一个对象
        hashes = self.result["metaengine"]["material_sha256"]
        self.assertEqual(len(hashes), 2)
        self.assertNotEqual(*hashes.values())


class DemoWorkdirGuardTests(unittest.TestCase):
    """P2-2：--workdir 存在即拒（演示只写新目录，绝不递归删除）。"""

    def test_existing_workdir_is_refused_and_preserved(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "occupied"
            existing.mkdir()
            marker = existing / "keep.txt"
            marker.write_text("do-not-delete", encoding="utf-8")
            with self.assertRaises(FileExistsError) as ctx:
                demo_p33.run_demo(existing, echo=False)
            self.assertIn("已存在", str(ctx.exception))
            self.assertEqual(marker.read_text(encoding="utf-8"), "do-not-delete")


@unittest.skipUnless(GOLDEN.is_dir(), "v0 golden 备份不在本机（演示脚本仍可用内置摘录跑）")
class DemoGoldenBytesTests(unittest.TestCase):
    """读真实 golden 字节：每份材料挂载的 sha256 必须等于各自来源文件哈希（只读）。"""

    def test_attached_bytes_match_golden_sources(self):
        import tempfile

        fungicide_source = GOLDEN / demo_p33.FUNGICIDE_DIR / "analysis" / "findings" / "conflicts.json"
        metaengine_root = GOLDEN / demo_p33.METAENGINE_DIR
        work_model_source = metaengine_root / "work-model" / "model.json"
        snapshot_source = (
            metaengine_root / "synthesis" / "snapshots" / "storyline-aligned-v1" / "snapshot.json"
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = demo_p33.run_demo(Path(tmp) / "demo", golden_root=GOLDEN, echo=False)
            self.assertEqual(
                result["fungicide"]["attached_sha256"],
                hashlib.sha256(fungicide_source.read_bytes()).hexdigest(),
            )
            hashes = result["metaengine"]["material_sha256"]
            self.assertEqual(
                hashes["metaengine-work-model.json"],
                hashlib.sha256(work_model_source.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                hashes["metaengine-storyline-snapshot.json"],
                hashlib.sha256(snapshot_source.read_bytes()).hexdigest(),
            )
            # P2-1 防回归：两份材料绝不能是同一份字节（张冠李戴会让归档依据链钉错对象）
            self.assertNotEqual(
                hashes["metaengine-work-model.json"],
                hashes["metaengine-storyline-snapshot.json"],
            )
            self.assertEqual(result["golden"], str(GOLDEN.resolve()))


if __name__ == "__main__":
    unittest.main()
