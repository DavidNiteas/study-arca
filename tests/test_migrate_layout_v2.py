"""layout-v2（1.4.0）· 旧布局 → `__xxx__` 薄转换器。

覆盖：
1. 手造旧布局项目：dry-run 计划完整且零写入 → apply 后目录树/对象 sha/load_space/verify 全绿
   → 二次执行 already；
2. 真混杂（同位置新旧并存）→ conflict 非 0 且零改动；
3. 对象 sha 篡改 → apply 前拒绝，不进入改名；
4. 内嵌路径：已知 JSON 字段被改，散文不动，URL 只进 unknown；
5. 失败注入：单页回滚、已完成页保留、报告断点。
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from session_support import SessionWorkspaceTest

from arca_wiki.adapters.filesystem import backend as wiki_backend
from study_arca import refs
from study_arca.cli import main
from study_arca.migrate import layout_v2


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _snapshot(root: Path) -> dict[str, str]:
    """项目数据树快照（排除 .git；按相对路径 → sha256）。"""

    snapshot: dict[str, str] = {}
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name != ".git")
        for name in sorted(files):
            path = Path(current) / name
            snapshot[path.relative_to(root).as_posix()] = _sha(path.read_bytes())
    return snapshot


class LayoutV2MigrationTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.object_bytes = b"layout-v2 object payload\n"
        self.object_sha = _sha(self.object_bytes)
        self.session_rel = "ses-20261130-demo"
        self._oldify(self.project_root)
        self._git_commit_baseline()

    # -- 夹具 ---------------------------------------------------------------

    def _write_json(self, path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _oldify(self, root: Path) -> None:
        """把 arca 建出的新布局项目整体改回 1.4.0 之前的旧布局。"""

        # 页面四件套 / 项目根 record
        for new_name, old_name in (
            ("__page__.json", "page.json"),
            ("__index__.md", "index.md"),
            ("__record__.json", "record.json"),
        ):
            if (root / new_name).is_file():
                os.replace(root / new_name, root / old_name)

        # 根页 files/：一个对象 + 一个文本文件 + 报告工作区
        files = root / "files"
        (files / "objects" / self.object_sha[:2] / self.object_sha[2:4]).mkdir(parents=True)
        (files / "objects" / self.object_sha[:2] / self.object_sha[2:4] / self.object_sha).write_bytes(
            self.object_bytes
        )
        (files / "note.md").write_bytes(b"note body\n")
        note_sha = _sha(b"note body\n")
        self._write_json(
            files / "manifest.json",
            {
                "schema": "wiki-files/v2",
                "files": [
                    {
                        "file_id": "file_obj_demo",
                        "path": "doc.bin",
                        "media_type": "application/octet-stream",
                        "sha256": self.object_sha,
                        "size": len(self.object_bytes),
                        "storage": "objects",
                    },
                    {
                        "file_id": "file_note_demo",
                        "path": "note.md",
                        "media_type": "text/markdown",
                        "sha256": note_sha,
                        "size": len(b"note body\n"),
                    },
                ],
            },
        )

        # 报告工作区（内嵌旧路径的典型来源）
        report = files / "report" / "rpt-0001"
        self._write_json(
            report / "plan.json",
            {
                "schema": "sa.report-plan/1",
                "id": "rpt-0001",
                "title": "原始字节在 files/ 目录下",
                "source": {"content_path": "files/report/rpt-0001/document.json"},
                "external": "https://example.com/files/doc.pdf",
            },
        )
        self._write_json(
            report / "document.json",
            {"schema": "sa.report-document/1", "self": "files/report/rpt-0001/document.json"},
        )
        self._write_json(
            report / "manifest.json",
            {
                "schema": "sa.report-manifest/1",
                "artifacts": [
                    {
                        "id": "rpt-0001-html",
                        "path": "files/report/rpt-0001/document.json",
                        "sha256": "0" * 64,
                    }
                ],
            },
        )
        # P2-1 复现：同一文件两个字段持同一旧路径；另有一条目录型引用 `files/`
        self._write_json(
            report / "dups.json",
            {
                "a": "files/report/rpt-0001/document.json",
                "b": "files/report/rpt-0001/document.json",
                "dir": "files/",
            },
        )

        # 项目级大文本登记（页面相对路径，前缀是 session 目录）
        child_sha = _sha(b"child file\n")
        self._write_json(
            root / ".arca" / "large-text.json",
            {
                "schema": "sa.large-text/1",
                "entries": [
                    {
                        "path": f"{self.session_rel}/files/child.txt",
                        "size": len(b"child file\n"),
                        "sha256": child_sha,
                        "reason": "fixture",
                        "registered_at": "2026-11-30T00:00:00+00:00",
                    }
                ],
            },
        )

        # 子 session 页面 + 自己的 files/manifest.json
        session = root / self.session_rel
        self._write_json(
            session / "page.json",
            {
                "schema": "wiki-page/v1",
                "page_id": "page_demo_session",
                "title": "演示 session",
                "order": "000001",
                "content_profile": "plain-markdown/v1",
                "aliases": [],
            },
        )
        (session / "index.md").write_bytes("# 演示 session\n".encode("utf-8"))
        child_sha = _sha(b"child file\n")
        self._write_json(
            session / "files" / "manifest.json",
            {
                "schema": "wiki-files/v1",
                "files": [
                    {
                        "file_id": "file_child_demo",
                        "path": "child.txt",
                        "media_type": "text/plain",
                        "sha256": child_sha,
                        "size": len(b"child file\n"),
                    }
                ],
            },
        )
        (session / "files" / "child.txt").write_bytes(b"child file\n")

        # 旧项目的对象区忽略规则（对象字节本来就不进 git）
        gitignore = root / ".gitignore"
        text = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
        if "**/files/objects/" not in text:
            gitignore.write_text(text + ("\n" if text and not text.endswith("\n") else "") + "**/files/objects/\n", encoding="utf-8")

    def _git_commit_baseline(self) -> None:
        import subprocess

        subprocess.run(["git", "add", "-A"], cwd=self.project_root, check=True)
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@local", "commit", "-q", "-m", "fixture: old layout"],
            cwd=self.project_root,
            check=True,
        )

    # -- CLI 帮手 -----------------------------------------------------------

    def _run(self, *args: str) -> tuple[int, dict, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["migrate", "layout-v2", *args])
        payload = json.loads(out.getvalue().strip().splitlines()[-1])
        return code, payload, err.getvalue()

    def _assert_new_layout(self, root: Path) -> None:
        for path in root.rglob("*"):
            if ".git" in path.parts:
                continue
            self.assertNotEqual(path.name, "page.json")
            self.assertNotEqual(path.name, "index.md")
            self.assertNotEqual(path.name, "record.json")
            if path.is_dir():
                self.assertNotEqual(path.name, "files")
        self.assertTrue((root / "__record__.json").is_file())
        self.assertTrue((root / "__files__" / "manifest.json").is_file())

    # -- 测试 ---------------------------------------------------------------

    def test_old_project_dry_run_apply_idempotent(self) -> None:
        before = _snapshot(self.project_root)

        code, plan, _err = self._run(str(self.project_root), "--dry-run", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(plan["schema"], "sa.layout-migration-plan/1")
        self.assertEqual(plan["status"], "planned")
        self.assertEqual(plan["stats"]["pages"], 2)
        self.assertEqual(plan["stats"]["objects"], 1)

        renames = {(item["from"], item["to"]) for item in plan["renames"]}
        self.assertIn(("page.json", "__page__.json"), renames)
        self.assertIn(("files", "__files__"), renames)
        self.assertIn(("record.json", "__record__.json"), renames)
        self.assertIn((f"{self.session_rel}/page.json", f"{self.session_rel}/__page__.json"), renames)
        self.assertIn((f"{self.session_rel}/files", f"{self.session_rel}/__files__"), renames)

        edits = {(item["file"], item["field"]): item for item in plan["edits"]}
        plan_edit = edits[("files/report/rpt-0001/plan.json", "source.content_path")]
        self.assertEqual(plan_edit["old"], "files/report/rpt-0001/document.json")
        self.assertEqual(plan_edit["new"], "__files__/report/rpt-0001/document.json")
        self.assertIn((".arca/large-text.json", "entries[0].path"), edits)
        self.assertIn(".arca/large-text.json", {item["file"] for item in plan["edits"]})
        unknown_values = [item["value"] for item in plan["unknown"]]
        self.assertIn("https://example.com/files/doc.pdf", unknown_values)
        self.assertIn("files/", unknown_values)

        self.assertEqual(_snapshot(self.project_root), before, "dry-run 不得改任何字节")

        code, applied, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(applied["status"], "migrated")
        self.assertEqual(applied["applied"]["commit"]["status"], "committed")
        self._assert_new_layout(self.project_root)

        object_path = (
            self.project_root / "__files__" / "objects" / self.object_sha[:2] / self.object_sha[2:4] / self.object_sha
        )
        self.assertTrue(object_path.is_file())
        self.assertEqual(_sha(object_path.read_bytes()), self.object_sha)

        plan_doc = json.loads((self.project_root / "__files__/report/rpt-0001/plan.json").read_text(encoding="utf-8"))
        self.assertEqual(
            plan_doc["source"]["content_path"], "__files__/report/rpt-0001/document.json"
        )
        self.assertEqual(plan_doc["title"], "原始字节在 files/ 目录下", "散文里的 files/ 必须保持原样")
        self.assertEqual(plan_doc["external"], "https://example.com/files/doc.pdf")
        large = json.loads((self.project_root / ".arca/large-text.json").read_text(encoding="utf-8"))
        self.assertEqual(large["entries"][0]["path"], f"{self.session_rel}/__files__/child.txt")

        dups = json.loads((self.project_root / "__files__/report/rpt-0001/dups.json").read_text(encoding="utf-8"))
        self.assertEqual(dups["a"], "__files__/report/rpt-0001/document.json")
        self.assertEqual(dups["b"], "__files__/report/rpt-0001/document.json")
        self.assertEqual(dups["dir"], "files/", "目录型引用只进 unknown，不自动改")

        loaded = wiki_backend.load_space(str(self.space_root), verify_files=True)
        self.assertTrue(loaded.usable, [f"{e.code}: {e.message}" for e in loaded.errors][:10])
        self.assertIsNotNone(loaded.model)
        self.assertEqual(len(loaded.errors), 0)

        code, verify_payload, _err = self._run_verify()
        self.assertEqual(code, 0, verify_payload)

        stable = _snapshot(self.project_root)
        code, again, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(again["status"], "already")
        self.assertEqual(_snapshot(self.project_root), stable, "already 必须零写入")

    def test_strict_unknown_blocks_dry_run(self) -> None:
        before = _snapshot(self.project_root)
        code, result, _err = self._run(str(self.project_root), "--dry-run", "--strict", "--json")
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "conflict")
        self.assertTrue(any(item["kind"] == "unknown_reference" for item in result["conflicts"]))
        self.assertEqual(_snapshot(self.project_root), before)

    def test_space_target_does_not_descend_projects(self) -> None:
        # 项目是独立迁移单元：Space 根页目标只迁根页，不穿过项目边界
        code, result, _err = self._run(str(self.space_root), "--dry-run", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "already")
        self.assertEqual(result["stats"]["pages"], 1)
        self.assertEqual(result["renames"], [])
        self.assertEqual(result["edits"], [])
        self.assertEqual(result["unknown"], [])

    def test_edit_write_failure_rolls_back_whole_project(self) -> None:
        before = _snapshot(self.project_root)
        with patch.object(layout_v2, "_write_edits", side_effect=OSError("injected edit failure")):
            code, result, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["breakpoint"]["stage"], "embedded_paths")
        self.assertEqual(_snapshot(self.project_root), before, "编辑失败必须整项目回到迁移前")

        code, rerun, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 0, rerun)
        self.assertEqual(rerun["status"], "migrated")
        self._assert_new_layout(self.project_root)

    def test_partial_edit_write_failure_restores_bytes(self) -> None:
        # 写到一半失败（前几个文件已改写）：页面/record 回滚后，已写内容也要还原
        before = _snapshot(self.project_root)
        real_rename = layout_v2._rename

        def flaky(src: Path, dst: Path) -> None:
            if str(src).replace("\\", "/").endswith("dups.json.layout-v2.tmp"):
                raise OSError("injected mid-edit failure")
            real_rename(src, dst)

        with patch.object(layout_v2, "_rename", side_effect=flaky):
            code, result, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(_snapshot(self.project_root), before, "半途编辑写入也必须整项目回滚")

        code, rerun, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 0, rerun)
        self.assertEqual(rerun["status"], "migrated")

    def test_dirty_worktree_refused_before_apply(self) -> None:
        (self.project_root / "stray.txt").write_bytes(b"unrelated\n")
        before = _snapshot(self.project_root)
        code, result, _err = self._run(str(self.project_root), "--json")
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "conflict")
        self.assertTrue(any(item["kind"] == "worktree_dirty" for item in result["conflicts"]))
        self.assertEqual(_snapshot(self.project_root), before)
        self.assertTrue((self.project_root / "page.json").is_file())

    def test_mixed_layout_is_conflict_and_untouched(self) -> None:
        # 同一位置新旧并存（page.json + __page__.json）＝真冲突
        (self.project_root / "__page__.json").write_text(
            (self.project_root / "page.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        before = _snapshot(self.project_root)
        code, result, _err = self._run(str(self.project_root), "--json")
        self.assertNotEqual(code, 0)
        self.assertEqual(result["status"], "conflict")
        self.assertTrue(any(item["kind"] == "target_exists" for item in result["conflicts"]))
        self.assertEqual(_snapshot(self.project_root), before, "conflict 必须零改动")

    def test_tampered_object_refused_before_rename(self) -> None:
        obj = (
            self.project_root / "files" / "objects" / self.object_sha[:2] / self.object_sha[2:4] / self.object_sha
        )
        obj.write_bytes(b"tampered\n")
        code, result, _err = self._run(str(self.project_root), "--json")
        self.assertNotEqual(code, 0)
        self.assertEqual(result["status"], "conflict")
        self.assertTrue(any(item["kind"] == "object_sha_mismatch" for item in result["conflicts"]))
        self.assertTrue((self.project_root / "page.json").is_file(), "冲突时不得进入改名")
        self.assertTrue((self.project_root / "files" / "manifest.json").is_file())

    def test_page_failure_rolls_back_only_that_page(self) -> None:
        real_rename = layout_v2._rename

        def flaky(src: Path, dst: Path) -> None:
            if str(src).replace("\\", "/").endswith(f"{self.session_rel}/index.md"):
                raise OSError("injected failure")
            real_rename(src, dst)

        with patch.object(layout_v2, "_rename", side_effect=flaky):
            code, result, _err = self._run(str(self.project_root), "--json")

        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["breakpoint"]["page"], self.session_rel)
        self.assertTrue((self.project_root / "__page__.json").is_file(), "已完成页应保留新布局")
        self.assertFalse((self.project_root / "page.json").exists())
        session = self.project_root / self.session_rel
        self.assertTrue((session / "page.json").is_file(), "失败页应被反向搬回")
        self.assertTrue((session / "index.md").is_file())
        self.assertFalse((session / "__page__.json").exists())

    # -- 辅助 ---------------------------------------------------------------

    def _run_verify(self) -> tuple[int, dict, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["verify", str(self.project_root), "--json"])
        return code, json.loads(out.getvalue()), err.getvalue()


class LayoutV2PlanSchemaTests(SessionWorkspaceTest):
    def test_plan_shape_and_already_on_new_layout(self) -> None:
        code, result, _err = self._run(self.project_root)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "already")
        self.assertEqual(result["renames"], [])
        self.assertTrue(
            {"schema", "command", "target", "dry_run", "project", "renames", "edits",
             "unknown", "conflicts", "stats", "status"} <= set(result)
        )

    def test_already_ensures_gitignore_rules(self) -> None:
        gitignore = self.project_root / ".gitignore"
        text = gitignore.read_text(encoding="utf-8")
        gitignore.write_text(text.replace("**/__files__/objects/\n", ""), encoding="utf-8")

        code, result, _err = self._run(self.project_root)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "already")
        self.assertEqual(result["gitignore"]["status"], "updated")
        self.assertIn("**/__files__/objects/", gitignore.read_text(encoding="utf-8"))

    def _run(self, target: Path) -> tuple[int, dict, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["migrate", "layout-v2", str(target), "--json"])
        return code, json.loads(out.getvalue().strip().splitlines()[-1]), err.getvalue()
