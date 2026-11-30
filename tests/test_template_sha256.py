"""`template_sha256` 钉卡与漂移检测（P2.4 任务⑤，承接 P2.2 初审 P3-1）。

护栏：

- 新卡带模板文件内容 sha256（老卡缺该键读容忍——可选键，0.x 不 bump schema）；
- `template register --force` 覆盖同版本 → stderr `[WARN]` + 回执 `overwritten/previous_sha256`；
- 覆盖后：**旧实例** `sa session show` 报漂移警告（卡内 sha ≠ 当前文件 sha），
  **新实例** 拿到新内容的新 sha（既有实例内容不自动更新）。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from session_support import FIXED_DATE, template_data

from study_arca import refs
from study_arca.cli import main
from study_arca.session import card as card_mod
from study_arca.session import instantiate as instantiate_mod
from study_arca.session import registry as registry_mod
from study_arca.session import template as template_mod
from study_arca import arca as arca_ops


class TemplateShaTests(unittest.TestCase):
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
        arca_ops.init_arca(self.arca_root, name="demo", cache_path=self.cache)
        arca_ops.create_space(self.arca_root, name="research", cache_path=self.cache)
        payload = arca_ops.new_project(
            self.space_root, title="Demo", slug="demo", date=FIXED_DATE
        )
        self.project_root = self.space_root / payload["project_id"]
        self.project = refs.resolve_project(str(self.project_root))
        self.registry = registry_mod.TemplateRegistry(project=self.project)

    # -- 工具 ---------------------------------------------------------------

    def register(self, data: dict | None = None, *, force: bool = False) -> dict:
        return self.registry.register(
            template_mod.parse_template(data or template_data()), force=force
        )

    def instantiate(self, *, slug: str = "s", title: str = "S") -> dict:
        return instantiate_mod.instantiate(
            self.project, template_id="stl-demo", title=title, slug=slug, date=FIXED_DATE
        )

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    # -- 用例 ---------------------------------------------------------------

    def test_new_card_pins_template_file_sha256(self):
        receipt = self.register()
        payload = self.instantiate()
        card = card_mod.load_card(
            refs.SessionRef(payload["session_id"], self.project, Path(payload["session_ref"]))
        )
        expected = hashlib.sha256(Path(receipt["path"]).read_bytes()).hexdigest()
        self.assertEqual(card["template_sha256"], expected)
        self.assertEqual(payload["template_sha256"], expected)
        self.assertEqual(receipt["sha256"], expected)

    def test_old_card_without_sha_is_tolerated(self):
        self.register()
        payload = self.instantiate()
        session = refs.SessionRef(
            payload["session_id"], self.project, Path(payload["session_ref"])
        )
        card = card_mod.load_card(session)
        card.pop("template_sha256")
        card_mod.validate_card(card)  # 老卡缺可选键不报错
        session.card_path.write_text(
            json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        loaded = card_mod.load_card(session)
        self.assertIsNone(loaded.get("template_sha256"))

    def test_bad_sha_value_is_rejected(self):
        self.register()
        payload = self.instantiate()
        session = refs.SessionRef(
            payload["session_id"], self.project, Path(payload["session_ref"])
        )
        card = card_mod.load_card(session)
        card["template_sha256"] = "not-a-sha"
        with self.assertRaises(card_mod.CardError):
            card_mod.validate_card(card)

    def test_force_overwrite_warns_and_old_instance_detects_drift(self):
        first = self.register()
        old = self.instantiate(slug="old", title="Old")

        changed = template_data(description="改写后的指引")
        path = self.root / "changed.json"
        path.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.run_cli(
            ["template", "register", str(self.project_root), "--file", str(path), "--force"]
        )
        self.assertEqual(code, 0, err)
        receipt = json.loads(out.strip())
        self.assertTrue(receipt["overwritten"])
        self.assertEqual(receipt["previous_sha256"], first["sha256"])
        self.assertNotEqual(receipt["sha256"], first["sha256"])
        self.assertIn("[WARN]", err, "--force 覆盖同版本必须在 stderr 告警")
        self.assertIn("sha256", err)

        # 旧实例 show → 漂移警告
        code, out, err = self.run_cli(["session", "show", str(Path(old["session_ref"]))])
        self.assertEqual(code, 0, err)
        show = json.loads(out.strip())
        self.assertIsNotNone(show["template_drift"])
        self.assertEqual(show["template_drift"]["drift"], "content_drift")
        self.assertEqual(show["template_drift"]["pinned"], first["sha256"])
        self.assertEqual(show["template_drift"]["current"], receipt["sha256"])
        self.assertIn("[WARN]", err)
        self.assertIn("漂移", err)

        # 新实例拿到新内容的新 sha
        new = self.instantiate(slug="new", title="New")
        self.assertEqual(new["template_sha256"], receipt["sha256"])
        self.assertNotEqual(new["template_sha256"], old["template_sha256"])

        # 未漂移的实例不告警
        code, out, err = self.run_cli(["session", "show", str(Path(new["session_ref"]))])
        self.assertIsNone(json.loads(out.strip())["template_drift"])
        self.assertNotIn("[WARN]", err)

    def test_show_warns_when_template_unregistered(self):
        self.register()
        payload = self.instantiate()
        (self.project_root / ".templates" / "stl-demo.1.json").unlink()
        code, out, err = self.run_cli(["session", "show", str(Path(payload["session_ref"]))])
        self.assertEqual(code, 0, err)
        show = json.loads(out.strip())
        self.assertEqual(show["template_drift"]["drift"], "unregistered")
        self.assertIn("[WARN]", err)


if __name__ == "__main__":
    unittest.main()
