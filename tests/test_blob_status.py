"""`sa blob status`（blob-transport B1）：四态计数 + 明细 + 退出码。"""

from __future__ import annotations

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca import refs
from study_arca.cli import main
from study_arca.entity import _substrate
from arca_wiki.adapters.filesystem import folds as folds_mod

LFS_POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:" + b"a" * 64 + b"\n"
    b"size 123\n"
)


class BlobStatusTests(SessionWorkspaceTest):
    def _attach(self, filename: str, payload: bytes) -> str:
        result = _substrate.put_file(
            refs.resolve_project(str(self.project_root)).space_ref,
            page_id=self._root_record()["root_page_id"],
            filename=filename,
            payload=payload,
            media_type="application/pdf",
        )
        self.assertEqual(result["storage"], "objects")
        return result["sha256"]

    def _root_record(self) -> dict:
        return json.loads(
            (self.project_root / "__record__.json").read_text(encoding="utf-8")
        )

    def _object_path(self, sha: str) -> Path:
        # 根页正好是项目根目录
        return self.project_root / "__files__" / "objects" / sha[:2] / sha[2:4] / sha

    def _status(self, *extra: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["blob", "status", str(self.project_root), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_four_states_counts_and_exit_code(self):
        present = self._attach("present.pdf", b"%PDF-1.7 present")
        pointer = self._attach("pointer.pdf", b"%PDF-1.7 pointer")
        missing = self._attach("missing.pdf", b"%PDF-1.7 missing")
        self._object_path(pointer).write_bytes(LFS_POINTER)
        self._object_path(missing).unlink()

        code, out, _ = self._status("--json")
        self.assertEqual(code, 1)  # 有 missing → 1
        self.assertEqual(out.count("\n"), 1)  # 单行
        report = json.loads(out)
        self.assertEqual(report["schema"], "sa.blob-status/1")
        self.assertEqual(
            report["counts"], {"present": 1, "not_fetched": 1, "folded": 0, "missing": 1}
        )
        by_status = {}
        for item in report["entries"]:
            by_status.setdefault(item["status"], []).append(item)
        self.assertEqual(by_status["not_fetched"][0]["sha256"], pointer)
        self.assertEqual(by_status["not_fetched"][0]["reason"], "not_fetched")
        self.assertEqual(by_status["missing"][0]["sha256"], missing)
        self.assertEqual(by_status["missing"][0]["reason"], "missing")
        self.assertIn("git lfs pull", report["hint"])
        self.assertTrue(self._object_path(present).is_file())

    def test_only_not_fetched_exits_zero_with_hint_in_lfs_mode(self):
        from study_arca import blob_transport

        blob_transport.write_mode(self.project_root, "lfs-swap")
        pointer = self._attach("pointer.pdf", b"%PDF-1.7 pointer")
        self._object_path(pointer).write_bytes(LFS_POINTER)

        code, out, _ = self._status("--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["mode"], "lfs-swap")
        self.assertEqual(report["state"], "not_fetched")
        self.assertEqual(report["counts"]["not_fetched"], 1)
        self.assertEqual(report["counts"]["missing"], 0)
        self.assertIn("git lfs pull", report["hint"])

    def test_pointer_in_local_mode_is_error(self):
        """B2 初审 P2-2：local 模式出现指针 → state=error/degraded，理由单列，退 1。"""

        pointer = self._attach("pointer.pdf", b"%PDF-1.7 pointer")
        self._object_path(pointer).write_bytes(LFS_POINTER)

        code, out, _ = self._status("--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["mode"], "local")
        self.assertEqual(report["state"], "error")
        self.assertTrue(report["degraded"])
        self.assertEqual(report["counts"]["not_fetched"], 1)
        self.assertTrue(
            any("pointer_in_local_mode" in item for item in report["errors"]),
            report["errors"],
        )
        self.assertIn("sa blob switch", report["hint"])

    def test_corrupt_object_reported_as_missing_with_state_kept(self):
        """broken（sha 不符）计入 missing 四态，但明细保留 state=broken/reason=sha_mismatch。"""

        sha = self._attach("bad.pdf", b"%PDF-1.7 corrupt-me")
        self._object_path(sha).write_bytes(b"tampered bytes\n")

        code, out, _ = self._status("--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["state"], "error")
        self.assertTrue(report["degraded"])
        self.assertEqual(report["counts"]["missing"], 1)
        entry = next(item for item in report["entries"] if item["status"] == "missing")
        self.assertEqual(entry["sha256"], sha)
        self.assertEqual(entry["state"], "broken")
        self.assertEqual(entry["reason"], "sha_mismatch")

    def test_bad_manifest_is_error_not_silent_ok(self):
        """坏 manifest（entries=0 的坏页）→ state=error、退 1（初审 P2）。"""

        self._attach("present.pdf", b"%PDF-1.7 present")
        manifest = self.project_root / "__files__" / "manifest.json"
        manifest.write_text("{not json", encoding="utf-8")

        code, out, _ = self._status("--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertNotEqual(report["state"], "ok")
        self.assertEqual(report["state"], "error")
        self.assertTrue(report["degraded"])
        self.assertTrue(report["errors"])
        self.assertTrue(report["broken_pages"])
        self.assertEqual(report["counts"]["present"], 0)

    def test_folded_object_counts_as_folded(self):
        """可信 fold 的 drop 锚点 + 字节不在位 → folded（不是 missing）。"""

        project = refs.resolve_project(str(self.project_root))
        sha = self._attach("folded.pdf", b"%PDF-1.7 folded")
        folds_mod.write_folds(
            str(project.space_ref.root),
            project.project_id,
            folds_mod.Folds(
                (
                    folds_mod.Fold(
                        fold_id="fold_0123456789abcdef",
                        created_at="2026-12-08T00:00:00+00:00",
                        reason="gc",
                        drop=(sha,),
                    ),
                )
            ),
        )
        self._object_path(sha).unlink()

        code, out, _ = self._status("--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["counts"]["folded"], 1)
        self.assertEqual(report["counts"]["missing"], 0)
        folded = [item for item in report["entries"] if item["status"] == "folded"]
        self.assertEqual(folded[0]["sha256"], sha)
        self.assertEqual(folded[0]["fold_id"], "fold_0123456789abcdef")

    def test_clean_project_exits_zero(self):
        self._attach("present.pdf", b"%PDF-1.7 present")
        code, out, _ = self._status("--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["counts"]["present"], 1)
        self.assertEqual(report["counts"]["missing"], 0)
        self.assertEqual(report["hint"], "")

    def test_human_output_lists_details(self):
        from study_arca import blob_transport

        blob_transport.write_mode(self.project_root, "lfs-swap")
        pointer = self._attach("pointer.pdf", b"%PDF-1.7 pointer")
        self._object_path(pointer).write_bytes(LFS_POINTER)
        code, out, err = self._status()
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertIn("not_fetched 1", err)
        self.assertIn("未拉取", err)
        self.assertIn(pointer[:12], err)
