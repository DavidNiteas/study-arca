"""A3 验收：`sa app publish`（分类落盘、dry-run、部分失败、重复发布、能力/信任门）。

R2 裁定：二进制 → 对象区（字节不进 git）；文本 → `__files__/`（**待提交变更，正常**）。
`sa` 不自动 commit：发布前后 `HEAD` 不变。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from narrative_support import NarrativeWorkspaceTest

from study_arca import refs
from study_arca.app import publish as publish_mod
from study_arca.app import trust as trust_mod
from study_arca.app.contract import AppContract, ArtifactSpec, EntrySpec
from study_arca.cli import main

FIXED_SESSION_SLUG = "demo-app"
BUILTIN_DIR = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "study_arca"
    / "resources"
    / "templates"
    / "builtin"
)

BUILD_SCRIPT = """\
import os
from pathlib import Path

cache = Path(os.environ["SA_APP_CACHE"])
dist = cache / "dist"
dist.mkdir(parents=True, exist_ok=True)
(dist / "app.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg"><text>demo</text></svg>\\n',
    encoding="utf-8",
)
(dist / "report.md").write_text("# 构建报告\\n\\n- ok\\n", encoding="utf-8")
"""

DEFAULT_ARTIFACTS = [
    {
        "path": "dist/app.svg",
        "publish": True,
        "media_type": "image/svg+xml",
        "publish_as": "app.svg",
    },
    {
        "path": "dist/report.md",
        "publish": True,
        "media_type": "text/markdown",
        "publish_as": "report.md",
    },
]


def builtin_payload(template_id: str) -> dict:
    return json.loads((BUILTIN_DIR / f"{template_id}.1.json").read_text(encoding="utf-8"))


class PublishWorkspace(NarrativeWorkspaceTest):
    """真实 Space / 项目 / app session（stp-app 实例化）+ 构建脚本。"""

    def setUp(self):
        super().setUp()
        for template_id in ("ftl-app", "stp-app"):
            self.register(builtin_payload(template_id), level="arca")
        self.app = self.instantiate(
            template_id="stp-app", title="演示应用", slug=FIXED_SESSION_SLUG
        )
        self.root = Path(self.app["entity_ref"])
        self.session_id = self.app["session_id"]
        self.cache = self.root / "__cache__" / self.session_id
        self.write_src("build.py", BUILD_SCRIPT)
        self.write_contract()

    # -- 布置 ---------------------------------------------------------------

    def write_src(self, relative: str, text: str) -> Path:
        target = self.root / "__src__" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        return target

    def write_contract(self, artifacts=None) -> Path:
        data = {
            "schema": "sa.app/1",
            "app_id": self.session_id,
            "capabilities": ["build", "publish"],
            "entry": {"kind": "python", "command": [sys.executable, "build.py"], "cwd": "."},
            "build": {"command": [sys.executable, "build.py"]},
            "artifacts": artifacts if artifacts is not None else DEFAULT_ARTIFACTS,
            "write_scope": "cache-only",
        }
        target = self.root / "__src__" / "app.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    # -- CLI ----------------------------------------------------------------

    def run_cli(self, argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def single_json(self, text: str) -> dict:
        line = text.strip()
        self.assertEqual(line.count("\n"), 0, f"回执必须是单行 JSON：{line!r}")
        return json.loads(line)

    def app_argv(self, action: str, *extra: str) -> list[str]:
        return ["app", action, str(self.root), *extra]

    def build(self):
        code, out, err = self.run_cli(self.app_argv("build", "--allow-exec", "--json"))
        self.assertEqual(code, 0, err)
        return self.single_json(out)

    def publish(self, *extra: str):
        return self.run_cli(self.app_argv("publish", *extra))

    def manifest(self) -> dict:
        path = self.root / "__files__" / "manifest.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def git(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(self.project_root), *argv],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )

    def snapshot(self) -> dict:
        entries = {}
        for path in sorted(self.root.rglob("*")):
            if path.is_file():
                entries[path.relative_to(self.root).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
        return entries


class PublishObjectAndTextTests(PublishWorkspace):
    def test_binary_artifact_goes_to_objects(self):
        head_before = self.git("rev-parse", "HEAD").stdout.strip()
        self.build()
        code, out, err = self.publish("--json")
        self.assertEqual(code, 0, err)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "ok")
        self.assertEqual(receipt["app_id"], self.session_id)
        self.assertEqual(
            Path(receipt["manifest_path"]),
            self.root / "__files__" / "manifest.json",
        )

        entries = {item["publish_as"]: item for item in receipt["published"]}
        self.assertEqual(set(entries), {"app.svg", "report.md"})
        svg = entries["app.svg"]
        self.assertEqual(svg["storage"], "objects")
        digest = svg["sha256"]
        self.assertEqual(
            digest, hashlib.sha256((self.cache / "dist" / "app.svg").read_bytes()).hexdigest()
        )
        object_path = (
            self.root / "__files__" / "objects" / digest[:2] / digest[2:4] / digest
        )
        self.assertTrue(object_path.is_file(), "对象区应有二进制字节")
        self.assertEqual(
            object_path.read_bytes(),
            (self.cache / "dist" / "app.svg").read_bytes(),
        )

        manifest = self.manifest()
        self.assertEqual(
            [item for item in manifest["files"] if item["path"] == "app.svg"].__len__(), 1
        )
        # 发布不自动 commit
        self.assertEqual(self.git("rev-parse", "HEAD").stdout.strip(), head_before)
        # 对象区不进 git（gitignored）
        status = self.git("status", "--porcelain", "-uall").stdout
        self.assertNotIn("objects", status)

    def test_text_artifact_lands_in_files_as_pending_change(self):
        self.build()
        code, out, err = self.publish("--json")
        self.assertEqual(code, 0, err)
        receipt = self.single_json(out)
        report = {item["publish_as"]: item for item in receipt["published"]}["report.md"]
        self.assertEqual(report["storage"], "text")
        text_path = self.root / "__files__" / "report.md"
        self.assertTrue(text_path.is_file())
        self.assertEqual(
            text_path.read_bytes(),
            (self.cache / "dist" / "report.md").read_bytes(),
        )

        status = self.git("status", "--porcelain", "-uall").stdout
        self.assertIn("__files__/report.md", status.replace("\\", "/"))
        self.assertNotIn("objects", status)

    def test_skipped_contains_publish_false_artifacts(self):
        self.build()
        (self.cache / "dist" / "notes.txt").write_text("keep in cache\n", encoding="utf-8")
        artifacts = list(DEFAULT_ARTIFACTS) + [
            {"path": "dist/notes.txt", "publish": False}
        ]
        self.write_contract(artifacts=artifacts)
        code, out, _err = self.publish("--allow-exec", "--json")
        self.assertEqual(code, 0)
        receipt = self.single_json(out)
        self.assertEqual(
            [item["artifact"] for item in receipt["skipped"]], ["dist/notes.txt"]
        )
        self.assertFalse((self.root / "__files__" / "notes.txt").exists())


class PublishDryRunTests(PublishWorkspace):
    def test_dry_run_writes_nothing(self):
        self.build()
        before = self.snapshot()
        code, out, err = self.publish("--dry-run", "--json")
        self.assertEqual(code, 0, err)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "dry_run")
        self.assertTrue(receipt["dry_run"])
        entries = {item["publish_as"]: item for item in receipt["published"]}
        self.assertEqual(set(entries), {"app.svg", "report.md"})
        self.assertEqual(entries["app.svg"]["storage"], "objects")
        self.assertEqual(entries["report.md"]["storage"], "text")
        self.assertIsNone(entries["app.svg"]["file_id"])
        self.assertEqual(self.snapshot(), before, "dry-run 不得写盘")


class PublishPartialTests(PublishWorkspace):
    def test_partial_failure_reports_published_so_far(self):
        self.build()
        artifacts = list(DEFAULT_ARTIFACTS) + [
            {
                "path": "dist/missing.txt",
                "publish": True,
                "media_type": "text/plain",
                "publish_as": "missing.txt",
            }
        ]
        self.write_contract(artifacts=artifacts)
        code, out, _err = self.publish("--allow-exec", "--json")
        self.assertEqual(code, 1)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(
            sorted(item["publish_as"] for item in receipt["published"]),
            ["app.svg", "report.md"],
        )
        self.assertEqual([item["publish_as"] for item in receipt["failed"]], ["missing.txt"])
        self.assertIn("不存在", receipt["failed"][0]["reason"])
        # 不回滚：已成功的两项确实落盘
        self.assertTrue((self.root / "__files__" / "report.md").is_file())


class PublishRepeatTests(PublishWorkspace):
    def test_repeat_publish_keeps_file_id_and_single_manifest_entry(self):
        self.build()
        first = self.single_json(self.publish("--json")[1])
        first_ids = {item["publish_as"]: item["file_id"] for item in first["published"]}

        second = self.single_json(self.publish("--json")[1])
        second_ids = {item["publish_as"]: item["file_id"] for item in second["published"]}
        self.assertEqual(first_ids, second_ids)
        for item in second["published"]:
            self.assertTrue(item["updated"])

        manifest = self.manifest()
        for name in ("app.svg", "report.md"):
            self.assertEqual(
                len([item for item in manifest["files"] if item["path"] == name]), 1
            )


class PublishDryRunTrustTests(PublishWorkspace):
    """P3-2 裁定：`--dry-run` 不执行代码、不写盘 → 豁免信任门（也不写 trust.json）。"""

    def _build_then_drop_trust(self):
        self.build()
        (self.cache / "trust.json").unlink()
        self.assertIsNone(trust_mod.read_trust(self.root, self.session_id))

    def test_dry_run_without_trust_is_allowed_and_writes_nothing(self):
        self._build_then_drop_trust()
        before = self.snapshot()
        code, out, err = self.publish("--dry-run", "--json")
        self.assertEqual(code, 0, err)
        receipt = self.single_json(out)
        self.assertEqual(receipt["status"], "dry_run")
        self.assertFalse(receipt["trust"]["confirmed"])
        self.assertEqual(self.snapshot(), before, "dry-run 豁免信任门也不得写盘")
        self.assertIsNone(trust_mod.read_trust(self.root, self.session_id))

    def test_real_publish_without_trust_is_exit_3(self):
        self._build_then_drop_trust()
        code, _out, err = self.publish()
        self.assertEqual(code, 3)
        self.assertIn("--allow-exec", err)


class PublishGateTests(PublishWorkspace):
    def test_missing_capability_is_exit_2(self):
        self.write_contract()  # 先有合法契约
        data = json.loads((self.root / "__src__" / "app.json").read_text("utf-8"))
        data["capabilities"] = ["build"]
        data.pop("artifacts")
        (self.root / "__src__" / "app.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        code, out, _err = self.publish("--allow-exec", "--json")
        self.assertEqual(code, 2)
        receipt = self.single_json(out)
        self.assertEqual(receipt["reason"], "capability_missing")

    def test_trust_gate_is_exit_3(self):
        code, _out, err = self.publish()
        self.assertEqual(code, 3)
        self.assertIn("--allow-exec", err)
        self.assertIsNone(trust_mod.read_trust(self.root, self.session_id))

    def test_reserved_publish_as_is_refused_even_on_bypass(self):
        self.build()
        manifest_before = self.manifest()
        contract = AppContract(
            app_id=self.session_id,
            capabilities=("publish",),
            entry=EntrySpec(kind="python", command=(sys.executable, "build.py"), cwd="."),
            build=None,
            artifacts=(
                ArtifactSpec(
                    path="dist/app.svg",
                    publish=True,
                    media_type="image/svg+xml",
                    publish_as="manifest.json",
                ),
            ),
            write_scope="cache-only",
        )
        session = refs.resolve_session(str(self.root))
        receipt = publish_mod.run_publish(contract, session)
        self.assertEqual(receipt["status"], "fail")
        self.assertEqual(receipt["published"], [])
        self.assertIn("保留名", receipt["failed"][0]["reason"])
        # manifest 未被覆盖
        self.assertEqual(self.manifest(), manifest_before)


if __name__ == "__main__":
    unittest.main()
