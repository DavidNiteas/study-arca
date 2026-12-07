"""P7.2 校验目录缓存 + P7.3 增量写：产品层（arca）接线护栏。

性能数字在施工日志里；这里守**接线与口径**：

- `project list` / `project check` 的 `file_verify` 如实给 `catalog`/`full`/`skipped`；
- `SA_DEEP_VERIFY=1`（`project check --deep` 的底层）确实强制全量重哈希；
- 派生视图的写入回执给 `write_verify`，第二次同样的 view 是 no-op（不重写整棵树）；
- catalog 是派生缓存：`project list` 不把它报成「页面目录里的意外条目」。
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from session_support import SessionWorkspaceTest

from study_arca import arca as arca_ops
from study_arca import refs, views
from study_arca.entity import _substrate
from study_arca.entity import check as check_mod


class CatalogWiringTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register()
        self.payload = self.instantiate(template_id="stl-demo", title="会话 A", slug="a")
        self.session = self.session_ref(self.payload)

    def _refresh(self) -> None:
        """受管写一次，保证 `.wiki/catalog.json` 已建立且是最新的。"""

        views.project_view(self.project)

    def test_managed_write_creates_catalog_cache(self):
        self._refresh()
        assert (self.space_root / ".wiki" / "catalog.json").is_file()

    def test_project_list_does_not_report_catalog_as_unexpected(self):
        self._refresh()
        listing = arca_ops.list_projects(
            refs.resolve_space(str(self.space_root)), verify_files=False
        )
        codes = {item["code"] for item in listing["notices"]["unexpected"]}
        assert "page_dir_unexpected_entry" not in codes
        assert listing["file_verify"] == "skipped"

    def test_check_reports_catalog_mode_then_deep_reports_full(self):
        self._refresh()
        report = check_mod.check_project(self.project)
        assert report["file_verify"]["mode"] == "catalog"
        assert report["file_verify"]["hits"] >= 1
        assert report["file_verify"]["hash_at"]["oldest"]
        assert report["status"] == "ok"

        deep = check_mod.check_project(self.project, deep=True)
        assert deep["file_verify"]["mode"] == "full"
        assert deep["file_verify"]["hits"] == 0
        assert deep["file_verify"]["hashed"] >= 1

    def test_sa_deep_verify_env_forces_full_rehash(self):
        self._refresh()
        with patch.dict(os.environ, {"SA_DEEP_VERIFY": "1"}):
            result = _substrate.load_space_result(self.project.space_ref)
        assert (result.file_verify or {})["mode"] == "full"
        assert (result.file_verify or {})["hashed"] >= 1

    def test_project_view_write_verify_is_incremental(self):
        self._refresh()
        report = views.project_view(self.project)
        write = report["write_verify"]
        assert write["mode"] == "incremental"
        assert write["catalog"] == "ok"

        # 第二次同样的刷新：没有任何产物需要重写
        again = views.project_view(self.project)
        assert again["write_verify"]["written"] == 0
        assert again["write_verify"]["skipped"] >= 1

    def test_check_still_detects_hand_edited_card(self):
        """P7.1 的边界在 P7.2 下不能松动：手改卡字节 → 体检必须 fail。"""

        self._refresh()
        card = refs.read_session_card(self.session.root)  # 只读校验可用
        assert card["session_id"] == self.payload["session_id"]

        card_path = self.session.root / "__files__" / "session.json"
        # 同 JSON 语义、不同字节（尾部多一个换行）→ 手改必须被检出
        card_path.write_bytes(card_path.read_bytes() + b"\n")
        report = check_mod.check_project(self.project)
        statuses = {row["name"]: row["status"] for row in report["entities"][0]["checks"]}
        assert statuses["card_file_hash"] == "fail"


class ReadOnlyViewTests(SessionWorkspaceTest):
    def test_space_view_does_not_create_catalog(self):
        """纯只读视图（verify_files=False）连派生缓存都不建：零写入。"""

        self.register()
        self.instantiate(template_id="stl-demo", title="会话 B", slug="b")
        catalog = self.space_root / ".wiki" / "catalog.json"
        if catalog.exists():
            catalog.unlink()
        views.space_view(refs.resolve_space(str(self.space_root)))
        assert not catalog.exists()


if __name__ == "__main__":
    unittest.main()
