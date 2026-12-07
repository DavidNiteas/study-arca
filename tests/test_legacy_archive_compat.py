"""M3-A · 旧数据兼容：历史 `archive{}` 卡字段与 `__files__/archive/vN.json` 切片。

存量项目（含 hub 迁移实例）可能仍带 v0 归档残留。load 必须容忍、save 丢弃字段；
`__files__/archive/` 下的旧切片按普通文本文件存在，不参与语义、不报未登记。
"""

from __future__ import annotations

import json
import unittest

from session_support import SessionWorkspaceTest

from study_arca.entity import _substrate
from study_arca.entity import card as card_mod


class LegacyArchiveCompatTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="旧项目", slug="legacy")
        self.session = self.session_ref(payload)
        model, page_paths = _substrate.load_model(self.project.space_ref)
        rel = _substrate.rel_posix(self.project.space_ref.root, self.session.root)
        self.page_id = next(pid for pid, path in page_paths.items() if path == rel)
        self.card = card_mod.load_card(self.session)

    def _write_legacy(self) -> None:
        legacy = dict(self.card)
        legacy["archive"] = {"current": "v1", "versions": ["v1"]}
        inputs = dict(legacy.get("lifecycle_inputs") or {})
        inputs["archived_at"] = "2026-01-01T00:00:00+00:00"
        legacy["lifecycle_inputs"] = inputs
        _substrate.put_file(
            self.project.space_ref,
            page_id=self.page_id,
            filename="session.json",
            payload=(json.dumps(legacy, ensure_ascii=False, indent=2) + "\n").encode(),
            media_type="application/json",
        )
        slice_path = self.session.root / "__files__" / "archive" / "v1.json"
        slice_path.parent.mkdir(parents=True, exist_ok=True)
        slice_path.write_text('{"schema":"arca.archive/1"}\n', encoding="utf-8")

    def test_legacy_load_tolerates_and_save_drops(self):
        self._write_legacy()
        # load 必须容忍 archive 字段与 __files__/archive/ 子目录（无结构错误）
        model, _paths = _substrate.load_model(self.project.space_ref)
        loaded = card_mod.load_card(self.session)
        self.assertEqual(loaded["archive"]["current"], "v1")
        self.assertIn("archived_at", loaded["lifecycle_inputs"])

        # 任何一次受管 save 都丢弃归档字段（旧切片文件不动）
        card_mod.write_card(self.session, loaded)
        cleaned = card_mod.load_card(self.session)
        self.assertNotIn("archive", cleaned)
        self.assertNotIn("archived_at", cleaned["lifecycle_inputs"])
        self.assertTrue((self.session.root / "__files__" / "archive" / "v1.json").is_file())

        # 保存后 manifest 与字节一致（无 file_hash_mismatch）
        reloaded, _ = _substrate.load_model(self.project.space_ref)
        self.assertIn(self.page_id, reloaded.pages)


if __name__ == "__main__":
    unittest.main()
