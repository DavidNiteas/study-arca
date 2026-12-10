"""view 门户 V3 测试：`sa view export --format svg`（网络图 → Page 对象区）。

对应 V3 验收：

- 落盘走 `_substrate.put_file`：manifest `storage=objects`、对象文件 `objects/ab/cd/<sha>`
  存在且文件名 = sha；对象字节不被 git 看见（`git status`/`git ls-files` 无 objects）；
- `load_space` 能读回该 File（`storage=objects`、`media_type=image/svg+xml`）；
- `--out`：项目外允许（副本字节与对象一致）；项目内非 `__cache__` 拒绝且零写入；
  `__cache__/` 下允许；
- 幂等：同名二次导出 FileId 不变、manifest 仍一条、对象按 sha 覆写、旧对象不 GC；
- 无网络 / 空网络 → `SessionError`，零产物；
- SVG 可被 `xml.etree.fromstring` 解析（合法 XML）；
- CLI `sa view export --json` 回执字段齐全。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from network_support import NetworkWorkspaceTest

from study_arca import cli, view_export
from study_arca.entity import _substrate
from study_arca.entity.errors import SessionError


class ViewExportBase(NetworkWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.init_network()
        self.add("source", "导出节点")

    # -- 便捷 ---------------------------------------------------------------

    def manifest_path(self) -> Path:
        return self.session.root / "__files__" / "manifest.json"

    def manifest_entries(self) -> list[dict]:
        data = json.loads(self.manifest_path().read_text(encoding="utf-8"))
        return data.get("files", [])

    def svg_entries(self) -> list[dict]:
        return [
            item
            for item in self.manifest_entries()
            if item.get("media_type") == view_export.SVG_MEDIA_TYPE
        ]

    def object_path(self, sha: str) -> Path:
        return (
            self.session.root
            / "__files__"
            / "objects"
            / sha[:2]
            / sha[2:4]
            / sha
        )

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout


class ExportObjectAreaTests(ViewExportBase):
    def test_export_lands_in_object_area_and_manifest(self):
        receipt = view_export.export_view_svg(self.session)

        self.assertEqual(receipt["status"], "ok")
        self.assertEqual(receipt["format"], "svg")
        self.assertEqual(receipt["storage"], "objects")
        self.assertEqual(receipt["session_id"], self.session.session_id)
        self.assertIsNone(receipt["out_path"])

        sha = receipt["sha256"]
        self.assertEqual(len(sha), 64)
        object_path = Path(receipt["object_path"])
        self.assertEqual(object_path, self.object_path(sha))
        self.assertTrue(object_path.is_file())
        self.assertEqual(object_path.name, sha)
        payload = object_path.read_bytes()
        self.assertEqual(receipt["size"], len(payload))
        ET.fromstring(payload)  # 合法 XML
        self.assertIn(b"<svg", payload)

        entries = self.svg_entries()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["file_id"], receipt["file_id"])
        self.assertEqual(entry["storage"], "objects")
        self.assertEqual(entry["media_type"], "image/svg+xml")
        self.assertEqual(entry["sha256"], sha)
        self.assertEqual(entry["size"], receipt["size"])
        self.assertEqual(entry["path"], view_export.SVG_FILENAME)

    def test_load_model_reads_back_the_object_file(self):
        receipt = view_export.export_view_svg(self.session)
        space = self.session.project_ref.space_ref
        model, _page_paths = _substrate.load_model(space)
        record = model.files[receipt["file_id"]]
        self.assertEqual(record.owner_page_id, self.session_root_page_id())
        self.assertEqual(record.filename, view_export.SVG_FILENAME)
        self.assertEqual(record.storage, "objects")
        self.assertEqual(record.media_type, "image/svg+xml")
        self.assertEqual(record.sha256, receipt["sha256"])
        self.assertEqual(record.size, receipt["size"])

    def test_objects_never_enter_git(self):
        receipt = view_export.export_view_svg(self.session)
        sha = receipt["sha256"]

        status = self.git("status", "--porcelain", "-uall")
        self.assertNotIn("__files__/objects", status.replace("\\", "/"), status)

        tracked = self.git("ls-files")
        self.assertNotIn("__files__/objects", tracked.replace("\\", "/"), tracked)

        ignored = subprocess.run(
            ["git", "-C", str(self.project_root), "check-ignore", "-q", receipt["object_path"]],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(ignored.returncode, 0, "对象区应被 .gitignore 忽略")
        # 对象文件本身确实存在（不是「不存在所以干净」）
        self.assertTrue(self.object_path(sha).is_file())

    def test_repeat_export_same_file_id_and_single_manifest_entry(self):
        first = view_export.export_view_svg(self.session)
        second = view_export.export_view_svg(self.session)

        self.assertEqual(first["file_id"], second["file_id"])
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertEqual(len(self.svg_entries()), 1)
        self.assertTrue(self.object_path(second["sha256"]).is_file())

    def test_reexport_after_network_change_overwrites_and_keeps_old_object(self):
        first = view_export.export_view_svg(self.session)
        self.add("material", "第二个节点")

        second = view_export.export_view_svg(self.session)
        self.assertEqual(first["file_id"], second["file_id"])
        self.assertNotEqual(first["sha256"], second["sha256"])
        entries = self.svg_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["sha256"], second["sha256"])
        # 内容已按 sha 覆写为最新网络
        ET.fromstring(self.object_path(second["sha256"]).read_bytes())
        # 旧对象不 GC（1.3.0 口径）
        self.assertTrue(self.object_path(first["sha256"]).is_file())


class ExportEmptyNetworkTests(NetworkWorkspaceTest):
    def test_missing_network_is_refused_without_artifacts(self):
        with self.assertRaises(SessionError) as ctx:
            view_export.export_view_svg(self.session)
        self.assertIn("无网络", str(ctx.exception))
        self.assertFalse((self.session.root / "__files__" / "objects").exists())
        manifest = self.session.root / "__files__" / "manifest.json"
        if manifest.is_file():
            entries = json.loads(manifest.read_text(encoding="utf-8")).get("files", [])
            self.assertFalse(
                any(item.get("media_type") == "image/svg+xml" for item in entries)
            )

    def test_zero_node_network_is_refused(self):
        self.init_network()
        with self.assertRaises(SessionError) as ctx:
            view_export.export_view_svg(self.session)
        self.assertIn("空", str(ctx.exception))
        self.assertFalse((self.session.root / "__files__" / "objects").exists())

    def test_unsupported_format_is_refused(self):
        self.init_network()
        self.add("source", "节点")
        with self.assertRaises(SessionError):
            view_export.export_view_svg(self.session, fmt="html")


class ExportOutPathTests(ViewExportBase):
    def test_outside_project_allowed_and_bytes_match(self):
        target = self.root / "independent" / "network.svg"
        receipt = view_export.export_view_svg(self.session, out=target)
        self.assertEqual(Path(receipt["out_path"]), target)
        self.assertTrue(target.is_file())
        object_bytes = self.object_path(receipt["sha256"]).read_bytes()
        self.assertEqual(target.read_bytes(), object_bytes)
        # 副本不登记新 File：manifest 仍只有一条 svg 条目
        self.assertEqual(len(self.svg_entries()), 1)

    def test_outside_other_git_repo_rejected_for_text_extensions(self):
        foreign = self.root / "foreign-repo"
        foreign.mkdir()
        result = subprocess.run(
            ["git", "-C", str(foreign), "init"], capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        before = self.manifest_path().read_bytes()

        for name in ("net.txt", "net.md", "net.json"):
            target = foreign / name
            with self.subTest(name=name):
                with self.assertRaises(SessionError) as ctx:
                    view_export.export_view_svg(self.session, out=target)
                self.assertIn("git", str(ctx.exception))
                self.assertFalse(target.exists())
                # 零写入：manifest 不变、对象区未创建
                self.assertEqual(self.manifest_path().read_bytes(), before)
                self.assertFalse((self.session.root / "__files__" / "objects").exists())
        status = subprocess.run(
            ["git", "-C", str(foreign), "status", "--porcelain", "-uall"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        ).stdout
        self.assertEqual(status.strip(), "")

    def test_outside_v1_project_rejected(self):
        foreign = self.root / "foreign-v1"
        foreign.mkdir()
        (foreign / "__record__.json").write_text(
            json.dumps({"schema": "sa.project/1", "project_id": "p-x"}), encoding="utf-8"
        )
        target = foreign / "net.txt"
        with self.assertRaises(SessionError) as ctx:
            view_export.export_view_svg(self.session, out=target)
        self.assertIn("v1", str(ctx.exception))
        self.assertFalse(target.exists())

    def test_inside_project_non_cache_is_refused_with_zero_writes(self):
        target = self.project_root / "stray" / "network.svg"
        before = self.manifest_path().read_bytes()
        catalog = self.project.space_ref.root / ".wiki" / "catalog.json"
        catalog_before = catalog.read_bytes() if catalog.is_file() else None
        with self.assertRaises(SessionError) as ctx:
            view_export.export_view_svg(self.session, out=target)
        self.assertIn("__cache__", str(ctx.exception))
        self.assertFalse(target.exists())
        self.assertEqual(self.manifest_path().read_bytes(), before)
        self.assertFalse((self.session.root / "__files__" / "objects").exists())
        self.assertFalse((self.session.root / "__cache__").exists())
        # 只读加载不得刷新/新建 `.wiki/catalog.json`
        catalog_after = catalog.read_bytes() if catalog.is_file() else None
        self.assertEqual(catalog_after, catalog_before)

    def test_inside_project_cache_allowed(self):
        target = self.session.root / "__cache__" / "export" / "network.svg"
        receipt = view_export.export_view_svg(self.session, out=target)
        self.assertTrue(target.is_file())
        self.assertEqual(
            target.read_bytes(), self.object_path(receipt["sha256"]).read_bytes()
        )

    def test_out_directory_is_refused(self):
        with self.assertRaises(SessionError):
            view_export.export_view_svg(self.session, out=self.root)

    def test_out_hardlink_to_external_tracked_file_refused(self):
        """P3：`--out` 目标已存在且 `st_nlink > 1` → 拒绝，链接指向的外部文件不变。"""

        foreign = self.root / "foreign-tracked"
        foreign.mkdir()
        subprocess.run(
            ["git", "-C", str(foreign), "init"], capture_output=True, check=True
        )
        tracked = foreign / "tracked.svg"
        tracked.write_bytes(b"external-original-bytes")
        subprocess.run(
            [
                "git",
                "-C",
                str(foreign),
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.com",
                "add",
                "tracked.svg",
            ],
            capture_output=True,
            check=True,
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(foreign),
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "track tracked.svg",
            ],
            capture_output=True,
            check=True,
        )
        self.assertEqual(
            subprocess.run(
                ["git", "-C", str(foreign), "status", "--porcelain", "-uall"],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
            ).stdout.strip(),
            "",
        )

        plain = self.root / "plain-out"  # 普通目录（不在任何仓内）
        plain.mkdir()
        target = plain / "network.svg"
        try:
            os.link(tracked, target)
        except (OSError, NotImplementedError) as exc:  # pragma: no cover - 文件系统不支持
            self.skipTest(f"文件系统不支持硬链接：{exc}")
        self.assertEqual(target.stat().st_nlink, 2)

        before = self.manifest_path().read_bytes()
        with self.assertRaises(SessionError) as ctx:
            view_export.export_view_svg(self.session, out=target)
        self.assertIn("硬链接", str(ctx.exception))
        # 外部已跟踪文件不被写穿，仓内仍干净
        self.assertEqual(tracked.read_bytes(), b"external-original-bytes")
        status = subprocess.run(
            ["git", "-C", str(foreign), "status", "--porcelain", "-uall"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        ).stdout
        self.assertEqual(status.strip(), "")
        self.assertEqual(
            subprocess.run(
                ["git", "-C", str(foreign), "ls-files"],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
            ).stdout.strip(),
            "tracked.svg",
        )
        # 零写入：manifest 不变、对象区未创建
        self.assertEqual(self.manifest_path().read_bytes(), before)
        self.assertFalse((self.session.root / "__files__" / "objects").exists())

    def test_copy_failure_leaves_no_object_registration(self):
        """P3：先写副本再登记对象——副本失败不得留下对象+manifest 的部分成功。"""

        target = self.root / "copy-fails.svg"
        before = self.manifest_path().read_bytes()
        with patch(
            "study_arca.view_export._write_copy",
            side_effect=SessionError("copy boom"),
        ):
            with self.assertRaises(SessionError):
                view_export.export_view_svg(self.session, out=target)
        self.assertFalse(target.exists())
        self.assertEqual(self.manifest_path().read_bytes(), before)
        self.assertFalse((self.session.root / "__files__" / "objects").exists())


class ExportCliTests(ViewExportBase):
    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_cli_json_receipt(self):
        code, out, err = self.run_cli(
            ["view", "export", str(self.session.root), "--format", "svg", "--json"]
        )
        self.assertEqual(code, 0, err)
        receipt = json.loads(out.strip())
        self.assertEqual(
            set(receipt),
            {
                "status",
                "session_id",
                "format",
                "file_id",
                "sha256",
                "size",
                "storage",
                "object_path",
                "out_path",
            },
        )
        self.assertEqual(receipt["format"], "svg")
        self.assertEqual(receipt["storage"], "objects")
        self.assertTrue(Path(receipt["object_path"]).is_file())

    def test_cli_rejects_project_internal_non_cache_out(self):
        target = self.project_root / "stray.svg"
        code, _out, err = self.run_cli(
            ["view", "export", str(self.session.root), "--out", str(target), "--json"]
        )
        self.assertEqual(code, 2)
        self.assertIn("__cache__", err)
        self.assertFalse(target.exists())

    def test_cli_rejects_outside_other_repo_text_extension(self):
        foreign = self.root / "foreign-cli"
        foreign.mkdir()
        subprocess.run(["git", "-C", str(foreign), "init"], capture_output=True)
        target = foreign / "net.txt"
        code, _out, err = self.run_cli(
            ["view", "export", str(self.session.root), "--out", str(target), "--json"]
        )
        self.assertEqual(code, 2)
        self.assertIn("git", err)
        self.assertFalse(target.exists())

    def test_cli_help_lists_export(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            cli.main(["view", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("export", out.getvalue())
        # 帮助文案与实现一致：项目外也排除其它 git 仓 / v1 项目
        export_help = io.StringIO()
        with contextlib.redirect_stdout(export_help), self.assertRaises(SystemExit):
            cli.main(["view", "export", "--help"])
        self.assertIn("git 仓", export_help.getvalue())


if __name__ == "__main__":
    unittest.main()
