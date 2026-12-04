"""P2-2 护栏：`check_project` 只加载一次 Space，逐实体复用 model（不再 N 次全量扫描）。

P7.1 追加：读侧降档（只读视图 `verify_files=False`）**不得**波及 `check`——手改卡字节后
`check_project` 仍要报 `file_hash_mismatch`，而只读视图如实标注 `file_verify=skipped`
并继续可用。两条测试互相咬合，防止以后有人把默认值改反。
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from session_support import SessionWorkspaceTest

from study_arca import views
from study_arca.entity import _substrate
from study_arca.entity import check as check_mod


class CheckProjectModelReuseTests(SessionWorkspaceTest):
    def test_check_project_loads_space_once(self):
        self.register()
        for index in range(3):
            self.instantiate(
                template_id="stl-demo", title=f"会话 {index}", slug=f"s-{index}"
            )
        with patch.object(
            _substrate, "load_model_lenient", wraps=_substrate.load_model_lenient
        ) as spy:
            report = check_mod.check_project(self.project)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["counts"]["ok"], 3)


class ReadSideDowngradeTests(SessionWorkspaceTest):
    """P7.1：只读视图降档 / 体检保持全量校验 的语义边界。"""

    def setUp(self) -> None:
        super().setUp()
        self.register()
        self.payload = self.instantiate(template_id="stl-demo", title="会话 A", slug="a")
        self.session = self.session_ref(self.payload)

    def _tamper_card(self) -> None:
        """绕过承载层直写卡字节（多加一个换行）：JSON 仍合法，但 sha256 与 manifest 不符。"""

        path = self.session.card_path
        path.write_bytes(path.read_bytes() + b"\n")

    def test_check_still_fails_on_tampered_card(self):
        self._tamper_card()
        report = check_mod.check_project(self.project)
        self.assertEqual(report["space"]["status"], "fail")
        self.assertIn("file_hash_mismatch", report["space"]["detail"])

    def test_read_view_labels_skipped_verify_and_stays_usable(self):
        self._tamper_card()
        report = views.space_view(self.project.space_ref)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["file_verify"], "skipped")
        self.assertEqual(report["count"], 1)


if __name__ == "__main__":
    unittest.main()
