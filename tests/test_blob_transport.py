"""blob-transport B2：`blob_transport` 开关 + `local ⇄ lfs-swap` 迁移 + hook 放行指针。"""

from __future__ import annotations

import json
import shutil
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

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

    def _status(self, root: Path, *extra: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["blob", "status", str(root), *extra])
        return code, out.getvalue(), err.getvalue()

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

    def test_switch_rejects_unknown_and_dedup(self):
        code, _, err = self._switch("bogus")
        self.assertEqual(code, 2)
        self.assertIn("未知 blob_transport 模式", err)
        code, _, err = self._switch("lfs-dedup")
        self.assertEqual(code, 2)
        self.assertIn("B3", err)
        self.assertEqual(blob_transport.read_mode(self.project_root), "local")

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
