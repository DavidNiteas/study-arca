"""1.0.2 · 页面正文确认（`sa project reconcile`）：手改 → WARN → 确认 → ok。

语义对齐 git staged：手改 = 工作区修改；reconcile = 显式背书入基线。默认 dry-run，
``--apply`` 才写；check 在确认前保持 WARN（可见信号不变），确认后回 ok。
"""

from __future__ import annotations

import contextlib
import io
import json

from session_support import SessionWorkspaceTest

from study_arca import views
from study_arca.cli import main
from study_arca.entity import check as check_mod
from study_arca.entity.reconcile import reconcile


class ProjectReconcileTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register()
        payload = self.instantiate(template_id="stl-demo", title="会话 A", slug="a")
        self.session = self.session_ref(payload)
        # 受管写一次：catalog + page-baseline 建立
        views.project_view(self.project)
        self.pages = sorted(self.session.root.rglob("__index__.md"))
        assert len(self.pages) >= 2

    def _tamper(self, count: int = 2) -> None:
        for index, path in enumerate(self.pages[:count]):
            path.write_bytes(
                path.read_bytes() + f"手改确认测试 {index}\n".encode("utf-8")
            )

    def test_three_state_hand_edit_warn_then_reconcile_ok(self):
        self._tamper(2)
        report = check_mod.check_project(self.project)
        assert report["status"] == "warn"
        assert report["page_verify"]["drifted"] >= 2

        dry = reconcile(self.project)
        assert dry["status"] == "dry-run"
        assert dry["dry_run"] is True
        assert dry["counts"]["drifted"] >= 2
        assert dry["applied"] == []
        # dry-run 不写：check 仍然 WARN
        assert check_mod.check_project(self.project)["status"] == "warn"

        applied = reconcile(self.project, apply=True)
        assert applied["status"] == "confirmed"
        assert applied["counts"]["applied"] >= 2
        assert applied["remaining"] == []
        # 正文没有被 reconcile 改写
        assert "手改确认测试 0" in self.pages[0].read_text(encoding="utf-8")

        report = check_mod.check_project(self.project)
        assert report["status"] == "ok", check_mod.report_lines(report)
        assert report["page_verify"]["drifted"] == 0

    def test_per_page_confirmation_leaves_other_drift_visible(self):
        self._tamper(2)
        dry = reconcile(self.project)
        assert dry["counts"]["drifted"] >= 2
        first = dry["drifted"][0]["page_id"]

        one = reconcile(self.project, apply=True, page_ids=[first])
        assert one["applied"] == [first]
        assert one["remaining"], "另一页漂移必须仍然可见"
        assert check_mod.check_project(self.project)["status"] == "warn"

        rest = reconcile(self.project, apply=True)
        assert rest["remaining"] == []
        assert check_mod.check_project(self.project)["status"] == "ok"

    def test_stale_baseline_entry_is_reported_and_pruned_on_confirm_all(self):
        baseline_path = self.project.space_ref.root / ".wiki" / "page-baseline.json"
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
        data["entries"].append(
            {
                "page_id": "page-stale-ghost",
                "path": f"{self.project.project_id}/ghost",
                "body_sha256": "0" * 64,
                "endorsed_at": "",
            }
        )
        baseline_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        dry = reconcile(self.project)
        assert [item["page_id"] for item in dry["stale"]] == ["page-stale-ghost"]

        applied = reconcile(self.project, apply=True)
        assert applied["pruned_stale"] == ["page-stale-ghost"]
        assert reconcile(self.project)["stale"] == []

    def test_page_selection_outside_scope_is_rejected(self):
        from study_arca.entity.errors import SessionError

        with self.assertRaises(SessionError):
            reconcile(self.project, apply=True, page_ids=["page-does-not-exist"])

    def test_cli_json_dry_run(self):
        self._tamper(1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["project", "reconcile", str(self.project_root), "--json"])
        assert code == 0
        payload = json.loads(out.getvalue().strip().splitlines()[-1])
        assert payload["status"] == "dry-run"
        assert payload["command"] == "project reconcile"
        assert payload["counts"]["drifted"] >= 1
