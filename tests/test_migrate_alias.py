"""P4.2 M2：legacy alias 注册表（追加式、域+id 二元组、解析只走新 ID）。"""

from __future__ import annotations

import json

from session_support import SessionWorkspaceTest

from study_arca.migrate.alias import (
    AliasConflict,
    AliasError,
    AliasTable,
    register_alias,
    resolve_entry,
    resolve_legacy,
)


class AliasRegistryTests(SessionWorkspaceTest):
    def test_register_then_resolve(self):
        register_alias(self.project, "cycle", "q-001", "ses-20261203-q-001", kind="session")
        self.assertEqual(resolve_legacy(self.project, "cycle", "q-001"), "ses-20261203-q-001")

    def test_resolve_missing_returns_none(self):
        self.assertIsNone(resolve_legacy(self.project, "cycle", "q-missing"))
        self.assertIsNone(resolve_entry(self.project, "cycle", "q-missing"))

    def test_same_mapping_is_idempotent(self):
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        table = AliasTable.load(self.project)
        self.assertEqual(len(table), 1)

    def test_conflicting_mapping_is_rejected(self):
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        with self.assertRaises(AliasConflict):
            register_alias(self.project, "cycle", "q-001", "ses-b", kind="session")

    def test_same_id_different_domain_does_not_conflict(self):
        # v0-inventory §2.3 实锤：s-0001 同时是来源与 synthesis review
        register_alias(self.project, "sources", "s-0001", "file_a", kind="file")
        register_alias(self.project, "ledger", "s-0001", "ses-review", kind="session")
        self.assertEqual(resolve_legacy(self.project, "sources", "s-0001"), "file_a")
        self.assertEqual(resolve_legacy(self.project, "ledger", "s-0001"), "ses-review")

    def test_entries_are_append_only(self):
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        table = AliasTable.load(self.project)
        self.assertFalse(hasattr(table, "remove"))
        self.assertFalse(hasattr(table, "update"))
        table.add("cycle", "q-002", "ses-b", kind="session")
        table.save()
        self.assertEqual(len(AliasTable.load(self.project)), 2)

    def test_table_persists_to_project_files(self):
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        path = self.project_root / "__files__" / "legacy-aliases.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "sa.legacy-alias/1")
        self.assertEqual(data["project_id"], self.project.project_id)
        self.assertEqual(data["aliases"][0]["domain"], "cycle")

    def test_entry_carries_kind_and_timestamp(self):
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        entry = resolve_entry(self.project, "cycle", "q-001")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["kind"], "session")
        self.assertTrue(entry["registered_at"])

    def test_invalid_fields_rejected(self):
        with self.assertRaises(AliasError):
            register_alias(self.project, "", "q-001", "ses-a", kind="session")
        with self.assertRaises(AliasError):
            register_alias(self.project, "cycle", "", "ses-a", kind="session")
        with self.assertRaises(AliasError):
            register_alias(self.project, "cycle", "q-001", "", kind="session")
        with self.assertRaises(AliasError):
            register_alias(self.project, "cycle", "q-001", "ses-a", kind="")

    def test_corrupt_table_is_not_treated_as_empty(self):
        path = self.project_root / "__files__" / "legacy-aliases.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(AliasError):
            AliasTable.load(self.project)

    def test_same_id_same_domain_different_kind_does_not_conflict(self):
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        register_alias(self.project, "cycle", "q-001", "file_b", kind="file")
        self.assertEqual(
            resolve_legacy(self.project, "cycle", "q-001", kind="session"), "ses-a"
        )
        self.assertEqual(
            resolve_legacy(self.project, "cycle", "q-001", kind="file"), "file_b"
        )

    def test_by_domain_counts(self):
        register_alias(self.project, "sources", "s-0001", "file_a", kind="file")
        register_alias(self.project, "cycle", "q-001", "ses-a", kind="session")
        register_alias(self.project, "cycle", "q-002", "ses-b", kind="session")
        table = AliasTable.load(self.project)
        counts = {}
        for entry in table.entries:
            counts[entry["domain"]] = counts.get(entry["domain"], 0) + 1
        self.assertEqual(counts, {"sources": 1, "cycle": 2})
