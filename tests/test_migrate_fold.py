"""1.0.2 · preserved 产物折叠：删字节+登记、verify 改验锚点、幂等、可逆。

用户裁定（2026-12-04）：preserved zip 的历史使命已被原生 session 归档替代——
下线 zip 字节与 manifest，只保留 release 版本；Space 内保留 preserved 实体、alias 与
迁移报告登记（标注 folded/archived-external）。fixtures 原件不动，可按装配脚本重建。
"""

from __future__ import annotations

import json
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca.entity import check as check_mod
from study_arca.entity import _substrate
from study_arca.migrate.alias import AliasTable, register_alias, resolve_entry
from study_arca.migrate.fold import (
    FOLD_FILENAME,
    FOLD_SCHEMA,
    _alias_payload_without_fold,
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
        self.archive = Path(self.preserved["archive_path"])
        self.manifest = self.project_root / "__files__" / self.preserved["manifest"]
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
        root_page = self.read_json(self.project_root / "__record__.json")["root_page_id"]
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
        ledger_path = self.project_root / "__files__" / FOLD_FILENAME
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

    def _write_ledger(self, ledger: dict) -> None:
        path = self.project_root / "__files__" / FOLD_FILENAME
        path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_verify_ok_on_folded_space_with_unannotated_old_report(self):
        # 场景 A：fold 后直接用旧报告（未标注 folded）verify → 折叠登记存在即走登记校验。
        fold_preserved(self.project.space_ref)
        assert load_fold_ledger(self.project_root) is not None

        verified = verify_report(self._report(), fixture_root=self.fixtures)
        assert verified["status"] == "ok", json.dumps(verified["layers"], ensure_ascii=False)
        l3 = next(layer for layer in verified["layers"] if layer["id"] == "L3")
        preserved_item = next(
            item for item in l3["checks"] if item["name"].startswith("preserved_bytes:")
        )
        assert preserved_item["folded"] == 1

    def test_verify_ok_after_restore_with_stale_folded_report(self):
        # 场景 B：fold → restore → 旧报告（仍标注 folded、file_id 是 fold 前）verify → ok。
        report_path = self.root / "migration-report.json"
        report_path.write_text(
            json.dumps(self._report(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        fold_preserved(self.project.space_ref, report=report_path)
        annotated = json.loads(report_path.read_text(encoding="utf-8"))
        assert annotated["projects"][0]["preserved"][0]["folded"] is True
        stale_file_id = annotated["projects"][0]["preserved"][0]["file_id"]

        restored = restore_preserved(self.project.space_ref, fixture_root=self.fixtures)
        assert restored["status"] == "restored", restored
        assert load_fold_ledger(self.project_root) is None
        # restore 重新 mint file_id：回填之后 file_id 与报告里的旧 id 不同
        from study_arca.migrate.alias import AliasTable

        current = AliasTable.load(self.project).get(
            "outputs-legacy", "o-x", kind="preserved"
        )
        assert current is not None

        verified = verify_report(annotated, fixture_root=self.fixtures)
        assert verified["status"] == "ok", json.dumps(verified["layers"], ensure_ascii=False)
        # 旧 file_id 已不在物理树，但同 zip/sha 的字节已回填 → 仍判 ok（时点错位不误伤）
        assert stale_file_id == self.preserved["file_id"]

    def test_verify_rejects_dropped_ledger_tree(self):
        # 场景 D：折叠登记被删掉一棵树 → verify 必须 fail（防折叠吞树护栏）。
        fold_preserved(self.project.space_ref)
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None and len(ledger["entries"]) == 1
        ledger["entries"] = []
        self._write_ledger(ledger)

        missing = verify_report(self._report(), fixture_root=self.fixtures)
        assert missing["status"] == "fail"
        bad = [
            entry
            for layer in missing["layers"]
            for item in layer["checks"]
            for entry in (item.get("bad") or [])
        ]
        assert any("fold-tree-missing" in entry for entry in bad)

    def test_folded_alias_resolves_via_archive_after_refile(self):
        # 场景 ①：restore 重新 mint 后别名 new_ref 与登记 file_id 不同，但 archive 一致 → 可解析。
        fold_preserved(self.project.space_ref)
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None
        entry = ledger["entries"][0]
        entry["file_id"] = "file_00000000000000000000000000"
        entry["sha256"] = "0" * 64
        self._write_ledger(ledger)

        verified = verify_report(self._report(), fixture_root=self.fixtures)
        assert verified["status"] == "ok", json.dumps(verified["layers"], ensure_ascii=False)
        l1 = next(layer for layer in verified["layers"] if layer["id"] == "L1")
        alias_item = next(
            item for item in l1["checks"] if item["name"].startswith("alias_resolve:")
        )
        assert alias_item["status"] == "ok"
        assert "folded 走登记" in alias_item["detail"]

    def test_fold_registers_real_fixtures_dir_name_and_verify_resolves(self):
        # 场景 ③：fixture 项目目录名 = 报告 v0_project_id（≠ Space project_id）时登记须写真实目录名。
        fixtures = self.root / "fixtures-v0"
        fixture_project = fixtures / "v0-custom-name"
        source = fixture_project / "src"
        (source / "sub").mkdir(parents=True)
        (source / "top.md").write_text("custom\n", encoding="utf-8")
        (source / "sub" / "data.json").write_text('{"b": 2}', encoding="utf-8")
        preserve_tree(
            self.project, "src", label="v0-report", source_root=fixture_project
        )

        report = self._report()
        report["projects"][0]["v0_project_id"] = "v0-custom-name"
        report_path = self.root / "migration-report.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        fold_preserved(
            self.project.space_ref, report=report_path, fixture_root=fixtures
        )
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None
        assert ledger["entries"][0]["fixture_project"] == "v0-custom-name"

        # 即便登记写成 Space project_id 的旧口径，verify 也能按 v0 目录名解析到真实锚点。
        ledger["entries"][0]["fixture_project"] = self.project.project_id
        self._write_ledger(ledger)
        verified = verify_report(report, fixture_root=fixtures)
        assert verified["status"] == "ok", json.dumps(verified["layers"], ensure_ascii=False)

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
        # 1.0.5：alias new_ref 更新为回填后重 mint 的新 file_id（alias=指向当前字节）
        root_page = self.read_json(self.project_root / "__record__.json")["root_page_id"]
        rebuilt = _substrate.page_file_record(
            self.project.space_ref, page_id=root_page, filename=self.preserved["archive"]
        )
        assert rebuilt is not None
        assert rebuilt.sha256 == self.preserved["sha256"]
        assert entry["new_ref"] == rebuilt.file_id
        assert entry["new_ref"] != self.preserved["file_id"]

        # 回填后 check 回到 ok（不再有 folded skipped 项）
        report = check_mod.check_project(self.project)
        assert report["status"] == "ok", check_mod.report_lines(report)
        names = {item["name"] for item in report["space_checks"]}
        assert "preserved_fold" not in names

    def test_restore_alias_resolves_without_report_fallback(self):
        # 1.0.5：回填后 alias new_ref 指向新 file_id，故 alias_resolve 不再依赖
        # 报告的「旧 file_id→归档名」兜底。把报告 preserved file_id 改成兜底对不上
        # 的陈旧值：修复后仍 ok（靠 file_index 自证），修复前该条 fail。
        fold_preserved(self.project.space_ref)
        restored = restore_preserved(self.project.space_ref, fixture_root=self.fixtures)
        assert restored["status"] == "restored", restored

        report = self._report()
        report["projects"][0]["preserved"][0]["file_id"] = "file_STALE0000000000000000000"
        verified = verify_report(report, fixture_root=self.fixtures)
        l1 = next(layer for layer in verified["layers"] if layer["id"] == "L1")
        alias_item = next(
            item for item in l1["checks"] if item["name"].startswith("alias_resolve:")
        )
        assert alias_item["status"] == "ok", alias_item["detail"]

    def test_alias_payload_without_fold_updates_new_ref_and_guards(self):
        # 1.0.5：映射到的 folded alias → new_ref 改到新 id 且清 folded；
        # 映射不到的（无确定新落点）→ 保旧 new_ref 且 folded 不清（不静默指错）。
        payload = json.dumps(
            {
                "schema": "sa.legacy-alias/1",
                "project_id": self.project.project_id,
                "updated_at": "2026-12-05T00:00:00+00:00",
                "aliases": [
                    {
                        "domain": "outputs-legacy",
                        "legacy_id": "mapped",
                        "new_ref": "file_OLD",
                        "kind": "preserved",
                        "folded": True,
                        "archive": "a.zip",
                        "sha256": "0" * 64,
                    },
                    {
                        "domain": "outputs-legacy",
                        "legacy_id": "unmapped",
                        "new_ref": "file_GONE",
                        "kind": "preserved",
                        "folded": True,
                        "archive": "b.zip",
                        "sha256": "1" * 64,
                    },
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")

        cleaned, count = _alias_payload_without_fold(payload, {"file_OLD": "file_NEW"})
        assert count == 1
        document = json.loads(cleaned.decode("utf-8"))
        mapped = next(e for e in document["aliases"] if e["legacy_id"] == "mapped")
        unmapped = next(e for e in document["aliases"] if e["legacy_id"] == "unmapped")
        assert mapped["new_ref"] == "file_NEW"
        assert not mapped.get("folded")
        assert "archive" not in mapped and "sha256" not in mapped
        # 保守：无映射 → 原样保留（旧 new_ref + folded 标注都在）
        assert unmapped["new_ref"] == "file_GONE"
        assert unmapped["folded"] is True
        assert unmapped["archive"] == "b.zip"
