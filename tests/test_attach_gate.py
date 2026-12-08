"""附件保存闸门（version-chain M2-A）：blob→objects、large_text 未注册拒绝。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from session_support import FIXED_DATE, SessionWorkspaceTest, template_data
from study_arca import large_text as LT
from study_arca.entity import _substrate as entity_substrate
from study_arca.entity.errors import SessionError
from study_arca.entity.page import attach_file


class AttachGateTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.register(template_data())
        payload = self.instantiate(template_id="stl-demo", title="闸门", slug="gate")
        self.session = self.session_ref(payload)

    def _source(self, name: str, data: bytes):
        path = self.root / "sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _record(self):
        model, _ = entity_substrate.load_model(self.session.project_ref.space_ref)
        return next(
            item for item in model.files.values() if item.filename == self._last_name
        )

    def test_small_text_stays_text(self):
        self._last_name = "note.txt"
        receipt = attach_file(self.session, self._source("note.txt", b"hello\n"))

        assert receipt["classification"]["kind"] == "text"
        assert receipt["storage"] == "text"
        record = self._record()
        assert record.storage == "text"
        assert (self.session.root / "__files__" / "note.txt").is_file()

    def test_pdf_goes_to_objects(self):
        self._last_name = "evidence.pdf"
        receipt = attach_file(self.session, self._source("evidence.pdf", b"%PDF-1.7 binary-ish"))

        assert receipt["classification"]["kind"] == "blob"
        assert receipt["storage"] == "objects"
        record = self._record()
        assert record.storage == "objects"
        # 对象区里确有这份字节
        object_path = (
            self.session.root
            / "__files__"
            / "objects"
            / record.sha256[:2]
            / record.sha256[2:4]
            / record.sha256
        )
        assert object_path.is_file()
        assert object_path.read_bytes() == b"%PDF-1.7 binary-ish"
        # M2：不再有物化副本
        assert not (self.session.root / "__files__" / "evidence.pdf").exists()
        manifest = json.loads(
            (self.session.root / "__files__" / "manifest.json").read_text(encoding="utf-8")
        )
        entry = next(item for item in manifest["files"] if item["file_id"] == record.file_id)
        assert entry["storage"] == "objects"

    def test_unregistered_large_text_rejected_before_write(self):
        big = b"x" * (1 << 20) + b"y" * 64  # 超过默认 1 MiB 的纯文本
        self._last_name = "big.md"
        source = self._source("big.md", big)

        with pytest.raises(SessionError) as excinfo:
            attach_file(self.session, source)

        message = str(excinfo.value)
        assert "large-text" in message
        assert "blob" in message
        assert "sa project large-text" in message
        # 写入前拒绝：物化视图与对象区都不得出现
        assert not (self.session.root / "__files__" / "big.md").exists()
        objects = self.session.root / "__files__" / "objects"
        assert not objects.exists() or not any(objects.rglob("*"))
        # 注册表未被创建
        assert not (self.project_root / ".arca" / "large-text.json").exists()
        # manifest 未登记该文件
        manifest = json.loads(
            (self.session.root / "__files__" / "manifest.json").read_text(encoding="utf-8")
        )
        assert all(item["path"] != "big.md" for item in manifest["files"])

    def test_registered_large_text_is_allowed(self):
        big = b"x" * (1 << 20) + b"y" * 64
        source = self._source("big.md", big)
        session_rel = self.session.root.relative_to(self.project_root)
        relative = (session_rel / "__files__" / "big.md").as_posix()
        LT.register(
            relative,
            reason="确实需要进 git 的大段摘录",
            project=self.project_root,
            sha256=hashlib.sha256(big).hexdigest(),
            size=len(big),
        )

        self._last_name = "big.md"
        receipt = attach_file(self.session, source)

        assert receipt["classification"]["kind"] == "large_text"
        assert receipt["storage"] == "text"
        assert (self.session.root / "__files__" / "big.md").read_bytes() == big

    def test_registered_sha_change_is_rejected_again(self):
        big = b"x" * (1 << 20) + b"y" * 64
        source = self._source("big.md", big)
        session_rel = self.session.root.relative_to(self.project_root)
        relative = (session_rel / "__files__" / "big.md").as_posix()
        # 注册旧 sha
        LT.register(
            relative,
            reason="旧版本",
            project=self.project_root,
            sha256=hashlib.sha256(big).hexdigest(),
            size=len(big),
        )
        changed = big + b"changed"
        source.write_bytes(changed)

        with pytest.raises(SessionError):
            attach_file(self.session, source)

    def test_blob_object_is_gitignored_and_has_no_git_visible_copy(self):
        import subprocess

        self._last_name = "evidence.pdf"
        receipt = attach_file(
            self.session, self._source("evidence.pdf", b"%PDF-1.7 binary-ish")
        )
        assert receipt["storage"] == "objects"

        materialised = self.session.root / "__files__" / "evidence.pdf"
        assert not materialised.exists(), "blob 不得落物化副本"
        object_relative = Path(receipt["path"]).relative_to(self.project_root).as_posix()

        def git(*args: str):
            return subprocess.run(
                ["git", "-C", str(self.project_root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

        assert git("check-ignore", "-q", object_relative).returncode == 0, object_relative
        assert git("check-ignore", "-q", "__record__.json").returncode == 1
        status = git("status", "--porcelain", "--untracked-files=all").stdout
        assert "evidence.pdf" not in status, "不得有 git 可见的 blob 副本"
        assert "__files__/objects" not in status

    # -- P1-1：绕过路径（PutFile 直连 / network / card）也强制分类 -------------

    def _git(self, *args: str):
        import subprocess

        return subprocess.run(
            ["git", "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def _assert_object_ignored_no_visible_copy(self, record, filename: str) -> None:
        object_path = (
            self.session.root
            / "__files__"
            / "objects"
            / record.sha256[:2]
            / record.sha256[2:4]
            / record.sha256
        )
        assert object_path.is_file()
        assert not (self.session.root / "__files__" / filename).exists(), "不得有物化副本"
        relative = object_path.relative_to(self.project_root).as_posix()
        assert self._git("check-ignore", "-q", relative).returncode == 0, relative
        status = self._git("status", "--porcelain", "--untracked-files=all").stdout
        assert filename not in status, status
        assert "__files__/objects" not in status, status

    def test_substrate_put_file_overrides_caller_storage_for_blob(self):
        # 调用方显式要求 storage="text"，二进制仍必须被强制进对象区
        space = self.session.project_ref.space_ref
        _model, page_paths = entity_substrate.load_model(space)
        rel = self.session.root.relative_to(space.root).as_posix()
        page_id = next(pid for pid, path in page_paths.items() if path == rel)
        result = entity_substrate.put_file(
            space,
            page_id=page_id,
            filename="forged.pdf",
            payload=b"%PDF-1.7 forced",
            media_type="application/pdf",
            storage="text",
        )
        assert result["storage"] == "objects"
        assert result["classification"]["kind"] == "blob"
        model, _ = entity_substrate.load_model(space)
        record = model.files[result["file_id"]]
        self._assert_object_ignored_no_visible_copy(record, "forged.pdf")

    def test_network_write_binary_goes_to_objects(self):
        from study_arca.network import _substrate as network_substrate

        result = network_substrate.write_file(
            self.session.project_ref.space_ref,
            self.session.root,
            "graph.pdf",
            b"%PDF-1.7 network",
        )
        # 返回的是逻辑路径，物理上不应存在物化副本
        assert not Path(result).exists()
        model, _ = entity_substrate.load_model(self.session.project_ref.space_ref)
        record = next(
            item for item in model.files.values() if item.filename == "graph.pdf"
        )
        assert record.storage == "objects"
        self._assert_object_ignored_no_visible_copy(record, "graph.pdf")

    def test_card_large_json_hits_large_text_gate(self):
        from study_arca.entity import card as card_mod

        original = card_mod.load_card(self.session)
        huge = dict(original)
        huge["title"] = "x" * ((1 << 20) + 64)  # 超默认 1 MiB 的卡 JSON
        card_sha = self.session.card_path.read_bytes()
        with pytest.raises(card_mod.CardError) as excinfo:
            card_mod.write_card(self.session, huge)
        assert "large-text" in str(excinfo.value)
        # 拒绝发生在写入前：卡字节未变
        assert self.session.card_path.read_bytes() == card_sha

    def test_restore_object_accepts_declared_bytes_and_rejects_others(self):
        payload = b"%PDF-1.7 restore-me"
        self._last_name = "evidence.pdf"
        receipt = attach_file(self.session, self._source("evidence.pdf", payload))
        space = self.session.project_ref.space_ref
        model, _ = entity_substrate.load_model(space)
        record = model.files[receipt["file_id"]]
        object_path = (
            self.session.root
            / "__files__"
            / "objects"
            / record.sha256[:2]
            / record.sha256[2:4]
            / record.sha256
        )
        assert object_path.is_file()

        # 模拟对象损坏（在位但字节不符）
        object_path.write_bytes(b"corrupted")

        # 错误字节：拒绝且不动对象
        with pytest.raises(SessionError) as excinfo:
            entity_substrate.restore_object(
                space,
                page_id=record.owner_page_id,
                file_id=record.file_id,
                payload=b"definitely-wrong",
            )
        assert "manifest 声明不符" in str(excinfo.value)
        assert object_path.read_bytes() == b"corrupted"

        # 正确字节：按声明 sha 写回（覆写自愈）
        result = entity_substrate.restore_object(
            space,
            page_id=record.owner_page_id,
            file_id=record.file_id,
            payload=payload,
        )
        assert result["sha256"] == record.sha256
        assert object_path.read_bytes() == payload
        # 恢复后再 load 无 hash mismatch
        reloaded, _ = entity_substrate.load_model(space)
        assert reloaded.files[record.file_id].sha256 == record.sha256

    def test_restore_object_heals_lfs_pointer(self):
        """对象是未拉取的 LFS 指针 → `file restore` 用声明字节写回（自愈）。"""

        payload = b"%PDF-1.7 restore-pointer"
        receipt = attach_file(self.session, self._source("pointer.pdf", payload))
        space = self.session.project_ref.space_ref
        model, _ = entity_substrate.load_model(space)
        record = model.files[receipt["file_id"]]
        object_path = (
            self.session.root
            / "__files__"
            / "objects"
            / record.sha256[:2]
            / record.sha256[2:4]
            / record.sha256
        )
        pointer = (
            b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:" + record.sha256.encode("ascii") + b"\n"
            b"size " + str(record.size).encode("ascii") + b"\n"
        )
        object_path.write_bytes(pointer)

        result = entity_substrate.restore_object(
            space,
            page_id=record.owner_page_id,
            file_id=record.file_id,
            payload=payload,
        )

        assert result["sha256"] == record.sha256
        assert object_path.read_bytes() == payload
        reloaded, _ = entity_substrate.load_model(space)
        assert reloaded.files[record.file_id].sha256 == record.sha256

    def test_cli_file_restore_uses_manifest_declaration(self):
        from study_arca.cli import main

        payload = b"%PDF-1.7 cli-restore"
        receipt = attach_file(self.session, self._source("cli.pdf", payload))
        space = self.session.project_ref.space_ref
        model, _ = entity_substrate.load_model(space)
        record = model.files[receipt["file_id"]]
        object_path = (
            self.session.root
            / "__files__"
            / "objects"
            / record.sha256[:2]
            / record.sha256[2:4]
            / record.sha256
        )
        object_path.write_bytes(b"broken")
        source = self._source("restore-input.pdf", payload)
        rc = main(
            [
                "file",
                "restore",
                str(self.project_root),
                "--page",
                record.owner_page_id,
                "--file",
                record.file_id,
                "--input",
                str(source),
            ]
        )
        assert rc == 0
        assert object_path.read_bytes() == payload

    def test_preview_gate_rejects_binary_in_git_project(self):
        from study_arca import managed_write

        target = self.project_root / "report" / "rpt-x" / "previews" / "shot.png"
        relative = target.relative_to(self.project_root).as_posix()
        with pytest.raises(managed_write.ManagedWriteError) as excinfo:
            managed_write.guard_plain_write(
                self.project_root, relative, target.name, b"\x89PNG\r\n\x1a\n..."
            )
        assert "二进制" in str(excinfo.value)
        assert not target.exists()

    def test_report_artifact_plain_write_rejects_binary_in_git_project(self):
        from study_arca import managed_write
        from study_arca.project import new_project

        proj = new_project(
            "archive-gate",
            "归档闸门",
            root=self.root / "separate",
            git=True,
            workflow="cycle",
            workspace_type="synthesis",
        )
        relative = "report/rpt-0001/artifacts/rpt-0001-technical-v0.1.pptx"
        with pytest.raises(managed_write.ManagedWriteError) as excinfo:
            managed_write.guard_plain_write(
                proj, relative, "rpt-0001-technical-v0.1.pptx", b"old-v01"
            )
        assert "二进制" in str(excinfo.value)
        assert not (
            proj / "report" / "rpt-0001" / "artifacts" / "rpt-0001-technical-v0.1.pptx"
        ).exists()

    def test_reporting_material_source_reads_blob_object(self):
        from study_arca import reporting

        payload = b"%PDF-1.7 binary-ish"
        self._last_name = "evidence.pdf"
        attach_file(self.session, self._source("evidence.pdf", payload))

        result, errors = reporting._resolve_v1_material(
            self.project_root,
            "s-0001",
            f"{self.session.root.name}#evidence.pdf",
        )

        assert errors == []
        assert result["sha256"] == hashlib.sha256(payload).hexdigest()
