"""M2-B · `sa verify` 版本链侦查（文本/blob 分离 + objects 完整性）。"""

from __future__ import annotations

import json
import shutil
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca import refs
from study_arca.cli import main
from study_arca.entity import _substrate

LFS_POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:" + b"a" * 64 + b"\n"
    b"size 123\n"
)


class VersionVerifyTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.git = shutil.which("git")
        assert self.git

    def _git(self, *args: str):
        return subprocess.run(
            [self.git, "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def _verify(self, *extra: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["verify", str(self.project_root), "--json", *extra])
        return code, json.loads(out.getvalue()), err.getvalue()

    def _root_page_id(self) -> str:
        record = json.loads(
            (self.project_root / "__record__.json").read_text(encoding="utf-8")
        )
        return record["root_page_id"]

    def test_clean_project_passes(self):
        code, payload, _ = self._verify()
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["version_chain"]["status"], "ok")
        self.assertEqual(payload["version_chain"]["tracked"]["blobs"], [])
        self.assertEqual(payload["version_chain"]["tracked"]["objects_tracked"], [])
        self.assertIsNotNone(payload["check"])

    def test_text_normalization_warning_is_non_blocking(self):
        attributes = self.project_root / ".gitattributes"
        original = attributes.read_text(encoding="utf-8")
        attributes.write_text("# no managed rule\n", encoding="utf-8")
        try:
            code, payload, _ = self._verify()
        finally:
            attributes.write_text(original, encoding="utf-8")
        self.assertEqual(code, 0)
        normalization = payload["version_chain"]["text_normalization"]
        self.assertTrue(
            any("large-text 注册与 hook" in item for item in normalization["warnings"]),
            normalization,
        )

    def test_manually_tracked_png_is_an_error(self):
        path = self.project_root / "manual.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        self._git("add", "manual.png")
        try:
            code, payload, _ = self._verify()
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertNotEqual(code, 0)
        vc = payload["version_chain"]
        self.assertEqual(vc["status"], "error")
        self.assertTrue(any(item["path"] == "manual.png" for item in vc["tracked"]["blobs"]))
        self.assertTrue(any("已跟踪 blob" in item for item in vc["errors"]))

    def test_unregistered_large_text_is_an_error(self):
        path = self.project_root / "huge.txt"
        path.write_bytes(b"x" * ((1 << 20) + 64))
        self._git("add", "huge.txt")
        try:
            code, payload, _ = self._verify()
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertNotEqual(code, 0)
        vc = payload["version_chain"]
        self.assertTrue(
            any(item["path"] == "huge.txt" for item in vc["large_text"]["unregistered"])
        )

    def test_tracked_objects_path_is_an_error(self):
        relative = "__files__/objects/ab/cd/" + "b" * 64
        path = self.project_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"object")
        self._git("add", "-f", relative)
        try:
            code, payload, _ = self._verify()
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertNotEqual(code, 0)
        vc = payload["version_chain"]
        self.assertIn(relative, vc["tracked"]["objects_tracked"])

    def test_tracked_cache_or_temp_path_is_an_error(self):
        for relative in ("__cache__/tracked.txt", "__temp__/tracked.txt"):
            with self.subTest(relative=relative):
                path = self.project_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("tracked\n", encoding="utf-8")
                self._git("add", "-f", relative)
                try:
                    code, payload, _ = self._verify()
                finally:
                    self._git("reset", "-q")
                    path.unlink(missing_ok=True)
                self.assertNotEqual(code, 0)
                vc = payload["version_chain"]
                self.assertIn(relative, vc["derived"]["tracked"])
                self.assertTrue(any("__cache__/__temp__ 被 git 跟踪" in item for item in vc["errors"]))

    def test_verify_opportunistically_cleans_expired_temp(self):
        import os
        import time

        root = self.project_root / "__temp__"
        root.mkdir(parents=True, exist_ok=True)
        old = root / "old.txt"
        old.write_text("old", encoding="utf-8")
        fresh = root / "fresh.txt"
        fresh.write_text("fresh", encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(old, (stamp, stamp))

        code, payload, _ = self._verify()

        self.assertEqual(code, 0, payload)
        self.assertIn("__temp__/old.txt", payload["temp_clean"]["removed"])
        self.assertTrue(fresh.is_file())

    def test_tracked_objects_pointer_is_allowed_in_lfs_mode(self):
        """blob-transport B1/B2：`lfs-swap` 下受跟踪的 **LFS 指针**允许（计入 pointers）。"""

        from study_arca import blob_transport

        blob_transport.write_mode(self.project_root, "lfs-swap")
        relative = "__files__/objects/ab/cd/" + "e" * 64
        path = self.project_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(LFS_POINTER)
        self._git("add", "-f", relative)
        try:
            code, payload, _ = self._verify()
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertEqual(code, 0, payload)
        vc = payload["version_chain"]
        self.assertEqual(vc["status"], "ok")
        self.assertEqual(vc["blob_transport"], "lfs-swap")
        self.assertEqual(vc["tracked"]["objects_tracked"], [])
        self.assertIn(relative, vc["tracked"]["objects_tracked_pointers"])
        self.assertFalse(any("objects 被 git 跟踪" in item for item in vc["errors"]))

    def test_tracked_objects_pointer_is_error_in_local_mode(self):
        """B2 初审 P2-2：local 模式受跟踪指针 = error（local 无 LFS 可拉）。"""

        relative = "__files__/objects/ab/cd/" + "f" * 64
        path = self.project_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(LFS_POINTER)
        self._git("add", "-f", relative)
        try:
            code, payload, _ = self._verify()
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertNotEqual(code, 0)
        vc = payload["version_chain"]
        self.assertEqual(vc["status"], "error")
        self.assertEqual(vc["blob_transport"], "local")
        self.assertIn(relative, vc["tracked"]["objects_tracked_pointers"])
        self.assertTrue(
            any("blob_transport=local" in item for item in vc["errors"]), vc["errors"]
        )

    def test_objects_pointer_is_reported_not_fetched(self):
        """未拉取的 LFS 指针：integrity 记 not_fetched（非 error），并给 git lfs pull 提示。"""

        project = refs.resolve_project(str(self.project_root))
        result = _substrate.put_file(
            project.space_ref,
            page_id=self._root_page_id(),
            filename="evidence.pdf",
            payload=b"%PDF-1.7 pointer-test",
            media_type="application/pdf",
        )
        sha = result["sha256"]
        object_path = (
            self.project_root / "__files__" / "objects" / sha[:2] / sha[2:4] / sha
        )
        self.assertTrue(object_path.is_file())
        object_path.write_bytes(LFS_POINTER)

        code, payload, _ = self._verify()
        self.assertEqual(code, 0, payload)
        objects = payload["version_chain"]["objects"]
        self.assertEqual(objects["state"], "not_fetched")
        self.assertEqual(len(objects["not_fetched"]), 1)
        detail = objects["not_fetched"][0]
        self.assertEqual(detail["sha256"], sha)
        self.assertEqual(detail["reason"], "not_fetched")
        self.assertIn("git lfs pull", objects["hint"])
        self.assertEqual(objects["missing"], [])
        self.assertEqual(objects["mismatch"], [])
        self.assertFalse(
            any(
                "对象缺失" in item or "对象字节与 manifest 不符" in item
                for item in payload["version_chain"]["errors"]
            )
        )

    def test_uppercase_objects_path_is_an_error(self):
        relative = "__FILES__/Objects/AB/CD/" + "d" * 64
        path = self.project_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"plain text\n")
        self._git("add", "-f", relative)
        try:
            code, payload, _ = self._verify()
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertNotEqual(code, 0)
        vc = payload["version_chain"]
        self.assertIn(relative, vc["tracked"]["objects_tracked"])

    def test_malformed_record_json_returns_clean_error(self):
        target = self.root / "bad-project"
        target.mkdir()
        (target / "__record__.json").write_text(
            json.dumps({"schema": "sa.project/1", "project_id": "not a valid id"}),
            encoding="utf-8",
        )
        err = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(err):
            code = main(["verify", str(target)])
        self.assertEqual(code, 2, err.getvalue())
        message = err.getvalue()
        self.assertIn("项目记录不可解析", message)
        self.assertNotIn("Traceback", message)

    def test_objects_integrity_reuses_wiki_judgement(self):
        project = refs.resolve_project(str(self.project_root))
        result = _substrate.put_file(
            project.space_ref,
            page_id=self._root_page_id(),
            filename="evidence.pdf",
            payload=b"%PDF-1.7 verify-objects",
            media_type="application/pdf",
        )
        self.assertEqual(result["storage"], "objects")

        code, payload, _ = self._verify()
        self.assertEqual(code, 0, payload)
        objects = payload["version_chain"]["objects"]
        self.assertEqual(objects["state"], "complete")
        self.assertGreaterEqual(objects["entries"], 1)
        # 对象区未进 git
        self.assertEqual(payload["version_chain"]["tracked"]["objects_tracked"], [])
        self.assertEqual(payload["version_chain"]["tracked"]["blobs"], [])

    def test_install_hooks_recreates_runner_and_script(self):
        hooks = self.project_root / ".arca" / "hooks"
        (hooks / "_runner.json").unlink()
        (hooks / "pre-commit").unlink()
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            code = main(
                ["verify", str(self.project_root), "--install-hooks"]
            )
        self.assertEqual(code, 0, out.getvalue())
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "installed")
        self.assertTrue((hooks / "_runner.json").is_file())
        self.assertTrue((hooks / "pre-commit").is_file())
        self.assertTrue(Path(payload["interpreter"]).is_file())

    def test_duplicate_page_id_fails_verify_and_check(self):
        """预存 P2：Space 出现重复 PageId（不产出快照）时 verify / project check 必须退非零。

        违反「宁可报缺失，不可误报完整」的旧行为：backend 以 notice + `model=None` 拒绝，
        arca 侧却因 errors 为空判 ok、status=skipped，exit 0。
        """

        root_page_meta = self.project_root / "__page__.json"
        duplicate_dir = self.project_root / "dup-copy"
        duplicate_dir.mkdir()
        (duplicate_dir / "__page__.json").write_bytes(root_page_meta.read_bytes())

        code, payload, _ = self._verify()
        self.assertEqual(code, 1, payload)
        report = payload["check"]
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["space"]["status"], "fail")
        self.assertIn("duplicate_page_id", report["space"]["detail"])

        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            check_code = main(["project", "check", str(self.project_root)])
        self.assertEqual(check_code, 1, out.getvalue() + err.getvalue())
        check_report = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(check_report["status"], "fail")
        self.assertIn("duplicate_page_id", check_report["space"]["detail"])


