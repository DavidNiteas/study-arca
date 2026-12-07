"""1.0.1 · 页面正文基线接线（arca）：`project check` 必须检出正文偏离。

P7.2 终端追查的缺口：页面正文（plain 页的 `__index__.md`）没有预期声明，篡改只能被
「更新记录」不能被「检出」。本文件守最小交付：

- 受管写之后，`project check` 给 `page_baseline: ok`；
- 篡改页面正文（含 mtime 还原）→ 默认与 `--deep` 都报 `warn` + `page_body_drift`；
- 恢复字节 → 回到 ok；受管写（`project view`）按当前态重新背书并给 `drifted_before`。
"""

from __future__ import annotations

import os

from session_support import SessionWorkspaceTest

from study_arca import views
from study_arca.entity import check as check_mod


class PageBaselineContractTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register()
        self.payload = self.instantiate(template_id="stl-demo", title="会话 A", slug="a")
        self.session = self.session_ref(self.payload)
        # 受管写一次：catalog + page-baseline 都建立
        views.project_view(self.project)
        self.page_body = self.session.root / "progress" / "__index__.md"
        assert self.page_body.is_file()

    def _item(self, report: dict) -> dict:
        items = {item["name"]: item for item in report["space_checks"]}
        return items["page_baseline"]

    def test_check_reports_ok_after_managed_write(self):
        report = check_mod.check_project(self.project)
        assert report["status"] == "ok", check_mod.report_lines(report)
        assert report["page_verify"]["status"] == "ok"
        assert report["page_verify"]["drifted"] == 0
        assert self._item(report)["status"] == "ok"

    def test_tampered_page_body_is_detected_default_and_deep(self):
        stat = self.page_body.stat()
        self.page_body.write_bytes(
            self.page_body.read_bytes() + "伪造的结论：本页正文被手改。\n".encode("utf-8")
        )
        os.utime(self.page_body, ns=(stat.st_atime_ns, stat.st_mtime_ns))

        for deep in (False, True):
            report = check_mod.check_project(self.project, deep=deep)
            assert report["status"] == "warn", (deep, check_mod.report_lines(report))
            assert report["page_verify"]["drifted"] == 1, f"deep={deep}"
            item = self._item(report)
            assert item["status"] == "warn"
            assert "正文与上次受管写背书不一致" in item["detail"]

    def test_restore_returns_to_ok(self):
        original = self.page_body.read_bytes()
        self.page_body.write_bytes(b"tampered\n")
        assert check_mod.check_project(self.project)["status"] == "warn"

        self.page_body.write_bytes(original)
        report = check_mod.check_project(self.project, deep=True)
        assert report["status"] == "ok", check_mod.report_lines(report)
        assert report["page_verify"]["drifted"] == 0

    def test_managed_write_reendorses_hand_edit(self):
        self.page_body.write_bytes("手改的正文\n".encode("utf-8"))
        assert check_mod.check_project(self.project)["status"] == "warn"

        receipt = views.project_view(self.project)
        page_baseline = receipt["write_verify"]["page_baseline"]
        assert page_baseline["drifted_before"] == 1
        assert page_baseline["status"] in ("written", "unchanged")

        report = check_mod.check_project(self.project, deep=True)
        assert report["status"] == "ok", check_mod.report_lines(report)
        assert self.page_body.read_bytes() == "手改的正文\n".encode("utf-8")

    def test_new_space_endorses_root_page(self):
        """`space create` 是受管写：新建 Space 的第一次加载不该报「基线未建立」。"""

        from study_arca import arca as arca_ops
        from study_arca import refs
        from study_arca.entity import _substrate

        fresh = self.arca_root / "fresh"
        arca_ops.create_space(self.arca_root, name="fresh", cache_path=self.cache)
        space = refs.resolve_space(str(fresh), cache_path=self.cache)

        result = _substrate.load_space_result(space)
        assert result.page_verify["status"] == "ok"
        assert result.page_verify["checked"] == 1  # 只有空根页
        assert result.page_verify["drifted"] == 0
