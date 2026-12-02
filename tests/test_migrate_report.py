"""P4.2 迁移报告 schema（``sa.migration-report/1``）结构护栏。"""

from __future__ import annotations

import copy
import unittest

from study_arca.migrate.report import (
    PROJECT_FIELDS,
    RECONCILIATION_FIELDS,
    REPORT_SCHEMA,
    validate_report,
)


def _minimal() -> dict:
    return {
        "schema": REPORT_SCHEMA,
        "generated_at": "2026-12-03T00:00:00+00:00",
        "plan": {"schema": "sa.migration-plan/1"},
        "source": {"snapshot_schema": "sa.v0-snapshot/1"},
        "target": {"space_id": "sp_x"},
        "projects": [
            {
                "v0_project_id": "p-20261201-demo",
                "project_id": "p-20261201-demo",
                "project_ref": "x",
                "project_created": True,
                "entities": [],
                "appends": [],
                "materials": [],
                "preserved": [],
                "aliases": {"count": 0, "by_domain": {}, "entries": []},
                "degradations": [],
                "low_confidence": [],
                "reconciliation": {
                    key: ([] if key == "unmapped" else 0)
                    for key in RECONCILIATION_FIELDS
                },
            }
        ],
        "totals": {},
        "degradations": [],
        "low_confidence": [],
    }


class MigrationReportSchemaTests(unittest.TestCase):
    def test_minimal_report_is_valid(self):
        self.assertEqual(validate_report(_minimal()), [])

    def test_schema_is_checked(self):
        data = _minimal()
        data["schema"] = "wrong"
        self.assertTrue(any("schema" in error for error in validate_report(data)))

    def test_project_fields_required(self):
        data = _minimal()
        for field in PROJECT_FIELDS:
            broken = copy.deepcopy(data)
            broken["projects"][0].pop(field)
            errors = validate_report(broken)
            self.assertTrue(any(field in error for error in errors), field)

    def test_reconciliation_fields_required(self):
        data = _minimal()
        for field in RECONCILIATION_FIELDS:
            broken = copy.deepcopy(data)
            broken["projects"][0]["reconciliation"].pop(field)
            errors = validate_report(broken)
            self.assertTrue(any(field in error for error in errors), field)

    def test_reconciliation_incomplete_fails(self):
        data = _minimal()
        data["projects"][0]["reconciliation"]["records_total"] = 3
        data["projects"][0]["reconciliation"]["records_accounted"] = 2
        self.assertTrue(any("对账不完整" in error for error in validate_report(data)))

    def test_alias_block_required(self):
        data = _minimal()
        data["projects"][0]["aliases"].pop("by_domain")
        self.assertTrue(any("by_domain" in error for error in validate_report(data)))

    def test_projects_must_be_list(self):
        data = _minimal()
        data["projects"] = {}
        self.assertTrue(validate_report(data))
