"""A2a 验收：`__src__/app.json`（`sa.app/1`）契约校验 + check 挂钩。"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.app import contract as contract_mod
from study_arca.entity import check as check_mod

FIXED_SESSION_ID = "app-20261208-demo"
BUILTIN_DIR = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "study_arca"
    / "resources"
    / "templates"
    / "builtin"
)


def builtin_payload(template_id: str) -> dict:
    return json.loads((BUILTIN_DIR / f"{template_id}.1.json").read_text(encoding="utf-8"))


def valid_contract(session_id: str = FIXED_SESSION_ID) -> dict:
    return {
        "schema": "sa.app/1",
        "app_id": session_id,
        "capabilities": ["build", "publish"],
        "entry": {"kind": "python", "command": ["python", "main.py"], "cwd": "."},
        "build": {"command": ["python", "build.py"]},
        "artifacts": [
            {
                "path": "dist/app.svg",
                "publish": True,
                "media_type": "image/svg+xml",
                "publish_as": "app.svg",
            },
            {"path": "dist/notes.txt", "publish": False},
        ],
        "write_scope": "cache-only",
        "notes": "演示应用",
    }


class ContractFixture:
    def __init__(self, session_id: str = FIXED_SESSION_ID):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / session_id
        (self.root / "__files__").mkdir(parents=True)
        (self.root / "__files__" / "session.json").write_text(
            json.dumps(
                {
                    "schema": "arca.session/1",
                    "session_id": session_id,
                    "session_kind": "app",
                }
            ),
            encoding="utf-8",
        )
        (self.root / "__src__").mkdir()

    @property
    def contract_path(self) -> Path:
        return self.root / "__src__" / "app.json"

    def write(self, data) -> None:
        if isinstance(data, str):
            self.contract_path.write_text(data, encoding="utf-8")
        else:
            self.contract_path.write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8"
            )

    def cleanup(self) -> None:
        self._tmp.cleanup()


class AppContractValidTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = ContractFixture()
        self.addCleanup(self.fx.cleanup)

    def test_valid_contract_round_trip(self):
        self.fx.write(valid_contract())
        contract = contract_mod.load_contract(self.fx.root)
        self.assertEqual(contract.app_id, FIXED_SESSION_ID)
        self.assertEqual(contract.capabilities, ("build", "publish"))
        self.assertTrue(contract.has_build)
        self.assertTrue(contract.has_publish)
        self.assertEqual(contract.entry.command, ("python", "main.py"))
        self.assertEqual(contract.entry.cwd, ".")
        self.assertIsNotNone(contract.build)
        self.assertEqual(contract.build.command, ("python", "build.py"))
        self.assertEqual(len(contract.artifacts), 2)
        self.assertTrue(contract.artifacts[0].publish)
        self.assertEqual(contract.artifacts[0].publish_as, "app.svg")
        self.assertFalse(contract.artifacts[1].publish)
        self.assertEqual(contract.write_scope, "cache-only")

    def test_entry_only_contract_is_valid(self):
        data = {
            "schema": "sa.app/1",
            "app_id": FIXED_SESSION_ID,
            "entry": {"command": ["python", "main.py"]},
            "write_scope": "cache-only",
        }
        self.fx.write(data)
        contract = contract_mod.load_contract(self.fx.root)
        self.assertEqual(contract.capabilities, ())
        self.assertIsNone(contract.build)
        self.assertEqual(contract.entry.cwd, ".")

    def test_session_id_from_card_not_dirname(self):
        # 目录名故意与卡里的 session_id 不同：契约必须对齐**卡**里的宿主 id。
        root = self.fx.root
        card_session = "app-20260101-card-id"
        (root / "__files__" / "session.json").write_text(
            json.dumps({"schema": "arca.session/1", "session_id": card_session}),
            encoding="utf-8",
        )
        self.fx.write(valid_contract(card_session))
        contract = contract_mod.load_contract(root)
        self.assertEqual(contract.app_id, card_session)

    def test_card_absent_falls_back_to_dirname(self):
        (self.fx.root / "__files__" / "session.json").unlink()
        self.fx.write(valid_contract(FIXED_SESSION_ID))
        contract = contract_mod.load_contract(self.fx.root)
        self.assertEqual(contract.app_id, FIXED_SESSION_ID)

    def test_unreadable_card_rejects_even_if_app_id_matches_dirname(self):
        (self.fx.root / "__files__" / "session.json").write_text("{bad json", encoding="utf-8")
        self.fx.write(valid_contract(FIXED_SESSION_ID))
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertIn("宿主 session 卡不可读", str(ctx.exception))

    def test_card_without_session_id_rejects(self):
        (self.fx.root / "__files__" / "session.json").write_text(
            json.dumps({"schema": "arca.session/1"}), encoding="utf-8"
        )
        self.fx.write(valid_contract(FIXED_SESSION_ID))
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertIn("缺有效 session_id", str(ctx.exception))


class AppContractInvalidTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = ContractFixture()
        self.addCleanup(self.fx.cleanup)

    def _assert_error(self, data, expected: str):
        self.fx.write(data)
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertIn(expected, str(ctx.exception))
        self.assertTrue(ctx.exception.errors)

    def test_unknown_top_level_key(self):
        data = valid_contract()
        data["extra"] = 1
        self._assert_error(data, "未知顶层键")

    def test_unknown_entry_key(self):
        data = valid_contract()
        data["entry"]["env"] = {}
        self._assert_error(data, "entry 含未知键")

    def test_unknown_build_key(self):
        data = valid_contract()
        data["build"]["env"] = {}
        self._assert_error(data, "build 含未知键")

    def test_unknown_artifact_key(self):
        data = valid_contract()
        data["artifacts"][0]["mode"] = "copy"
        self._assert_error(data, "含未知键")

    def test_schema_exact(self):
        data = valid_contract()
        data["schema"] = "sa.app/2"
        self._assert_error(data, "schema 必须是 sa.app/1")

    def test_app_id_must_match_session(self):
        data = valid_contract()
        data["app_id"] = "app-20261208-other"
        self._assert_error(data, "不一致")

    def test_app_id_shape(self):
        data = valid_contract()
        data["app_id"] = "app-2026-demo"
        self._assert_error(data, "形态非法")

    def test_capabilities_subset(self):
        data = valid_contract()
        data["capabilities"] = ["build", "ci"]
        self._assert_error(data, "非法项")

    def test_entry_required(self):
        data = valid_contract()
        del data["entry"]
        self._assert_error(data, "缺少 entry")

    def test_entry_command_non_empty_argv(self):
        data = valid_contract()
        data["entry"]["command"] = []
        self._assert_error(data, "command 必须是非空 argv")

    def test_entry_command_args_are_strings(self):
        data = valid_contract()
        data["entry"]["command"] = ["python", 3]
        self._assert_error(data, "command[1] 必须是字符串")

    def test_entry_cwd_no_escape(self):
        data = valid_contract()
        data["entry"]["cwd"] = "../outside"
        self._assert_error(data, "不得含 '..'")

    def test_entry_cwd_absolute(self):
        data = valid_contract()
        data["entry"]["cwd"] = "/etc"
        self._assert_error(data, "必须是相对路径")

    def test_build_gated_by_capability(self):
        data = valid_contract()
        data["capabilities"] = ["publish"]
        self._assert_error(data, "未声明 build")

    def test_build_capability_requires_build(self):
        data = valid_contract()
        del data["build"]
        self._assert_error(data, "缺少 build 段")

    def test_publish_requires_published_artifact(self):
        data = valid_contract()
        for artifact in data["artifacts"]:
            artifact["publish"] = False
            artifact.pop("publish_as", None)
        data["artifacts"][1]["publish_as"] = "notes.txt"
        self._assert_error(data, "没有任何 artifacts[].publish=true")

    def test_published_artifact_requires_publish_as(self):
        data = valid_contract()
        data["artifacts"][0].pop("publish_as")
        self._assert_error(data, "缺少合法 publish_as")

    def test_artifact_path_no_escape(self):
        data = valid_contract()
        data["artifacts"][0]["path"] = "../evil.svg"
        self._assert_error(data, "不得含 '..'")

    def test_publish_as_reserved_name(self):
        data = valid_contract()
        data["artifacts"][0]["publish_as"] = "manifest.json"
        self._assert_error(data, "保留名")

    def test_publish_as_casefold_duplicate(self):
        data = valid_contract()
        data["artifacts"][1]["publish"] = True
        data["artifacts"][1]["publish_as"] = "APP.SVG"
        self._assert_error(data, "重名")

    def test_publish_as_not_flat(self):
        data = valid_contract()
        data["artifacts"][0]["publish_as"] = "sub/app.svg"
        self._assert_error(data, "扁平")

    def test_write_scope_cache_only(self):
        data = valid_contract()
        data["write_scope"] = "anywhere"
        self._assert_error(data, "write_scope 必须是")

    def test_errors_are_aggregated(self):
        data = valid_contract()
        data["schema"] = "bad"
        data["write_scope"] = "bad"
        data["app_id"] = "bad-id"
        self.fx.write(data)
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertGreaterEqual(len(ctx.exception.errors), 3)

    def test_missing_contract_file(self):
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertIn("缺少", str(ctx.exception))

    def test_unreadable_json(self):
        self.fx.write("{not json")
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertIn("无法读取", str(ctx.exception))

    def test_not_object(self):
        self.fx.write("[]")
        with self.assertRaises(contract_mod.AppContractError) as ctx:
            contract_mod.load_contract(self.fx.root)
        self.assertIn("必须是 JSON 对象", str(ctx.exception))


class AppContractCheckHookTests(NarrativeWorkspaceTest):
    """check 挂钩：app session 的 app.json 无 / 坏 → app_contract warn；好 → ok。"""

    def setUp(self) -> None:
        super().setUp()
        for template_id in ("ftl-app", "stp-app"):
            self.register(builtin_payload(template_id), level="arca")
        self.app = self.instantiate(template_id="stp-app", title="演示应用", slug="demo-app")
        self.app_ref = refs.SessionRef(
            self.app["session_id"], self.project, Path(self.app["entity_ref"])
        )
        self.contract_path = Path(self.app["entity_ref"]) / "__src__" / "app.json"

    def _app_item(self) -> dict:
        report = check_mod.check_entity(self.app_ref)
        return next(
            item for item in report["checks"] if item["name"] == "app_contract"
        )

    def test_missing_contract_warns(self):
        self.assertFalse(self.contract_path.exists())
        item = self._app_item()
        self.assertEqual(item["status"], "warn")
        self.assertIn("缺少", item["detail"])
        self.assertIn("app.json", item["detail"])

    def test_valid_contract_is_ok(self):
        data = valid_contract(self.app["session_id"])
        self.contract_path.parent.mkdir(parents=True, exist_ok=True)
        self.contract_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        item = self._app_item()
        self.assertEqual(item["status"], "ok", item)
        report = check_mod.check_entity(self.app_ref)
        self.assertEqual(report["status"], "ok", check_mod.report_lines(report))

    def test_broken_contract_warns_with_errors(self):
        data = valid_contract(self.app["session_id"])
        data["schema"] = "sa.app/2"
        self.contract_path.parent.mkdir(parents=True, exist_ok=True)
        self.contract_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        item = self._app_item()
        self.assertEqual(item["status"], "warn")
        self.assertIn("schema", item["detail"])
        self.assertTrue(item.get("errors"))


if __name__ == "__main__":
    unittest.main()