class HardlinksCriterionSourceTests(SessionWorkspaceTest):
    """SF-14：`hardlinks_allowed` 与按页判据同源（都走 `project_allows_hardlinks`）。

    混布场景：P1 = `lfs-dedup`、P2 = `local`。无论判据来自 `None`（内部构造 callable）
    还是调用方显式传入 callable，本项目自身的 `hardlinks_allowed` 都必须按**本项目模式**
    求值——不得因「传了 callable」就整体当作放行/拒绝。
    """

    def _new_project(self, slug: str, title: str):
        from session_support import FIXED_DATE

        from study_arca import arca as arca_ops

        payload = arca_ops.new_project(
            self.space_root, title=title, slug=slug, date=FIXED_DATE
        )
        return self.space_root / payload["project_id"], payload["root_page_id"]

    def test_callable_criterion_evaluates_own_project_mode(self):
        from study_arca import blob_transport
        from study_arca.version_verify import _inspect_objects

        p1_root = self.project_root
        blob_transport.write_mode(p1_root, "lfs-dedup")
        p2_root, _ = self._new_project("second", "Second")
        self.assertEqual(blob_transport.read_mode(p2_root), "local")

        space_ref = refs.resolve_project(str(p1_root)).space_ref
        criterion = blob_transport.hardlinks_criterion(space_ref)

        p1_called, _, _ = _inspect_objects(p1_root, deep=False, allow_hardlinks=criterion)
        p2_called, _, _ = _inspect_objects(p2_root, deep=False, allow_hardlinks=criterion)
        p1_default, _, _ = _inspect_objects(p1_root, deep=False)
        p2_default, _, _ = _inspect_objects(p2_root, deep=False)

        # callable 分支按本项目模式求值（混布下不得串味）
        self.assertTrue(p1_called["hardlinks_allowed"])
        self.assertFalse(p2_called["hardlinks_allowed"])
        # `None` 分支（内部构造判据）与显式 callable 完全一致
        self.assertEqual(p1_default["hardlinks_allowed"], p1_called["hardlinks_allowed"])
        self.assertEqual(p2_default["hardlinks_allowed"], p2_called["hardlinks_allowed"])
        # 两种分支都等于项目模式本身（唯一来源 = project_allows_hardlinks）
        self.assertEqual(
            p1_called["hardlinks_allowed"], blob_transport.project_allows_hardlinks(p1_root)
        )
        self.assertEqual(
            p2_called["hardlinks_allowed"], blob_transport.project_allows_hardlinks(p2_root)
        )

    def test_explicit_bool_still_overrides_all_pages(self):
        """显式布尔 = 调用方对全部页放行/拒绝（旧口径保留，与模式无关）。"""

        from study_arca.version_verify import _inspect_objects

        disabled, _, _ = _inspect_objects(self.project_root, deep=False, allow_hardlinks=False)
        enabled, _, _ = _inspect_objects(self.project_root, deep=False, allow_hardlinks=True)
        self.assertFalse(disabled["hardlinks_allowed"])
        self.assertTrue(enabled["hardlinks_allowed"])
