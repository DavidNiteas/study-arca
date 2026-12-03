"""P2-2 护栏：`check_project` 只加载一次 Space，逐实体复用 model（不再 N 次全量扫描）。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from session_support import SessionWorkspaceTest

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


if __name__ == "__main__":
    unittest.main()
