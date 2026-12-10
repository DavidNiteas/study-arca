"""blob-transport B2：`blob_transport` 开关 + `local ⇄ lfs-swap` 迁移 + hook 放行指针。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

from session_support import FIXED_DATE, SessionWorkspaceTest

from study_arca import arca as arca_ops
from study_arca import blob_transport, refs, version_control
from study_arca.cli import main
from study_arca.entity import _substrate

LFS_GITATTRIBUTES_RULE = version_control.GITATTRIBUTES_LFS_RULE


def _git_lfs_available() -> bool:
    git = shutil.which("git")
    if not git:
        return False
    result = subprocess.run(
        [git, "lfs", "version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.returncode == 0 and "git-lfs" in (result.stdout + result.stderr)


REQUIRES_LFS = pytest.mark.skipif(
    not _git_lfs_available(), reason="需要 git-lfs（lfs-swap 生成指针）"
)


class BlobTransportTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.git = shutil.which("git")
        assert self.git, "测试需要 git"
        self.identity = ["-c", "user.name=blob-test", "-c", "user.email=blob@localhost"]

    # -- helpers -----------------------------------------------------------

    def _git(self, *args: str):
        return subprocess.run(
            [self.git, "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def _attach(self, filename: str, payload: bytes) -> str:
        result = _substrate.put_file(
            refs.resolve_project(str(self.project_root)).space_ref,
            page_id=self._record()["root_page_id"],
            filename=filename,
            payload=payload,
            media_type="application/pdf",
        )
        self.assertEqual(result["storage"], "objects")
        return result["sha256"]

    def _record(self) -> dict:
        return json.loads(
            (self.project_root / "__record__.json").read_text(encoding="utf-8")
        )

    def _object_path(self, sha: str) -> Path:
        return self.project_root / "__files__" / "objects" / sha[:2] / sha[2:4] / sha

    def _switch(self, *args: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["blob", "switch", str(self.project_root), *args])
        return code, out.getvalue(), err.getvalue()

    def _switch_json(self, mode: str):
        code, out, err = self._switch(mode, "--json")
        return code, json.loads(out) if out.strip() else None, err

    def _switch_dedup_json(self):
        """切到 lfs-dedup（--allow-unsupported）：本机 Windows 无 dedup 机制，仅用于模式测试。"""

        code, out, err = self._switch("lfs-dedup", "--allow-unsupported", "--json")
        return code, json.loads(out) if out.strip() else None, err

    def _status(self, root: Path, *extra: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["blob", "status", str(root), *extra])
        return code, out.getvalue(), err.getvalue()

    def _blob(self, action: str, *extra: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["blob", action, str(self.project_root), *extra])
        return code, out.getvalue(), err.getvalue()

    def _verify(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["verify", str(self.project_root), "--json"])
        payload = json.loads(out.getvalue()) if out.getvalue().strip() else None
        return code, payload, err.getvalue()

    def _can_hardlink(self, root: Path) -> bool:
        source = root / ".hl-probe-src"
        link = root / ".hl-probe-link"
        try:
            source.write_bytes(b"x")
            os.link(source, link)
            return True
        except OSError:
            return False
        finally:
            for path in (link, source):
                try:
                    path.unlink()
                except OSError:
                    pass

    def _commit(self, message: str):
        return subprocess.run(
            [self.git, "-C", str(self.project_root), *self.identity, "commit", "-q", "-m", message],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    # -- 开关读写 ----------------------------------------------------------

    def test_new_project_defaults_to_local(self):
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")
        self.assertEqual(self._record()["blob_transport"], "local")

    def test_write_mode_roundtrip_and_fail_closed(self):
        self.assertFalse(blob_transport.write_mode(self.project_root, "local"))
        self.assertTrue(blob_transport.write_mode(self.project_root, "lfs-swap"))
        self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-swap")
        # lfs-dedup 在校验层被接受（行为留 B3）
        self.assertTrue(blob_transport.write_mode(self.project_root, "lfs-dedup"))
        self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-dedup")
        with pytest.raises(blob_transport.BlobTransportError):
            blob_transport.write_mode(self.project_root, "bogus")
        self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-dedup")

    def test_unknown_record_value_is_fail_closed(self):
        record = self._record()
        record["blob_transport"] = "carrier-pigeon"
        (self.project_root / "__record__.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        with pytest.raises(blob_transport.BlobTransportError):
            blob_transport.read_mode(self.project_root)

    def test_missing_record_is_rejected(self):
        plain = self.root / "plain-dir"
        plain.mkdir()
        with pytest.raises(blob_transport.BlobTransportError):
            blob_transport.read_mode(plain)

    def test_write_mode_preserves_other_fields(self):
        before = self._record()
        blob_transport.write_mode(self.project_root, "lfs-swap")
        after = self._record()
        self.assertEqual(after["project_id"], before["project_id"])
        self.assertEqual(after["root_page_id"], before["root_page_id"])
        self.assertEqual(after["git"], before["git"])

    # -- 迁移 --------------------------------------------------------------

    @REQUIRES_LFS
    def test_switch_to_swap_stages_pointers_and_keeps_worktree_bytes(self):
        sha = self._attach("x.pdf", b"%PDF-1.7 payload")
        object_path = self._object_path(sha)
        original = object_path.read_bytes()

        code, receipt, err = self._switch_json("lfs-swap")
        self.assertEqual(code, 0, err)
        self.assertEqual(receipt["schema"], "sa.blob-switch/1")
        self.assertEqual(receipt["previous_mode"], "local")
        self.assertEqual(receipt["mode"], "lfs-swap")
        self.assertTrue(receipt["changed"])
        self.assertEqual(receipt["index"]["objects_tracked"], 1)

        attributes = (self.project_root / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn(LFS_GITATTRIBUTES_RULE, attributes)
        gitignore = (self.project_root / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn(version_control.GITIGNORE_OBJECTS_RULE, gitignore)

        rel = object_path.relative_to(self.project_root).as_posix()
        self.assertIn(rel, self._git("ls-files").stdout.splitlines())
        index_bytes = self._git("cat-file", "-p", f":{rel}").stdout.encode("utf-8")
        self.assertTrue(index_bytes.startswith(b"version https://git-lfs.github.com/spec/v1"))
        self.assertIn(f"oid sha256:{sha}".encode("ascii"), index_bytes)
        # 工作树仍是真实字节（lfs-swap 的零去重语义）
        self.assertEqual(object_path.read_bytes(), original)
        self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-swap")

        status = self._git("status", "--porcelain").stdout
        self.assertIn(f"A  {rel}", status)
        # 配置与记录一并 staged（一次 commit 即一致）
        self.assertIn("M  .gitattributes", status)
        self.assertIn("M  .gitignore", status)
        self.assertIn("M  __record__.json", status)

    @REQUIRES_LFS
    def test_roundtrip_is_byte_identical_and_does_not_accumulate_markers(self):
        """B2 初审 P2-3：3 轮 swap→local 后三个 dotfile 字节与初始完全一致。"""

        self._attach("x.pdf", b"%PDF-1.7 payload")
        names = (".gitattributes", ".gitignore", "__record__.json")
        initial = {name: (self.project_root / name).read_bytes() for name in names}
        self.assertEqual(initial[".gitattributes"].count(b"# --- study-arca"), 1)
        self.assertEqual(initial[".gitignore"].count(b"# --- study-arca"), 1)

        for round_no in range(1, 4):
            swapped = self._switch_json("lfs-swap")[1]
            self.assertTrue(swapped["changed"], round_no)
            restored = self._switch_json("local")[1]
            self.assertTrue(restored["changed"], round_no)
            for name in names:
                self.assertEqual(
                    (self.project_root / name).read_bytes(),
                    initial[name],
                    f"round {round_no}: {name} 未回到初始字节",
                )
            self.assertEqual(
                initial[".gitattributes"].count(b"# --- study-arca"),
                (self.project_root / ".gitattributes")
                .read_bytes()
                .count(b"# --- study-arca"),
            )
            self.assertEqual(
                initial[".gitignore"].count(b"# --- study-arca"),
                (self.project_root / ".gitignore").read_bytes().count(b"# --- study-arca"),
            )
        self.assertFalse(self._switch_json("local")[1]["changed"])

    @REQUIRES_LFS
    def test_failed_migration_rolls_back_everything(self):
        """B2 初审 P2-1：回读校验失败 → 索引与 dotfile 全部还原（全有或全无）。"""

        from unittest.mock import patch

        sha = self._attach("x.pdf", b"%PDF-1.7 payload")
        object_path = self._object_path(sha)
        rel = object_path.relative_to(self.project_root).as_posix()
        names = (".gitattributes", ".gitignore", "__record__.json")
        before = {name: (self.project_root / name).read_bytes() for name in names}

        with patch.object(blob_transport, "_blob_contents", return_value={}):
            with self.assertRaises(blob_transport.BlobTransportError) as ctx:
                blob_transport.switch_mode(self.project_root, "lfs-swap")
        self.assertIn("已回滚", str(ctx.exception))

        for name in names:
            self.assertEqual((self.project_root / name).read_bytes(), before[name], name)
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")
        self.assertEqual(self._git("check-ignore", "-q", rel).returncode, 0)
        tracked = self._git("ls-files").stdout.splitlines()
        self.assertNotIn(rel, tracked)
        staged = [
            line
            for line in self._git("status", "--porcelain").stdout.splitlines()
            if line[:1] not in (" ", "?", "!")  # 第一列 = 索引状态（排除未跟踪/忽略）
        ]
        self.assertEqual(staged, [], "失败后不得留下 staged 改动")

    @REQUIRES_LFS
    def test_reverse_migration_failure_rolls_back_lfs_state(self):
        """复审 P1-1：`lfs-swap → local` 中途失败必须还原指针索引与 dotfile。"""

        from unittest.mock import patch

        sha = self._attach("x.pdf", b"%PDF-1.7 payload")
        rel = self._object_path(sha).relative_to(self.project_root).as_posix()
        blob_transport.switch_mode(self.project_root, "lfs-swap")

        names = (".gitattributes", ".gitignore", "__record__.json")
        before = {name: (self.project_root / name).read_bytes() for name in names}
        status_before = self._git("status", "--porcelain").stdout
        index_before = {
            path: state
            for path, state in blob_transport._index_state(self.project_root).items()
            if path == rel
        }
        self.assertEqual(len(index_before), 1)

        variants = (
            (
                "早期失败（restore_gitignore_rule）",
                patch.object(version_control, "restore_gitignore_rule", side_effect=RuntimeError("boom")),
            ),
            (
                "晚期失败（_stage_config）",
                patch.object(blob_transport, "_stage_config", side_effect=RuntimeError("boom")),
            ),
        )
        for label, patcher in variants:
            with self.subTest(label=label):
                with patcher:
                    with self.assertRaises(blob_transport.BlobTransportError) as ctx:
                        blob_transport.switch_mode(self.project_root, "local")
                self.assertIn("已回滚", str(ctx.exception))
                for name in names:
                    self.assertEqual(
                        (self.project_root / name).read_bytes(), before[name], f"{label}: {name}"
                    )
                self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-swap")
                self.assertEqual(
                    self._git("status", "--porcelain").stdout, status_before, label
                )
                index_now = {
                    path: state
                    for path, state in blob_transport._index_state(self.project_root).items()
                    if path == rel
                }
                self.assertEqual(index_now, index_before, f"{label}: 指针索引未还原")

        # 回滚后重试应成功
        receipt = blob_transport.switch_mode(self.project_root, "local")
        self.assertEqual(receipt["mode"], "local")
        self.assertNotIn(rel, self._git("ls-files").stdout.splitlines())
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")

    @REQUIRES_LFS
    def test_user_lines_survive_switch_back(self):
        """复审 P2-1：受管段里的用户注释/规则不得被段清理误删。"""

        from study_arca import version_control as VC

        self._attach("x.pdf", b"%PDF-1.7 payload")
        blob_transport.switch_mode(self.project_root, "lfs-swap")
        attributes = self.project_root / VC.GITATTRIBUTES_NAME
        user_comment = "# 用户备注：不是受管说明，切换不许删"
        user_rule = "*.md text"
        attributes.write_text(
            attributes.read_text(encoding="utf-8") + f"{user_comment}\n{user_rule}\n",
            encoding="utf-8",
        )

        blob_transport.switch_mode(self.project_root, "local")
        text = attributes.read_text(encoding="utf-8")
        self.assertIn(user_comment, text)
        self.assertIn(user_rule, text)
        self.assertNotIn(VC.GITATTRIBUTES_LFS_RULE, text)

        # 再往返一轮：用户行保持、字节稳定
        stable = attributes.read_bytes()
        blob_transport.switch_mode(self.project_root, "lfs-swap")
        blob_transport.switch_mode(self.project_root, "local")
        self.assertEqual(attributes.read_bytes(), stable)
        self.assertIn(user_comment, attributes.read_text(encoding="utf-8"))

    @REQUIRES_LFS
    def test_ensure_project_git_heals_lfs_hook_excludes_after_clone(self):
        """复审 P2-2：clone 后本地配置缺失 → ensure 自愈 exclude，hook 不进 `git add -A`。"""

        from study_arca import version_control as VC

        self._attach("x.pdf", b"%PDF-1.7 payload")
        blob_transport.switch_mode(self.project_root, "lfs-swap")
        self.assertEqual(self._commit("chore: lfs-swap").returncode, 0)
        hooks = VC.LFS_HOOK_EXCLUDES
        for hook in hooks:
            self.assertTrue((self.project_root / hook).is_file(), hook)

        # 模拟 clone：core.hooksPath 与 .git/info/exclude 都不随 clone 走
        self._git("config", "--unset", "core.hooksPath")
        exclude = VC.local_exclude_path(self.project_root)
        exclude.write_text("", encoding="utf-8")
        before = self._git("status", "--porcelain").stdout
        self.assertIn("?? .arca/hooks/post-checkout", before)

        VC.ensure_project_git(self.project_root, message="re-ensure")

        after = self._git("status", "--porcelain").stdout
        self.assertNotIn("?? .arca/hooks/", after)
        self.assertEqual(after.strip(), "")
        tracked = self._git("ls-files").stdout.splitlines()
        for hook in hooks:
            self.assertNotIn(hook, tracked)
        self.assertEqual(
            self._git("config", "core.hooksPath").stdout.strip(), VC.HOOKS_PATH_CONFIG
        )

    def test_pre_commit_rejects_git_lfs_forwarding_hooks(self):
        """复审 P2-2 护栏：git-lfs 转发 hook 被 stage 时直接拒（与模式无关）。"""

        from study_arca.hooks import pre_commit

        hook = self.project_root / ".arca" / "hooks" / "post-checkout"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self._git("add", "-f", ".arca/hooks/post-checkout")
        try:
            errors = pre_commit.check_staged(self.project_root)
        finally:
            self._git("reset", "-q")
            hook.unlink(missing_ok=True)
        reasons = [item["reason"] for item in errors]
        self.assertIn("lfs_hook_tracked", reasons)
        detail = next(item["detail"] for item in errors if item["reason"] == "lfs_hook_tracked")
        self.assertIn("git-lfs", detail)
        self.assertIn("info/exclude", detail)

    @REQUIRES_LFS
    def test_switch_stages_multiple_objects(self):
        shas = [self._attach(f"f{index}.pdf", f"%PDF-1.7 {index}".encode()) for index in range(3)]
        code, receipt, err = self._switch_json("lfs-swap")
        self.assertEqual(code, 0, err)
        self.assertEqual(receipt["index"]["objects_tracked"], 3)
        self.assertEqual(receipt["index"]["objects_staged_new"], 3)
        self.assertEqual(receipt["index"]["objects_on_disk"], 3)
        self.assertNotIn("warning", receipt)
        tracked = [
            path
            for path in self._git("ls-files").stdout.splitlines()
            if "__files__/objects/" in path
        ]
        self.assertEqual(len(tracked), 3)
        for sha in shas:
            self.assertTrue(self._object_path(sha).is_file())

    @REQUIRES_LFS
    def test_switch_is_idempotent(self):
        self._attach("x.pdf", b"%PDF-1.7 payload")
        first = self._switch_json("lfs-swap")[1]
        self.assertTrue(first["changed"])
        attributes = (self.project_root / ".gitattributes").read_bytes()
        gitignore = (self.project_root / ".gitignore").read_bytes()
        index = self._git("ls-files", "-s").stdout

        second = self._switch_json("lfs-swap")[1]
        self.assertFalse(second["changed"])
        self.assertEqual(second["index"]["objects_staged_new"], 0)
        self.assertEqual((self.project_root / ".gitattributes").read_bytes(), attributes)
        self.assertEqual((self.project_root / ".gitignore").read_bytes(), gitignore)
        self.assertEqual(self._git("ls-files", "-s").stdout, index)

    @REQUIRES_LFS
    def test_switch_back_restores_local(self):
        sha = self._attach("x.pdf", b"%PDF-1.7 payload")
        object_path = self._object_path(sha)
        self._switch_json("lfs-swap")

        code, receipt, err = self._switch_json("local")
        self.assertEqual(code, 0, err)
        self.assertEqual(receipt["previous_mode"], "lfs-swap")
        self.assertEqual(receipt["mode"], "local")
        self.assertEqual(receipt["index"]["objects_unstaged"], 1)

        attributes = (self.project_root / ".gitattributes").read_text(encoding="utf-8")
        self.assertNotIn(LFS_GITATTRIBUTES_RULE, attributes)
        gitignore = (self.project_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(version_control.GITIGNORE_OBJECTS_RULE, gitignore)
        self.assertTrue(object_path.is_file())
        rel = object_path.relative_to(self.project_root).as_posix()
        self.assertNotIn(rel, self._git("ls-files").stdout.splitlines())
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")
        self.assertFalse(self._switch_json("local")[1]["changed"])

    @REQUIRES_LFS
    def test_ensure_gitignore_respects_lfs_mode(self):
        self._attach("x.pdf", b"%PDF-1.7 payload")
        self._switch_json("lfs-swap")
        self.assertEqual(version_control.ensure_gitignore(self.project_root), ())
        gitignore = (self.project_root / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn(version_control.GITIGNORE_OBJECTS_RULE, gitignore)

    def test_switch_rejects_unknown_mode(self):
        code, _, err = self._switch("bogus")
        self.assertEqual(code, 2)
        self.assertIn("未知 blob_transport 模式", err)
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")

    @REQUIRES_LFS
    def test_switch_to_dedup_is_legal_and_explicit_dedup(self):
        """B3：lfs-dedup 成为合法目标态；切换只改 record，不自动 `git lfs dedup`。"""

        self._attach("x.pdf", b"%PDF-1.7 payload")
        self._switch_json("lfs-swap")
        code, receipt, err = self._switch_dedup_json()
        self.assertEqual(code, 0, err)
        self.assertEqual(receipt["mode"], "lfs-dedup")
        self.assertEqual(receipt["previous_mode"], "lfs-swap")
        self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-dedup")
        self.assertIn("git lfs dedup", receipt["next"])
        self.assertIn("不自动执行", receipt["next"])
        # 本机（Windows）机制不可用时，覆盖切换必须带 warning
        if receipt.get("dedup_probe", {}).get("status") != "ok":
            self.assertIn("无空间收益", receipt.get("warning", ""))
        # 幂等：同模式重复切换不再改动（当前已是 dedup，不重复探测/告警）
        again = self._switch_dedup_json()[1]
        self.assertFalse(again["changed"])

    def test_switch_requires_mode_argument(self):
        code, _, err = self._switch()
        self.assertEqual(code, 2)
        self.assertIn("<mode>", err)

    def test_removing_rules_preserves_user_lines(self):
        (self.project_root / ".gitignore").write_text(
            "# user\nmy-drafts/\n**/__files__/objects/\n", encoding="utf-8"
        )
        self.assertTrue(
            version_control.remove_gitignore_rule(
                self.project_root, version_control.GITIGNORE_OBJECTS_RULE
            )
        )
        text = (self.project_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("my-drafts/", text)
        self.assertNotIn("**/__files__/objects/", text)
        (self.project_root / ".gitattributes").write_text(
            "*.md text\n" + LFS_GITATTRIBUTES_RULE + "\n", encoding="utf-8"
        )
        self.assertTrue(
            version_control.remove_gitattributes_rule(
                self.project_root, LFS_GITATTRIBUTES_RULE
            )
        )
        text = (self.project_root / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.md text", text)
        self.assertNotIn("filter=lfs", text)

    # -- hook ---------------------------------------------------------------

    @REQUIRES_LFS
    def test_hook_allows_pointer_commit_and_rejects_real_bytes(self):
        sha = self._attach("x.pdf", b"%PDF-1.7 payload")
        self._switch_json("lfs-swap")
        rel = self._object_path(sha).relative_to(self.project_root).as_posix()

        first = self._commit("chore: lfs-swap")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("LFS 指针对象", first.stderr)
        tracked_in_commit = self._git("ls-tree", "-r", "--name-only", "HEAD").stdout
        self.assertIn(rel, tracked_in_commit.splitlines())

        # 真实字节仍拒：绕过 LFS 过滤器把原始字节直接塞进索引（`git add` 会转指针）
        raw_rel = "__files__/objects/ff/ee/" + "e" * 64
        raw = self.project_root / raw_rel
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(b"real object bytes, not a pointer\n")
        blob = self._git("hash-object", "-w", "--no-filters", "--", raw_rel).stdout.strip()
        self.assertTrue(blob, "hash-object 失败")
        self._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{raw_rel}")
        second = self._commit("raw bytes")
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("永不进 git", second.stdout + second.stderr)
        self._git("reset", "-q")

    def test_local_mode_staged_pointer_is_rejected(self):
        """B2 初审 P2-2：local 模式 `git add -f` 伪造指针 → hook 拒绝。"""

        rel = "__files__/objects/ff/ee/" + "e" * 64
        path = self.project_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:" + b"a" * 64 + b"\n"
        )
        self._git("add", "-f", rel)
        try:
            result = self._commit("local pointer")
        finally:
            self._git("reset", "-q")
            path.unlink(missing_ok=True)
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("blob_transport=local", combined)
        self.assertIn("sa blob switch", combined)

    @REQUIRES_LFS
    def test_pointer_commit_requires_staged_lfs_attributes(self):
        """P3-3 半套提交防护：只提交对象路径、不带 LFS 属性的 `.gitattributes` → 拒。"""

        sha = self._attach("x.pdf", b"%PDF-1.7 payload")
        self._switch_json("lfs-swap")
        rel = self._object_path(sha).relative_to(self.project_root).as_posix()

        partial = subprocess.run(
            [
                self.git,
                "-C",
                str(self.project_root),
                *self.identity,
                "commit",
                "-q",
                "-m",
                "partial pointer only",
                "--",
                rel,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(partial.returncode, 0)
        combined = partial.stdout + partial.stderr
        self.assertIn(".gitattributes", combined)
        self.assertIn("静默无效", combined)
        self.assertIn("lfs-swap", combined)

        full = self._commit("full lfs-swap")
        self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
        head = self._git("ls-tree", "-r", "--name-only", "HEAD").stdout.splitlines()
        self.assertIn(rel, head)
        self.assertIn(".gitattributes", head)

    # -- worktree（P3-2） ---------------------------------------------------

    @REQUIRES_LFS
    def test_switch_accepts_git_worktree_dot_git_file(self):
        """worktree 的 `.git` 是文件：不能按「目录存在」判断（否则误拒）。"""

        worktree = self.root / "wt-demo"
        added = self._git("worktree", "add", "-q", "-b", "wt-test", str(worktree))
        self.assertEqual(added.returncode, 0, added.stdout + added.stderr)
        self.assertTrue((worktree / ".git").is_file())
        self.assertTrue(version_control.is_git_repository(worktree))
        receipt = blob_transport.switch_mode(worktree, "lfs-swap")
        self.assertEqual(receipt["mode"], "lfs-swap")
        self.assertEqual(receipt["index"]["objects_tracked"], 0)

    # -- verify -------------------------------------------------------------

    @REQUIRES_LFS
    def test_verify_accepts_tracked_pointers_in_swap_mode(self):
        self._attach("x.pdf", b"%PDF-1.7 payload")
        self._switch_json("lfs-swap")
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["verify", str(self.project_root), "--json"])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        payload = json.loads(out.getvalue())
        chain = payload["version_chain"]
        self.assertEqual(chain["status"], "ok", chain["errors"])
        self.assertEqual(chain["blob_transport"], "lfs-swap")
        self.assertEqual(len(chain["tracked"]["objects_tracked_pointers"]), 1)
        self.assertEqual(chain["tracked"]["objects_tracked"], [])
        self.assertEqual(chain["derived"]["tracked"], [])

    # -- blob status --------------------------------------------------------

    def test_blob_status_reports_mode(self):
        code, out, _ = self._status(self.project_root, "--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["mode"], "local")

    def test_blob_status_ignores_other_projects_broken_pages(self):
        self._attach("x.pdf", b"%PDF-1.7 present")
        broken = arca_ops.new_project(
            self.space_root, title="Broken", slug="broken", date=FIXED_DATE
        )
        broken_root = self.space_root / broken["project_id"]
        record = json.loads((broken_root / "__record__.json").read_text(encoding="utf-8"))
        _substrate.put_file(
            refs.resolve_project(str(broken_root)).space_ref,
            page_id=record["root_page_id"],
            filename="y.pdf",
            payload=b"%PDF-1.7 other",
            media_type="application/pdf",
        )
        (broken_root / "__files__" / "manifest.json").write_text(
            "{not json", encoding="utf-8"
        )

        code, out, _ = self._status(self.project_root, "--json")
        self.assertEqual(code, 0, out)
        report = json.loads(out)
        self.assertEqual(report["state"], "ok")
        self.assertFalse(report["degraded"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["broken_pages"], [])
        self.assertEqual(report["counts"]["present"], 1)
        self.assertTrue(report["space_errors"], "Space 级错误应单列，不得静默")

        code, out, _ = self._status(broken_root, "--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["state"], "error")
        self.assertTrue(report["degraded"])
        self.assertTrue(report["broken_pages"])

    def test_blob_status_missing_object_degrades_to_error(self):
        """缺失对象经 integrity 判为坏页 → `state=error`（`state=missing` 是防御性分支）。

        B1 复审口径：`missing` 实际先落 broken/degraded；四态计数仍如实给出。
        """

        sha = self._attach("gone.pdf", b"%PDF-1.7 gone")
        self._object_path(sha).unlink()
        code, out, _ = self._status(self.project_root, "--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["state"], "error")
        self.assertTrue(report["degraded"])
        self.assertTrue(report["broken_pages"])
        self.assertEqual(report["counts"]["missing"], 1)

    # -- lfs-dedup（B3；机制仅 macOS / Linux） --------------------------------

    @REQUIRES_LFS
    def test_full_chain_roundtrip_is_byte_identical(self):
        """local → swap → dedup → swap → local：dotfile 字节回到初始、模式正确、幂等。"""

        self._attach("x.pdf", b"%PDF-1.7 dedup payload")
        names = (".gitattributes", ".gitignore", "__record__.json")
        initial = {name: (self.project_root / name).read_bytes() for name in names}

        expected = ["lfs-swap", "lfs-dedup", "lfs-swap", "local"]
        for mode in expected:
            if mode == "lfs-dedup":
                code, receipt, err = self._switch_dedup_json()
            else:
                code, receipt, err = self._switch_json(mode)
            self.assertEqual(code, 0, err)
            self.assertEqual(receipt["mode"], mode)
            self.assertEqual(blob_transport.read_mode(self.project_root), mode)
            self.assertTrue(receipt["changed"], mode)
            # 同模式重复切换：幂等
            repeat = (
                self._switch_dedup_json() if mode == "lfs-dedup" else self._switch_json(mode)
            )
            self.assertFalse(repeat[1]["changed"], mode)

        for name in names:
            self.assertEqual(
                (self.project_root / name).read_bytes(), initial[name], name
            )

    def test_dedup_switch_rejects_when_mechanism_unsupported(self):
        """机制探测不可用 → 默认拒绝、record 不变；`--allow-unsupported` 放行且回执带 warning。"""

        from unittest.mock import patch

        self._attach("x.pdf", b"%PDF-1.7 no-dedup")
        record_before = (self.project_root / "__record__.json").read_bytes()
        probe = {
            "status": "unsupported",
            "returncode": 2,
            "output": ["This system does not support de-duplication."],
            "elapsed_ms": 1,
        }
        with patch.object(blob_transport, "probe_dedup_support", return_value=probe):
            with self.assertRaises(blob_transport.BlobTransportError) as ctx:
                blob_transport.switch_mode(self.project_root, "lfs-dedup")
            message = str(ctx.exception)
            self.assertIn("lfs-dedup 仅支持", message)
            self.assertIn("lfs-swap", message)
            self.assertIn("--allow-unsupported", message)
            self.assertEqual(blob_transport.read_mode(self.project_root), "local")
            self.assertEqual(
                (self.project_root / "__record__.json").read_bytes(), record_before
            )

            receipt = blob_transport.switch_mode(
                self.project_root, "lfs-dedup", allow_unsupported=True
            )
        self.assertEqual(receipt["mode"], "lfs-dedup")
        self.assertIn("无空间收益", receipt["warning"])
        self.assertEqual(receipt["dedup_probe"]["status"], "unsupported")
        leftovers = [
            item.name
            for item in self.project_root.iterdir()
            if item.name.startswith(blob_transport.DEDUP_PROBE_PREFIX)
        ]
        self.assertEqual(leftovers, [])

    def test_probe_dedup_support_reports_platform_and_cleans_up(self):
        """机制探测在本机的实测输出：status 明确、耗时给出、项目根无残留。"""

        receipt = blob_transport.probe_dedup_support(self.project_root)
        self.assertIn(receipt["status"], ("ok", "unsupported", "error", "unavailable"))
        self.assertGreaterEqual(receipt["elapsed_ms"], 0)
        leftovers = [
            item.name
            for item in self.project_root.iterdir()
            if item.name.startswith(blob_transport.DEDUP_PROBE_PREFIX)
        ]
        self.assertEqual(leftovers, [])
        if sys.platform.startswith("win"):
            self.assertEqual(receipt["status"], "unsupported")
            self.assertIn("de-duplication", " ".join(receipt["output"]).lower())

    def test_probe_dedup_support_ignores_global_hooks(self):
        """P3-4：用户全局/模板 hook 不得让探测误报 error（commit 走 `--no-verify`）。

        造一个必然失败的全局 `pre-commit`：修前探测会停在 commit 步（status=error），
        macOS/Linux 上就会把可用的 dedup 误拒；修后探测能走到 dedup 步。
        """

        hooks = self.root / "hostile-hooks"
        hooks.mkdir()
        (hooks / "pre-commit").write_text(
            "#!/bin/sh\necho hostile hook >&2\nexit 1\n", encoding="utf-8"
        )
        config = self.root / "hostile-gitconfig"
        config.write_text(
            "[core]\n\thooksPath = " + hooks.as_posix() + "\n", encoding="utf-8"
        )
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}, clear=False):
            receipt = blob_transport.probe_dedup_support(self.project_root)
        joined = " ".join(receipt["output"])
        self.assertNotEqual(receipt["status"], "error", joined)
        self.assertNotIn("hostile hook", joined)

    @unittest.skipUnless(sys.platform.startswith("win"), "平台口径回归只在 Windows 断言")
    @REQUIRES_LFS
    def test_windows_dedup_switch_rejected_and_named(self):
        """Windows：`switch lfs-dedup` 默认拒绝，文案点名 Windows 与 lfs-swap；覆盖时带 warning。"""

        self._attach("x.pdf", b"%PDF-1.7 windows")
        code, out, err = self._switch("lfs-dedup", "--json")
        self.assertEqual(code, 2)
        self.assertIn("Windows", err)
        self.assertIn("lfs-swap", err)
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")

        code, receipt, err = self._switch_dedup_json()
        self.assertEqual(code, 0, err)
        self.assertEqual(receipt["mode"], "lfs-dedup")
        self.assertIn("本平台 dedup 机制不可用", receipt["warning"])

    def test_dedup_to_swap_warns_shared_bytes(self):
        """P2-6：dedup→swap 只改 record，不拆共享字节；回执必须 warning 给拆开指引。"""

        self._attach("x.pdf", b"%PDF-1.7 back")
        blob_transport.write_mode(self.project_root, "lfs-dedup")
        receipt = blob_transport.switch_mode(self.project_root, "lfs-swap")
        self.assertEqual(receipt["mode"], "lfs-swap")
        self.assertIn("共享字节", receipt.get("warning", ""))
        self.assertIn("git lfs pull --force", receipt.get("warning", ""))
        self.assertIn("git checkout -- <paths>", receipt.get("warning", ""))

    # -- P1-1 混布 Space：按页/按项目收敛 ------------------------------------

    def _new_project(self, slug: str, title: str) -> tuple[Path, str]:
        payload = arca_ops.new_project(
            self.space_root, title=title, slug=slug, date=FIXED_DATE
        )
        return self.space_root / payload["project_id"], payload["root_page_id"]

    def _attach_and_hardlink(self, project_root: Path, page_id: str, name: str) -> Path:
        proj = refs.resolve_project(str(project_root))
        result = _substrate.put_file(
            proj.space_ref,
            page_id=page_id,
            filename=name,
            payload=b"%PDF-1.7 " + name.encode("ascii"),
            media_type="application/pdf",
        )
        sha = result["sha256"]
        obj = project_root / "__files__" / "objects" / sha[:2] / sha[2:4] / sha
        alias = self.root / f"{name}.alias"
        os.link(obj, alias)
        self.assertGreater(obj.stat().st_nlink, 1)
        self.addCleanup(lambda: alias.unlink(missing_ok=True))
        return obj

    def _verify_project(self, root: Path):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["verify", str(root), "--json"])
        payload = json.loads(out.getvalue()) if out.getvalue().strip() else None
        return code, payload, err.getvalue()

    def test_mixed_space_verify_converges_per_project(self):
        """P1(dedup) + P2(local) 各有硬链接：verify P1 退 0，verify P2 退 1 且只含 P2。"""

        if not self._can_hardlink(self.project_root):
            self.skipTest("文件系统不支持硬链接")
        p1_root = self.project_root
        p1_page = self._record()["root_page_id"]
        p1_obj = self._attach_and_hardlink(p1_root, p1_page, "p1.pdf")
        self.assertTrue(p1_obj.is_file())
        blob_transport.write_mode(p1_root, "lfs-dedup")

        p2_root, p2_page = self._new_project("second", "Second")
        p2_obj = self._attach_and_hardlink(p2_root, p2_page, "p2.pdf")
        self.assertTrue(p2_obj.is_file())
        self.assertEqual(blob_transport.read_mode(p2_root), "local")

        code, payload, err = self._verify_project(p1_root)
        self.assertEqual(code, 0, err + json.dumps(payload, ensure_ascii=False)[:800])
        chain = payload["version_chain"]
        self.assertEqual(chain["status"], "ok", chain["errors"])
        self.assertTrue(chain["objects"]["hardlinks_allowed"])

        code, payload, err = self._verify_project(p2_root)
        self.assertEqual(code, 1, err)
        chain = payload["version_chain"]
        self.assertEqual(chain["status"], "error")
        combined = "\n".join(chain["errors"])
        self.assertIn("file_hardlink_target", combined)
        # 只含 P2 自己的问题：不得出现 P1 的项目 id / 对象路径
        self.assertNotIn("p1.pdf", combined)
        p1_id = p1_root.name
        self.assertNotIn(p1_id, combined)

        # sa project check P2 必须报出 P2 的硬链接（不因其它项目收敛而静默）
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["project", "check", str(p2_root)])
        self.assertEqual(code, 1)
        last = out.getvalue().strip().splitlines()[-1]
        report = json.loads(last)
        self.assertEqual(report["status"], "fail")
        self.assertIn("file_hardlink_target", report["space"]["detail"])

    def test_mixed_space_dedup_verify_lists_other_project_hardlinks(self):
        """SF-10：verify P1(dedup) 退 0，但 `space_errors` 列出 P2(local) 的硬链接违约。"""

        if not self._can_hardlink(self.project_root):
            self.skipTest("文件系统不支持硬链接")
        p1_root = self.project_root
        self._attach_and_hardlink(p1_root, self._record()["root_page_id"], "p1.pdf")
        blob_transport.write_mode(p1_root, "lfs-dedup")

        p2_root, p2_page = self._new_project("second", "Second")
        self._attach_and_hardlink(p2_root, p2_page, "p2.pdf")
        self.assertEqual(blob_transport.read_mode(p2_root), "local")

        code, payload, err = self._verify_project(p1_root)
        self.assertEqual(code, 0, err + json.dumps(payload, ensure_ascii=False)[:800])
        chain = payload["version_chain"]
        self.assertEqual(chain["status"], "ok", chain["errors"])
        self.assertTrue(chain["objects"]["hardlinks_allowed"])
        # 本项目错误为空，P2 的违约只进 space_errors（不降级本项目退出码）
        self.assertFalse(
            any("file_hardlink_target" in item for item in chain["errors"]),
            chain["errors"],
        )
        space_errors = chain["objects"].get("space_errors") or []
        self.assertTrue(space_errors, chain["objects"])
        self.assertTrue(
            any("file_hardlink_target" in item for item in space_errors), space_errors
        )
        # SF-17：不得只断言「有」——P2 的违约是 `space_errors` 的**全部**内容，
        # 且不得出现 P1 的任何标识（项目 id / 页 id / 对象路径）
        self.assertEqual(len(space_errors), 1, space_errors)
        joined = "\n".join(space_errors)
        self.assertIn(p2_root.name, joined)
        p1_record = self._record()
        self.assertNotIn(p1_record["project_id"], joined)
        self.assertNotIn(p1_record["root_page_id"], joined)
        self.assertNotIn("p1.pdf", joined)

    # -- P1-2 dedup 项目所在 Space 的核心命令不被 brick ----------------------
    def test_core_commands_work_in_dedup_project_space(self):
        if not self._can_hardlink(self.project_root):
            self.skipTest("文件系统不支持硬链接")
        self._attach_and_hardlink(
            self.project_root, self._record()["root_page_id"], "core.pdf"
        )
        blob_transport.write_mode(self.project_root, "lfs-dedup")

        # sa project new：同 Space 再建一个项目
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(
                ["project", "new", str(self.space_root), "--title", "Second", "--slug", "second"]
            )
        self.assertEqual(code, 0, err.getvalue())

        # sa network：init（写）+ show（读）
        self.register()
        session_payload = self.instantiate(
            template_id="stl-demo", title="Net Demo", slug="netdemo"
        )
        session = self.session_ref(session_payload)
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["network", "init", str(session.root)])
        self.assertEqual(code, 0, err.getvalue())
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["network", "show", str(session.root)])
        self.assertEqual(code, 0, err.getvalue())

        # aw 读命令：显式 --allow-hardlinks
        from arca_wiki.cli import main as aw_main

        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = aw_main(["--allow-hardlinks", "verify", str(self.space_root)])
        self.assertEqual(code, 0, err.getvalue() + out.getvalue()[:800])

    def test_blob_dedup_rejected_outside_dedup_mode(self):
        self._attach("x.pdf", b"%PDF-1.7 nope")
        code, out, err = self._blob("dedup", "--json")
        self.assertEqual(code, 2)
        self.assertIn("lfs-dedup", err)
        with pytest.raises(blob_transport.BlobTransportError):
            blob_transport.run_dedup(self.project_root)

    def test_blob_prune_rejects_local_mode(self):
        self._attach("x.pdf", b"%PDF-1.7 nope")
        code, out, err = self._blob("prune", "--json")
        self.assertEqual(code, 2)
        self.assertIn("LFS 模式", err)
        with pytest.raises(blob_transport.BlobTransportError):
            blob_transport.run_prune(self.project_root)

    @REQUIRES_LFS
    def test_blob_prune_invokes_git_lfs_prune_in_lfs_modes(self):
        blob_transport.write_mode(self.project_root, "lfs-swap")
        calls: list[tuple] = []

        def fake(root, *args):
            calls.append(args)
            return subprocess.CompletedProcess(["git", "lfs", *args], 0, "", "")

        with patch.object(blob_transport, "_run_lfs", fake):
            code, out, err = self._blob("prune", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [("prune",)])
        self.assertEqual(json.loads(out)["status"], "ok")
        # dedup 模式同样放行
        blob_transport.write_mode(self.project_root, "lfs-dedup")
        with patch.object(blob_transport, "_run_lfs", fake):
            code, out, _ = self._blob("prune", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("prune",), ("prune",)])

    @REQUIRES_LFS
    def test_blob_dedup_invokes_git_lfs_dedup_and_reports(self):
        """`sa blob dedup`：仅 dedup 模式；调用 `git lfs dedup` 并回执（含系统不支持时）。"""

        sha = self._attach("x.pdf", b"%PDF-1.7 dedup real")
        object_path = self._object_path(sha)
        self._switch_json("lfs-swap")
        self._switch_dedup_json()
        self.assertEqual(
            object_path.stat().st_nlink, 1, "切模式不应自动 dedup（显式动作）"
        )

        # 打桩成功路径：断言真实调用了 `git lfs dedup`、不自动 commit
        calls: list[tuple] = []

        def fake(root, *args):
            calls.append(args)
            return subprocess.CompletedProcess(["git", "lfs", *args], 0, "deduped", "")

        with patch.object(blob_transport, "_run_lfs", fake):
            code, out, err = self._blob("dedup", "--json")
        self.assertEqual(code, 0, out + err)
        receipt = json.loads(out)
        self.assertEqual(receipt["status"], "ok")
        self.assertEqual(calls, [("dedup",)])
        self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-dedup")

    @REQUIRES_LFS
    def test_blob_dedup_real_git_lfs_or_reports_unsupported(self):
        """真调 `git lfs dedup`：成功即字节共享（CoW `nlink==1` 或硬链接 `nlink>1`）且按 sha 在位。"""

        if not self._can_hardlink(self.project_root):
            self.skipTest("文件系统不支持硬链接")
        sha = self._attach("x.pdf", b"%PDF-1.7 dedup real2")
        object_path = self._object_path(sha)
        self._switch_json("lfs-swap")
        self._switch_dedup_json()

        code, out, err = self._blob("dedup", "--json")
        receipt = json.loads(out) if out.strip() else {}
        if receipt.get("status") == "ok":
            self.assertEqual(code, 0)
            # 双形态：现代 git-lfs 是 CoW（nlink 仍为 1）；旧式/手工才是硬链接
            self.assertIn(object_path.stat().st_nlink, (1, 2))
            self.assertEqual(object_path.read_bytes(), b"%PDF-1.7 dedup real2")
            verify_code, payload, verify_err = self._verify()
            self.assertEqual(
                verify_code, 0, verify_err + json.dumps(payload, ensure_ascii=False)
            )
            self.assertEqual(payload["version_chain"]["objects"]["state"], "complete")
        else:
            # Windows 上 git-lfs 明确不支持 dedup：命令本身仍要如实回执（非静默）
            self.assertEqual(code, 1)
            self.assertEqual(receipt["status"], "failed")
            self.assertIn("不支持", receipt["hint"])
            self.assertIn("Windows", receipt["hint"])
            self.assertEqual(object_path.stat().st_nlink, 1)

    @REQUIRES_LFS
    def test_verify_swap_rejects_hardlink_dedup_allows_it(self):
        """同一 nlink=2 对象：swap 模式 verify 报错；dedup 模式 verify 通过。"""

        if not self._can_hardlink(self.project_root):
            self.skipTest("文件系统不支持硬链接")
        sha = self._attach("x.pdf", b"%PDF-1.7 shared-inode")
        object_path = self._object_path(sha)
        alias = self.root / "alias.bin"
        os.link(object_path, alias)
        self.assertGreater(object_path.stat().st_nlink, 1)
        try:
            blob_transport.write_mode(self.project_root, "lfs-swap")
            code, payload, err = self._verify()
            self.assertEqual(code, 1, err)
            chain = payload["version_chain"]
            self.assertEqual(chain["status"], "error")
            self.assertFalse(chain["objects"]["hardlinks_allowed"])
            self.assertTrue(
                any("硬链接" in item for item in chain["errors"]), chain["errors"]
            )

            blob_transport.write_mode(self.project_root, "lfs-dedup")
            code, payload, err = self._verify()
            self.assertEqual(code, 0, err + json.dumps(payload, ensure_ascii=False))
            chain = payload["version_chain"]
            self.assertEqual(chain["status"], "ok", chain["errors"])
            self.assertTrue(chain["objects"]["hardlinks_allowed"])
            self.assertEqual(chain["objects"]["state"], "complete")

            # blob status 同样按模式区分
            code, out, _ = self._status(self.project_root, "--json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["allow_hardlinks"], True)
        finally:
            alias.unlink(missing_ok=True)

    @REQUIRES_LFS
    def test_save_allows_existing_hardlink_only_in_dedup_mode(self):
        """lfs-dedup 下对象已是硬链接时，双写（save）仍可探测为在位（不报 nlink 违约）。"""

        if not self._can_hardlink(self.project_root):
            self.skipTest("文件系统不支持硬链接")
        sha = self._attach("a.pdf", b"%PDF-1.7 first")
        object_path = self._object_path(sha)
        alias = self.root / "a-alias.bin"
        os.link(object_path, alias)
        try:
            blob_transport.write_mode(self.project_root, "lfs-dedup")
            # 再写一个新文件：save 会探测既有（硬链接）对象，dedup 模式须放行
            result = _substrate.put_file(
                refs.resolve_project(str(self.project_root)).space_ref,
                page_id=self._record()["root_page_id"],
                filename="b.pdf",
                payload=b"%PDF-1.7 second",
                media_type="application/pdf",
            )
            self.assertEqual(
                result["sha256"], hashlib.sha256(b"%PDF-1.7 second").hexdigest()
            )
            self.assertGreater(object_path.stat().st_nlink, 1, "既有对象仍应是硬链接")
        finally:
            alias.unlink(missing_ok=True)

    # -- P3 收口（B4）：按目录 memo / 提示去重 --------------------------------

    def test_page_allows_hardlinks_memoizes_space_root_resolve(self):
        """P3-5：`page_allows_hardlinks` 按目录 memo——多页不重复 resolve Space 根。

        旧实现每页 `Path.resolve()` + 每页再 resolve 一次根 → O(pages) 次；收口后根只解析一次。
        """

        space = refs.resolve_project(str(self.project_root)).space_ref
        space_root = Path(str(space.root))
        page_rels = []
        for name in ("aa", "bb", "cc", "dd", "ee"):
            (self.project_root / name).mkdir()
            page_rels.append(name)
        blob_transport._RESOLVED_SPACE_ROOT.clear()
        blob_transport._PAGE_PROJECT_CACHE.clear()
        calls: list[Path] = []
        original = Path.resolve

        def counting(resolve_self, *args, **kwargs):
            calls.append(resolve_self)
            return original(resolve_self, *args, **kwargs)

        with patch.object(Path, "resolve", counting):
            results = [
                blob_transport.page_allows_hardlinks(space, rel) for rel in page_rels
            ]
        self.assertEqual(results, [False] * len(page_rels))
        root_calls = [path for path in calls if path == space_root]
        self.assertEqual(len(root_calls), 1, calls)

    def test_dedup_to_swap_guidance_not_duplicated(self):
        """P3-6：dedup→swap 的「拆共享字节」指引只出现一处（warning），next 不再重复。"""

        self._attach("x.pdf", b"%PDF-1.7 once")
        blob_transport.write_mode(self.project_root, "lfs-dedup")
        receipt = blob_transport.switch_mode(self.project_root, "lfs-swap")
        self.assertIn("共享字节", receipt["warning"])
        self.assertIn("git lfs pull --force", receipt["warning"])
        self.assertNotIn("共享字节", receipt["next"])
        self.assertNotIn("git lfs pull --force", receipt["next"])


class RecordFormatFidelityTests(SessionWorkspaceTest):
    """SF-8：`write_mode` / `ensure_mode_field` 逐字节保真（缩进/行尾/键序/结尾换行）。"""

    def _record(self) -> dict:
        return json.loads(
            (self.project_root / "__record__.json").read_text(encoding="utf-8")
        )

    def _styles(self, record: dict) -> dict[str, bytes]:
        compact = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        spaced = json.dumps(record, ensure_ascii=False, indent=2)
        tabbed = json.dumps(record, ensure_ascii=False, indent="\t")
        return {
            "tab-lf": (tabbed + "\n").encode("utf-8"),
            "space-crlf": (spaced.replace("\n", "\r\n") + "\r\n").encode("utf-8"),
            "compact-single-line": compact.encode("utf-8"),
            "no-trailing-newline": spaced.encode("utf-8"),
        }

    def _write_raw(self, payload: bytes) -> None:
        (self.project_root / "__record__.json").write_bytes(payload)

    def _read_raw(self) -> bytes:
        return (self.project_root / "__record__.json").read_bytes()

    @staticmethod
    def _common_prefix(before: bytes, after: bytes) -> int:
        limit = min(len(before), len(after))
        index = 0
        while index < limit and before[index] == after[index]:
            index += 1
        return index

    def test_write_mode_changes_only_value_token(self):
        record = self._record()
        self.assertEqual(record.get("blob_transport"), "local")
        pattern = re.compile(rb'("blob_transport"\s*:\s*)"local"')
        for name, payload in self._styles(record).items():
            with self.subTest(style=name):
                self._write_raw(payload)
                self.assertTrue(blob_transport.write_mode(self.project_root, "lfs-swap"))
                after = self._read_raw()
                matches = list(pattern.finditer(payload))
                self.assertEqual(len(matches), 1, name)
                match = matches[0]
                expected = (
                    payload[: match.start()]
                    + match.group(1)
                    + b'"lfs-swap"'
                    + payload[match.end() :]
                )
                self.assertEqual(after, expected, name)
                self.assertEqual(blob_transport.read_mode(self.project_root), "lfs-swap")
                # 同值再写：零改动
                self.assertFalse(blob_transport.write_mode(self.project_root, "lfs-swap"))
                self.assertEqual(self._read_raw(), after)

    def test_ensure_mode_field_inserts_only_new_key(self):
        record = self._record()
        record.pop("blob_transport")
        for name, payload in self._styles(record).items():
            with self.subTest(style=name):
                self._write_raw(payload)
                self.assertTrue(blob_transport.ensure_mode_field(self.project_root))
                after = self._read_raw()
                prefix = self._common_prefix(payload, after)
                # 纯插入：before 被完整保留为 after 的前缀 + 后缀，中间只多出新字段
                self.assertTrue(after.startswith(payload[:prefix]))
                self.assertTrue(after.endswith(payload[prefix:]))
                inserted = after[prefix : len(after) - len(payload[prefix:])]
                self.assertIn(b'"blob_transport"', inserted)
                self.assertIn(b'"local"', inserted)
                self.assertEqual(self._record().get("blob_transport"), "local")
                # 已有字段再 ensure（即使换 mode）：零改动
                stable = self._read_raw()
                self.assertFalse(
                    blob_transport.ensure_mode_field(self.project_root, mode="lfs-swap")
                )
                self.assertEqual(self._read_raw(), stable)

    # -- SF-12：根闭合扫描与紧凑单行补字段 --------------------------------

    def test_ensure_mode_field_keeps_compact_record_single_line(self):
        """SF-12：紧凑单行记录补字段后**仍是单行**，插入 `,"k":"v"`（冒号后无空格）。"""

        record = self._record()
        record.pop("blob_transport")
        compact = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertNotIn(b"\n", compact)
        self._write_raw(compact)

        self.assertTrue(blob_transport.ensure_mode_field(self.project_root))
        after = self._read_raw()
        self.assertNotIn(b"\n", after)
        self.assertNotIn(b"\r", after)
        # 除插入处逐字节不变：插在根闭合 `}` 之前
        self.assertEqual(after, compact[:-1] + b',"blob_transport":"local"}')
        self.assertEqual(self._record().get("blob_transport"), "local")

    def test_ensure_mode_field_keeps_compact_record_with_trailing_whitespace_single_line(self):
        """SF-12 / P2-1：「单行 + 尾随空白」仍是单行（判据看根闭合前的前缀，不看全份文本）。

        `{…}\\n` / `{…}  \\n` / `{…}\\r\\n` 是 `jq -c`、`print(json.dumps(...))` 的常见产物；
        尾随字节必须原样留在闭合 `}` 之后，插入点仍在闭合前。
        """

        record = self._record()
        record.pop("blob_transport")
        compact = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        for name, trailing in {
            "lf": b"\n",
            "spaces-lf": b"  \n",
            "crlf": b"\r\n",
            "crlf-spaces": b" \t\r\n",
        }.items():
            with self.subTest(trailing=name):
                payload = compact + trailing
                self._write_raw(payload)
                self.assertTrue(blob_transport.ensure_mode_field(self.project_root))
                after = self._read_raw()
                # 单行：正文里不得新增换行（尾随空白本身可能有，但只允许在闭合 `}` 之后）
                body = after[: after.rindex(b"}")]
                self.assertNotIn(b"\n", body)
                self.assertNotIn(b"\r", body)
                # 除插入处逐字节不变：`>` 之后原样 = 输入的尾随空白
                self.assertEqual(after, compact[:-1] + b',"blob_transport":"local"}' + trailing)
                self.assertEqual(json.loads(after)["blob_transport"], "local")
                self.assertEqual(
                    {key: value for key, value in json.loads(after).items() if key != "blob_transport"},
                    record,
                )

    def test_ensure_mode_field_not_fooled_by_braces_inside_strings(self):
        """SF-12：值里含 `}` / 嵌套对象时，插入点仍是根闭合（同源扫描，不用 rfind）。"""

        record = self._record()
        record.pop("blob_transport")
        record["note"] = "}"
        record["nested"] = {"inner": "}", "deep": {"x": "}{"}}
        for name, payload in {
            "compact": json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            "spaced": (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        }.items():
            with self.subTest(style=name):
                self._write_raw(payload)
                self.assertTrue(blob_transport.ensure_mode_field(self.project_root))
                after = self._read_raw()
                decoded = json.loads(after)
                self.assertEqual(decoded["note"], "}")
                self.assertEqual(decoded["nested"], {"inner": "}", "deep": {"x": "}{"}})
                self.assertEqual(decoded["blob_transport"], "local")
                self.assertEqual(decoded["project_id"], record["project_id"])
                # 新字段确实落在根闭合前（最后一个字节仍是 `}`/换行前的 `}`）
                self.assertTrue(after.rstrip().endswith(b"}"))

    def test_ensure_mode_field_top_level_multiline_record(self):
        """SF-12：顶格多行记录（键行无缩进）结果确定：新字段落 2 空格缩进行。

        语义：`}` 前的空白保持不动，新字段插在它之前——`}` 顶格时最后一级键行
        （嵌套对象闭合）直接补 `,` 再另起一行写新字段。
        """

        record = self._record()
        record.pop("blob_transport")
        payload = json.dumps(record, ensure_ascii=False, indent=0).encode("utf-8")
        self.assertIn(b'\n"', payload)  # 顶格：一级键行不带缩进
        self._write_raw(payload)

        self.assertTrue(blob_transport.ensure_mode_field(self.project_root))
        expected = payload[:-1].rstrip(b"\r\n") + b',\n  "blob_transport": "local"\n}'
        self.assertEqual(self._read_raw(), expected)
        self.assertEqual(self._record().get("blob_transport"), "local")

    # -- SF-16：BOM 记录 ---------------------------------------------------

    def test_bom_record_reads_and_ensure_drops_bom_only(self):
        """SF-16：带 BOM 的 `__record__.json` 可读；ensure 只去 BOM + 插字段，其它字节不动。"""

        record = self._record()
        record.pop("blob_transport")
        payload = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        self._write_raw(b"\xef\xbb\xbf" + payload)

        # 读链：refs._read_json / read_mode 都接受 BOM（字段缺失 → local）
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")

        self.assertTrue(blob_transport.ensure_mode_field(self.project_root))
        after = self._read_raw()
        self.assertFalse(after.startswith(b"\xef\xbb\xbf"), "写入侧永不写 BOM")
        prefix = self._common_prefix(payload, after)
        self.assertTrue(after.startswith(payload[:prefix]))
        self.assertTrue(after.endswith(payload[prefix:]))
        inserted = after[prefix : len(after) - len(payload[prefix:])]
        self.assertIn(b'"blob_transport"', inserted)
        self.assertIn(b'"local"', inserted)
        self.assertEqual(self._record().get("blob_transport"), "local")
        # 非版本值字节（含中文/转义）全在
        original_without_mode = {key: value for key, value in record.items()}
        self.assertEqual(
            {key: value for key, value in self._record().items() if key != "blob_transport"},
            original_without_mode,
        )

    def test_bom_record_blob_status_works(self):
        """SF-16：带 BOM 的记录在 `sa blob status` 全链路可用（不再 fail-closed）。"""

        raw = (self.project_root / "__record__.json").read_bytes()
        (self.project_root / "__record__.json").write_bytes(b"\xef\xbb\xbf" + raw)
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["blob", "status", str(self.project_root), "--json"])
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["mode"], "local")
        # 读命令不改写记录（BOM 原样留在盘上，只有写路径才去 BOM）
        self.assertTrue(
            (self.project_root / "__record__.json").read_bytes().startswith(b"\xef\xbb\xbf")
        )


class RootObjectCloseTests(unittest.TestCase):
    """SF-18：`_root_object_close` 严格闭合——根 `}` 之后只允许 JSON 空白。

    以前对「合法对象 + 尾部垃圾」直接返回首个 `}`（调用点都在 `json.loads` 之后，属隐性
    前提）。现在闭合后出现任何非空白即返回 `None`，文本级插入随之回退重序列化。
    """

    def test_trailing_garbage_returns_none(self):
        for text in (
            '{"a":1}x',
            '{"a":1} {"b":2}',
            '{"a":1} x ',
            '{"a":1},{"b":2}',
        ):
            with self.subTest(text=text):
                self.assertIsNone(blob_transport._root_object_close(text))

    def test_trailing_whitespace_is_accepted(self):
        # 闭合 `}` 的下标（0-based）；尾随空白/换行不影响定位
        self.assertEqual(blob_transport._root_object_close('{"a":1}  \n'), 6)
        self.assertEqual(blob_transport._root_object_close('{"a":1}\r\n'), 6)
        self.assertEqual(blob_transport._root_object_close('{"a": {"b": 2}}'), 14)
        # 字符串里的 `}` / 嵌套闭合不算根闭合
        self.assertEqual(blob_transport._root_object_close('{"note": "}", "b": 2}'), 20)

    def test_insert_field_returns_none_on_trailing_garbage(self):
        # 明确行为：不崩、返回 None（上层回退重序列化），绝不产出坏 JSON
        self.assertIsNone(blob_transport._insert_record_field('{"a":1}x', "f", "v"))
        # 合法 + 尾随空白：正常文本级插入，结果仍是合法 JSON
        inserted = blob_transport._insert_record_field('{"a":1}  \n', "f", "v")
        self.assertEqual(inserted, '{"a":1,"f":"v"}  \n')
        self.assertEqual(json.loads(inserted), {"a": 1, "f": "v"})
