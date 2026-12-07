"""1.0.6 · stale-alias 修复：二次 apply 后 preserved alias 悬空按 domain → 树对齐。

场景（经理 p104 实测画像）：同一 Space 二次 apply + include 维度变更 → preserve_tree
重 mint 新 zip file_id；alias 表追加式不覆盖，老 preserved 条目仍指向已失效的旧
file_id（无 folded/sha 元数据，1.0.5 的 sha 对齐通道无输入）。修复对齐依据：
``alias.domain`` → ``v0-<domain>`` 树的当前 zip file_id。
"""

from __future__ import annotations

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from session_support import SessionWorkspaceTest

from study_arca import refs
from study_arca.cli import main
from study_arca.entity import _substrate
from study_arca.migrate.alias import AliasTable, register_alias, resolve_entry
from study_arca.migrate.fold import fold_preserved, load_fold_ledger
from study_arca.migrate.preserve import preserve_tree
from study_arca.migrate.repair import RepairError, repair_aliases


class RepairAliasesTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.fixtures = self.root / "fixtures"
        self.fixture_project = self.fixtures / self.project.project_id
        for name in ("outputs", "dialect", "custom"):
            source = self.fixture_project / name
            source.mkdir(parents=True)
            (source / "data.json").write_text('{"x": 1}', encoding="utf-8")
        self.outputs = preserve_tree(
            self.project,
            "outputs",
            label="v0-outputs-legacy",
            source_root=self.fixture_project,
        )
        self.dialect = preserve_tree(
            self.project,
            "dialect",
            label="v0-dialect",
            source_root=self.fixture_project,
        )
        self.root_page = self.read_json(self.project_root / "__record__.json")["root_page_id"]

    # -- 工具 ---------------------------------------------------------------

    def alias_file_record(self):
        return _substrate.page_file_record(
            self.project.space_ref,
            page_id=self.root_page,
            filename="legacy-aliases.json",
        )

    def alias_payload(self) -> dict:
        return json.loads(
            (self.project_root / "__files__" / "legacy-aliases.json").read_text(
                encoding="utf-8"
            )
        )

    def dangling_count(self) -> int:
        page_rel = self.project_root
        manifest = json.loads((page_rel / "__files__" / "manifest.json").read_text(encoding="utf-8"))
        file_ids = {row["file_id"] for row in manifest["files"]}
        return sum(
            1
            for entry in self.alias_payload()["aliases"]
            if entry.get("kind") == "preserved" and entry.get("new_ref") not in file_ids
        )

    def _register_dangling(self) -> None:
        register_alias(
            self.project, "outputs-legacy", "o-1", "file_GONE_OUTPUTS", kind="preserved"
        )
        register_alias(
            self.project, "outputs-legacy", "o-2", "file_GONE_OUTPUTS", kind="preserved"
        )
        register_alias(
            self.project, "dialect", "p-dialect", "file_GONE_DIALECT", kind="preserved"
        )

    # -- 用例 ---------------------------------------------------------------

    def test_repairs_dangling_preserved_aliases_by_domain_tree(self):
        self._register_dangling()
        self.assertEqual(self.dangling_count(), 3)
        record_before = self.alias_file_record()
        assert record_before is not None
        before = self.alias_payload()["updated_at"]

        with patch(
            "study_arca.migrate.repair._now",
            return_value="2099-01-01T00:00:00+00:00",
        ):
            result = repair_aliases(self.project.space_ref)

        self.assertEqual(result["status"], "repaired")
        self.assertEqual(result["totals"]["dangling"], 3)
        self.assertEqual(result["totals"]["repaired"], 3)
        self.assertFalse(result["dry_run"])
        self.assertTrue(result["changed"])

        outputs = resolve_entry(self.project, "outputs-legacy", "o-1", kind="preserved")
        dialect = resolve_entry(self.project, "dialect", "p-dialect", kind="preserved")
        assert outputs is not None and dialect is not None
        self.assertEqual(outputs["new_ref"], self.outputs["file_id"])
        self.assertEqual(dialect["new_ref"], self.dialect["file_id"])

        # 二跑 0 悬空 0 动作（幂等）
        again = repair_aliases(self.project.space_ref)
        self.assertEqual(again["status"], "noop")
        self.assertEqual(again["totals"]["repaired"], 0)
        self.assertFalse(again["changed"])
        # updated_at 已在首跑刷新（写回同一 FileId，字节确已变）
        record_after = self.alias_file_record()
        assert record_after is not None
        self.assertNotEqual(record_after.sha256, record_before.sha256)
        self.assertNotEqual(self.alias_payload()["updated_at"], before)
        self.assertEqual(
            self.alias_payload()["updated_at"], "2099-01-01T00:00:00+00:00"
        )

    def test_dry_run_lists_without_writing(self):
        self._register_dangling()
        record_before = self.alias_file_record()
        assert record_before is not None

        result = repair_aliases(self.project.space_ref, dry_run=True)

        self.assertEqual(result["status"], "dry-run")
        self.assertEqual(result["totals"]["repaired"], 3)
        self.assertFalse(result["changed"])
        record_after = self.alias_file_record()
        assert record_after is not None
        self.assertEqual(record_after.sha256, record_before.sha256)
        self.assertEqual(self.dangling_count(), 3)
        # 回执列出 would-repair 明细
        repairs = result["projects"][0]["repairs"]
        self.assertEqual({row["domain"] for row in repairs}, {"outputs-legacy", "dialect"})

    def test_missing_tree_keeps_dangling_and_reports(self):
        register_alias(
            self.project, "ledger", "r-0001", "file_GONE_LEDGER", kind="preserved"
        )

        result = repair_aliases(self.project.space_ref)

        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["totals"]["repaired"], 0)
        self.assertEqual(result["totals"]["skipped"], 1)
        entry = resolve_entry(self.project, "ledger", "r-0001", kind="preserved")
        assert entry is not None
        self.assertEqual(entry["new_ref"], "file_GONE_LEDGER")
        reason = result["projects"][0]["unrepaired"][0]["reason"]
        self.assertTrue(reason.startswith("no-tree:"), reason)
        self.assertIn("v0-ledger", reason)

    def test_unverified_tree_is_not_used(self):
        # manifest 声明的 zip sha 与 File 记录不一致 → 保留悬空（不瞎指）。
        self._register_dangling()
        page_rel = self.project_root
        manifest_path = page_rel / "__files__" / "preserved-v0-dialect.manifest.json"
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
        document["sha256"] = "0" * 64
        _substrate.put_file(
            self.project.space_ref,
            page_id=self.root_page,
            filename="preserved-v0-dialect.manifest.json",
            payload=json.dumps(document, ensure_ascii=False).encode("utf-8"),
            media_type="application/json",
        )

        result = repair_aliases(self.project.space_ref)

        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["totals"]["repaired"], 2)
        self.assertEqual(result["totals"]["skipped"], 1)
        entry = resolve_entry(self.project, "dialect", "p-dialect", kind="preserved")
        assert entry is not None
        self.assertEqual(entry["new_ref"], "file_GONE_DIALECT")
        reason = result["projects"][0]["unrepaired"][0]["reason"]
        self.assertIn("tree-unverified", reason)

    def test_folded_aliases_use_their_own_channel(self):
        # fold 后 alias 指向折叠登记的 file_id（不在 manifest）→ 修复不得按 domain 猜。
        register_alias(
            self.project,
            "outputs-legacy",
            "o-fold",
            self.outputs["file_id"],
            kind="preserved",
        )
        folded = fold_preserved(self.project.space_ref)
        self.assertEqual(folded["status"], "folded")
        ledger = load_fold_ledger(self.project_root)
        assert ledger is not None

        result = repair_aliases(self.project.space_ref)

        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["totals"]["repaired"], 0)
        self.assertEqual(result["totals"]["skipped"], 1)
        entry = resolve_entry(self.project, "outputs-legacy", "o-fold", kind="preserved")
        assert entry is not None
        folded_entry = next(
            row for row in ledger["entries"] if row["label"] == "v0-outputs-legacy"
        )
        self.assertEqual(entry["new_ref"], folded_entry["file_id"])
        self.assertTrue(entry.get("folded"))
        self.assertEqual(
            result["projects"][0]["unrepaired"][0]["reason"], "folded-channel"
        )

    def test_non_preserved_aliases_are_untouched(self):
        register_alias(
            self.project, "cycle", "q-missing", "ses-20261130-missing", kind="session"
        )
        result = repair_aliases(self.project.space_ref)

        self.assertEqual(result["status"], "noop")
        self.assertEqual(result["totals"]["dangling"], 0)
        entry = resolve_entry(self.project, "cycle", "q-missing", kind="session")
        assert entry is not None
        self.assertEqual(entry["new_ref"], "ses-20261130-missing")

    def test_label_fallback_v0_domain(self):
        preserve_tree(
            self.project,
            "custom",
            label="v0-custom",
            source_root=self.fixture_project,
        )
        register_alias(
            self.project, "custom", "c-1", "file_GONE_CUSTOM", kind="preserved"
        )

        result = repair_aliases(self.project.space_ref)

        self.assertEqual(result["status"], "repaired")
        entry = resolve_entry(self.project, "custom", "c-1", kind="preserved")
        assert entry is not None
        page_files = json.loads(
            (self.project_root / "__files__" / "manifest.json").read_text(encoding="utf-8")
        )
        current = next(
            row
            for row in page_files["files"]
            if row["path"] == "preserved-v0-custom.zip"
        )
        self.assertEqual(entry["new_ref"], current["file_id"])

    def test_project_target_and_cli_json(self):
        self._register_dangling()

        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(
                ["migrate", "repair-aliases", str(self.project.space_ref.root), "--json"]
            )
        self.assertEqual(code, 0, err.getvalue())
        line = out.getvalue().strip()
        self.assertEqual(line.count("\n"), 0, "migrate repair-aliases --json 必须是单行 JSON")
        result = json.loads(line)
        self.assertEqual(result["command"], "migrate repair-aliases")
        self.assertEqual(result["totals"]["repaired"], 3)

    def test_project_directory_target(self):
        self._register_dangling()
        result = repair_aliases(self.project_root)
        self.assertEqual(result["totals"]["projects"], 1)
        self.assertEqual(result["totals"]["repaired"], 3)
        self.assertEqual(result["status"], "repaired")

    def test_bad_target_raises(self):
        with self.assertRaises(RepairError):
            repair_aliases(self.root / "not-a-space")
