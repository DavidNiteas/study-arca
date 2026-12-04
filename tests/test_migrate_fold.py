"""1.0.2 · preserved 产物折叠：删字节+登记、verify 改验锚点、幂等、可逆。

用户裁定（2026-12-04）：preserved zip 的历史使命已被原生 session 归档替代——
下线 zip 字节与 manifest，只保留 release 版本；Space 内保留 preserved 实体、alias 与
迁移报告登记（标注 folded/archived-external）。fixtures 原件不动，可按装配脚本重建。
"""

from __future__ import annotations

import json

from session_support import SessionWorkspaceTest

from study_arca.entity import check as check_mod
from study_arca.entity import _substrate
from study_arca.migrate.alias import AliasTable, register_alias, resolve_entry
from study_arca.migrate.fold import (
    FOLD_FILENAME,
    FOLD_SCHEMA,
    fold_preserved,
    load_fold_ledger,
    restore_preserved,
)
from study_arca.migrate.preserve import preserve_tree
from study_arca.migrate.verify import verify_report


class PreservedFoldTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.fixtures = self.root / "fixtures"
        self.fixture_project = self.fixtures / self.project.project_id
        source = self.fixture_project / "src"
        (source / "sub").mkdir(parents=True)
        (source / "top.md").write_text("hello 折叠\n", encoding="utf-8")
        (source / "sub" / "data.json").write_text('{"a": 1}', encoding="utf-8")
        (source / "sub" / "blob.bin").write_bytes(b"\x00\x01\x02\xff")

        self.preserved = preserve_tree(
            self.project, "src", label="v0-report", source_root=self.fixture_project
        )
        register_alias(
            self.project,
            "outputs-legacy",
            "o-x",
            self.preserved["file_id"],
            kind="preserved",
        )
        self.archive = self.project_root / "files" / self.preserved["archive"]
        self.manifest = self.project_root / "files" / self.preserved["manifest"]
        assert self.archive.is_file() and self.manifest.is_file()

    def _ledger(self) -> dict:
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None
        return ledger

    def _report(self) -> dict:
        aliases = AliasTable.load(self.project)
        preserved_row = {
            "group_id": "preserved-v0-report",
            "label": "v0-report",
            "source_dir": "src",
            "file_id": self.preserved["file_id"],
            "sha256": self.preserved["sha256"],
            "file_count": self.preserved["file_count"],
            "total_bytes": self.preserved["total_bytes"],
            "archive": self.preserved["archive"],
            "manifest_file_id": self.preserved["manifest_file_id"],
            "updated": False,
        }
        zeros = {
            "records_total": 0,
            "records_accounted": 0,
            "records_excluded_preserved": 0,
            "records_complete": True,
            "records_low_confidence": 0,
            "entities_created": 0,
            "entities_reused": 0,
            "appends": 0,
            "materials": 0,
            "preserved_trees": 1,
            "aliases": len(aliases),
            "unmapped": 0,
        }
        return {
            "schema": "sa.migration-report/1",
            "generated_at": "2026-12-05T00:00:00+00:00",
            "plan": {"coverage": {"complete": True}},
            "source": {},
            "target": {"space_ref": str(self.project.space_ref.root)},
            "projects": [
                {
                    "v0_project_id": self.project.project_id,
                    "project_id": self.project.project_id,
                    "project_ref": str(self.project_root),
                    "project_created": True,
                    "groups": [],
                    "entities": [],
                    "appends": [],
                    "materials": [],
                    "preserved": [preserved_row],
                    "aliases": {
                        "count": len(aliases),
                        "by_domain": {},
                        "entries": aliases.entries,
                    },
                    "degradations": [],
                    "low_confidence": [],
                    "reconciliation": zeros,
                }
            ],
            "totals": {"records_total": 0, "records_complete": True},
            "degradations": [],
            "low_confidence": [],
        }

    def test_fold_removes_bytes_and_records_keeps_registration(self):
        result = fold_preserved(self.project.space_ref)

        assert result["status"] == "folded"
        assert result["folded"] == 1
        assert not self.archive.exists()
        assert not self.manifest.exists()
        root_page = self.read_json(self.project_root / "record.json")["root_page_id"]
        assert (
            _substrate.page_file_record(
                self.project.space_ref, page_id=root_page, filename=self.preserved["archive"]
            )
            is None
        )
        ledger = self._ledger()
        assert ledger["schema"] == FOLD_SCHEMA
        assert ledger["entries"][0]["file_id"] == self.preserved["file_id"]
        assert ledger["entries"][0]["sha256"] == self.preserved["sha256"]
        assert ledger["entries"][0]["storage"] == "external-fixtures"
        # 登记指向已删字节，但原 sha/源目录/重建路径都在
        assert ledger["entries"][0]["source_dir"] == "src"
        assert "restore" in ledger["entries"][0]["reconstruct"]

        # alias 映射不变，只加 folded 标注
        entry = resolve_entry(
            self.project, "outputs-legacy", "o-x", kind="preserved"
        )
        assert entry is not None
        assert entry["new_ref"] == self.preserved["file_id"]
        assert entry["folded"] is True
        assert entry["storage"] == "external-fixtures"

    def test_fold_is_idempotent_and_check_marks_skipped(self):
        fold_preserved(self.project.space_ref)
        again = fold_preserved(self.project.space_ref)

        assert again["status"] == "noop"
        assert again["folded"] == 0
        assert any(action["status"] == "already-folded" for action in again["actions"])

        report = check_mod.check_project(self.project)
        items = {item["name"]: item for item in report["space_checks"]}
        fold_item = items["preserved_fold"]
        assert fold_item["status"] == "skipped"
        assert "已折叠至外部 fixtures" in fold_item["detail"]

    def test_verify_accepts_folded_registration_and_fixture_anchor(self):
        report = self._report()
        report_path = self.root / "migration-report.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        fold = fold_preserved(self.project.space_ref, report=report_path)
        assert fold["report_annotated"] is True
        annotated = json.loads(report_path.read_text(encoding="utf-8"))
        assert annotated["projects"][0]["preserved"][0]["folded"] is True

        verified = verify_report(annotated, fixture_root=self.fixtures)
        assert verified["status"] == "ok", json.dumps(verified["layers"], ensure_ascii=False)
        l3 = next(layer for layer in verified["layers"] if layer["id"] == "L3")
        preserved_item = next(
            item for item in l3["checks"] if item["name"].startswith("preserved_bytes:")
        )
        assert preserved_item["status"] == "ok"
        assert preserved_item["folded"] == 1
        assert "已折叠" in preserved_item["detail"]

        # 折叠后 verify 不再要求 zip 字节；但折叠登记缺失要 fail（验登记存在性）
        ledger_path = self.project_root / "files" / FOLD_FILENAME
        ledger_path.unlink()
        missing = verify_report(annotated, fixture_root=self.fixtures)
        assert missing["status"] == "fail"
        bad = [
            entry
            for layer in missing["layers"]
            for item in layer["checks"]
            for entry in (item.get("bad") or [])
        ]
        assert any("fold-registration-missing" in entry for entry in bad)

    def test_restore_rebuilds_from_fixtures_and_clears_registration(self):
        fold_preserved(self.project.space_ref)
        assert not self.archive.exists()

        restored = restore_preserved(
            self.project.space_ref, fixture_root=self.fixtures
        )

        assert restored["status"] == "restored", restored
        assert restored["restored"] == 1
        assert self.archive.is_file()
        assert self.manifest.is_file()
        # 确定性 zip：sha256 与折叠登记一致
        import hashlib

        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        assert digest == self.preserved["sha256"]
        assert load_fold_ledger(self.project_root) is None
        entry = resolve_entry(self.project, "outputs-legacy", "o-x", kind="preserved")
        assert entry is not None and not entry.get("folded")

        # 回填后 check 回到 ok（不再有 folded skipped 项）
        report = check_mod.check_project(self.project)
        assert report["status"] == "ok", check_mod.report_lines(report)
        names = {item["name"] for item in report["space_checks"]}
        assert "preserved_fold" not in names
