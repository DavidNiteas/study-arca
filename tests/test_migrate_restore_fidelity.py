"""1.0.4 · include 子集树的 fold→restore 字节保真。

1.0.3 发现的登记缺口：折叠登记只记 ``source_dir``，丢了 ``include`` 维度；
``--restore`` 按 source_dir 全树重建，cycle-records / findings-records 等子集树
重建字节 ≠ 迁移时原字节（报告 sha=子集 zip，登记 sha=全树 zip）。

修复口径：

- ``preserve_tree`` 把 ``include`` 写进 manifest（``sa.preserved-tree/1`` 可选字段）；
- ``fold_preserved`` 读 manifest 的 include 并把 include 写进折叠登记条目；
- ``restore_preserved`` 按登记条目里的 include 过滤重建——子集树恢复后 zip sha
  必须等于迁移时原 sha；
- 老登记（无 ``include`` 字段 / 值为 null）= 全树语义，restore 维持全树重建，
  不静默改口径。
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca.entity import _substrate
from arca_wiki.adapters.filesystem import objects as wiki_objects
from study_arca.migrate.alias import register_alias
from study_arca.migrate.fold import (
    FOLD_FILENAME,
    fold_preserved,
    load_fold_ledger,
    restore_preserved,
)
from study_arca.migrate.preserve import preserve_tree


def _record_bytes(space_ref, filename: str) -> bytes:
    """按文件名取受管 File 的权威字节（objects → 对象区；text → 物化视图）。"""

    model, page_paths = _substrate.load_model(space_ref)
    record = next((item for item in model.files.values() if item.filename == filename), None)
    if record is None:
        raise AssertionError(f"模型里没有文件：{filename}")
    page_rel = page_paths[record.owner_page_id]
    if record.storage == "objects":
        return wiki_objects.get(str(space_ref.root), page_rel, record.sha256)
    return (space_ref.root / page_rel / "__files__" / record.path).read_bytes()


def _archive_sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class IncludeRestoreFidelityTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.fixtures = self.root / "fixtures"
        self.fixture_project = self.fixtures / self.project.project_id
        source = self.fixture_project / "research"
        (source / "artifacts").mkdir(parents=True)
        (source / "cycle.json").write_text(
            '{"questions": [{"id": "q-1"}]}', encoding="utf-8"
        )
        (source / "artifacts" / "raw.bin").write_bytes(b"\x00\x01\x02\xff" * 8)
        (source / "artifacts" / "notes.md").write_text("过程件\n", encoding="utf-8")

        # 迁移时：v0-cycle-records 只收 research/cycle.json（子集树）
        self.preserved = preserve_tree(
            self.project,
            "research",
            label="v0-cycle-records",
            include=["cycle.json"],
            source_root=self.fixture_project,
        )
        register_alias(
            self.project,
            "cycle-records",
            "c-1",
            self.preserved["file_id"],
            kind="preserved",
        )
        self.archive = Path(self.preserved["archive_path"])
        self.manifest = self.project_root / "__files__" / self.preserved["manifest"]

    def _ledger_entry(self) -> dict:
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None
        entries = [item for item in ledger["entries"] if item["label"] == "v0-cycle-records"]
        assert len(entries) == 1
        return entries[0]

    def test_manifest_records_include_filter(self):
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        assert manifest["include"] == ["cycle.json"]
        assert [entry["path"] for entry in manifest["entries"]] == ["cycle.json"]

    def test_fold_registers_include_dimension(self):
        fold_preserved(self.project.space_ref)

        entry = self._ledger_entry()
        assert entry["source_dir"] == "research"
        assert entry["include"] == ["cycle.json"]
        # 登记 sha 就是迁移时子集 zip 的 sha
        assert entry["sha256"] == self.preserved["sha256"]

    def test_restore_rebuilds_subset_tree_byte_faithful(self):
        original = _record_bytes(self.project.space_ref, self.preserved["archive"])
        original_sha = hashlib.sha256(original).hexdigest()
        fold_preserved(self.project.space_ref)
        assert not self.archive.exists()

        restored = restore_preserved(
            self.project.space_ref, fixture_root=self.fixtures
        )
        assert restored["status"] == "restored", restored
        # 验收：恢复后的 zip sha 必须等于迁移时原 sha
        restored_bytes = _record_bytes(self.project.space_ref, self.preserved["archive"])
        assert hashlib.sha256(restored_bytes).hexdigest() == original_sha
        with zipfile.ZipFile(io.BytesIO(restored_bytes)) as archive:
            assert archive.namelist() == ["cycle.json"]


class LegacyLedgerCompatTests(SessionWorkspaceTest):
    """老登记（无 include 字段）保持 1.0.3 的全树语义，不误伤、不静默改口径。"""

    def setUp(self) -> None:
        super().setUp()
        self.fixtures = self.root / "fixtures"
        self.fixture_project = self.fixtures / self.project.project_id
        source = self.fixture_project / "research"
        (source / "artifacts").mkdir(parents=True)
        (source / "cycle.json").write_text('{"ok": true}', encoding="utf-8")
        (source / "artifacts" / "raw.bin").write_bytes(b"\x10\x20\x30" * 4)

        self.subset = preserve_tree(
            self.project,
            "research",
            label="v0-cycle-records",
            include=["cycle.json"],
            source_root=self.fixture_project,
        )
        self.full = preserve_tree(
            self.project,
            "research",
            label="v0-full-reference",
            source_root=self.fixture_project,
        )
        self.subset_archive = self.project_root / "__files__" / self.subset["archive"]

    def _rewrite_ledger(self, ledger: dict) -> None:
        root_page = json.loads(
            (self.project_root / "__record__.json").read_text(encoding="utf-8")
        )["root_page_id"]
        payload = json.dumps(ledger, ensure_ascii=False, indent=2).encode("utf-8")
        _substrate.put_file(
            self.project.space_ref,
            page_id=root_page,
            filename=FOLD_FILENAME,
            payload=payload,
            media_type="application/json",
        )

    def test_legacy_ledger_restores_full_tree_and_reports_sha_mismatch(self):
        fold_preserved(self.project.space_ref)
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None
        for entry in ledger["entries"]:
            # 1.0.3 登记格式：没有 include 字段
            entry.pop("include", None)
        self._rewrite_ledger(ledger)

        restored = restore_preserved(
            self.project.space_ref, fixture_root=self.fixtures
        )
        actions = {item["label"]: item for item in restored["actions"]}
        # 无 include = 全树语义：子集树被全树重建，如实报 sha 不符
        assert actions["v0-cycle-records"]["status"] == "sha-mismatch"
        assert actions["v0-full-reference"]["status"] == "restored"
        # 允许重建字节存在，但 sha 不是迁移时子集 sha（不静默接受）
        rebuilt = _record_bytes(self.project.space_ref, self.subset["archive"])
        assert hashlib.sha256(rebuilt).hexdigest() == self.full["sha256"]
        assert hashlib.sha256(rebuilt).hexdigest() != self.subset["sha256"]
        # 有任一棵不符 → 保留折叠登记，便于人工处置
        assert load_fold_ledger(self.project_root) is not None
