"""view 门户 V2 测试：网络 / 引用 / 材料 / 对象复制 / 缺失降级 / SVG。

对应 V2 验收：

- 正文引用对象图片 → `assets/<sha>` 存在且 HTML 指向它；未引用 manifest 条目不复制；
- 网络节点 file ref → 复制；`ref` 条目 → 不复制、页面 reference-only、`missing_objects` 不含它；
- 删对象 → build 退 0 且 `missing_objects` 有记录、页面有占位；`--strict` 退 1；
- `--verify-citations` 前后 `verify_status` 从 `not_checked` 变真实三态（默认不解析 commit）；
- SVG：basis 链 y 顺序、contradiction 专属 class、标签转义、`xml.etree` 可解析、环不崩；
- 总量告警（阈值可控）；落位/只读回归（除门户 cache 外零写、catalog 不重写）。
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from network_support import NetworkWorkspaceTest

from study_arca import citation as citation_mod
from study_arca import portal
from study_arca import view_svg
from study_arca.entity import _substrate
from study_arca.entity import page as page_mod
from study_arca.entity.page import attach_file

PNG_A = b"\x89PNG\r\n\x1a\n" + bytes(range(48))
PNG_B = b"\x89PNG\r\n\x1a\n" + bytes(range(48, 96))

LFS_POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:" + b"a" * 64 + b"\n"
    b"size 123\n"
)


def read_portal_json(session) -> dict:
    path = portal.portal_dir(session) / "data" / "portal.json"
    return json.loads(path.read_text(encoding="utf-8"))


def read_part_html(session, part: str) -> str:
    root = portal.portal_dir(session)
    data = read_portal_json(session)
    entry = next(item for item in data["pages"] if item["part"] == part)
    return (root / entry["path"]).read_text(encoding="utf-8")


class PortalV2Base(NetworkWorkspaceTest):
    def source(self, name: str, data: bytes) -> Path:
        path = self.root / "sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def object_path(self, sha: str) -> Path:
        return (
            self.session.root
            / "__files__"
            / "objects"
            / sha[:2]
            / sha[2:4]
            / sha
        )


class BodyImageCopyTests(PortalV2Base):
    def test_referenced_image_copied_unreferenced_skipped(self):
        referenced = attach_file(self.session, self.source("pic.png", PNG_A))
        unreferenced = attach_file(self.session, self.source("other.png", PNG_B))
        page_mod.write_body(
            self.session,
            "正文见图。\n\n![示意图](__files__/pic.png)",
            part="body",
        )

        report = portal.build_portal(self.session)
        root = portal.portal_dir(self.session)
        sha = referenced["sha256"]
        other_sha = unreferenced["sha256"]

        self.assertTrue((root / "assets" / sha).is_file())
        self.assertEqual((root / "assets" / sha).read_bytes(), PNG_A)
        self.assertFalse((root / "assets" / other_sha).exists())

        html = read_part_html(self.session, "body")
        self.assertIn(f"../assets/{sha}", html)
        self.assertIn('src="../assets/', html)

        data = read_portal_json(self.session)
        self.assertEqual({item["sha256"] for item in data["assets"]}, {sha})
        entry = data["assets"][0]
        self.assertEqual(entry["path"], f"assets/{sha}")
        self.assertEqual(entry["filename"], "pic.png")
        self.assertEqual(entry["storage"], "objects")
        self.assertEqual(entry["referenced_by"], ["part:body"])
        self.assertEqual(report["asset_count"], 1)

        materials = {item["filename"]: item for item in data["materials"]}
        self.assertTrue(materials["pic.png"]["copied"])
        self.assertFalse(materials["other.png"]["copied"])

    def test_pointer_object_degrades_not_fetched_and_strict_fails(self):
        """blob-transport B1：对象是未拉取的 LFS 指针 → 缺失占位 reason=not_fetched。"""

        blob = attach_file(self.session, self.source("pic.png", PNG_A))
        page_mod.write_body(
            self.session,
            "图：\n\n![示意图](__files__/pic.png)",
            part="body",
        )
        sha = blob["sha256"]
        self.object_path(sha).write_bytes(LFS_POINTER)

        report = portal.build_portal(self.session)
        self.assertEqual(report["status"], "warn")
        self.assertEqual(report["asset_count"], 0)
        data = read_portal_json(self.session)
        self.assertEqual(len(data["missing_objects"]), 1)
        missing = data["missing_objects"][0]
        self.assertEqual(missing["sha256"], sha)
        self.assertEqual(missing["reason"], "not_fetched")
        self.assertIn("part:body", missing["referenced_by"])
        html = read_part_html(self.session, "body")
        self.assertIn("图片缺失", html)

        from study_arca import cli

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            strict_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--strict", "--json"]
            )
            plain_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--json"]
            )
        self.assertEqual(strict_rc, 1)
        self.assertEqual(plain_rc, 0)

    def test_parts_pages_do_not_carry_network_or_citations(self):
        self.init_network()
        self.add("source", "节点")
        portal.build_portal(self.session)
        index_html = (portal.portal_dir(self.session) / "index.html").read_text(
            encoding="utf-8"
        )
        body_html = read_part_html(self.session, "body")
        self.assertIn('<section class="network">', index_html)
        self.assertNotIn('<section class="network">', body_html)
        self.assertNotIn("<details", body_html)


class NetworkRefCopyTests(PortalV2Base):
    def test_network_file_ref_is_copied(self):
        blob = attach_file(self.session, self.source("note.pdf", b"%PDF-1.7 network"))
        self.init_network()
        node_id = self.add(
            "source",
            "证据文件",
            refs=[{"kind": "file", "value": blob["sha256"]}],
        )

        portal.build_portal(self.session)
        root = portal.portal_dir(self.session)
        sha = blob["sha256"]
        self.assertTrue((root / "assets" / sha).is_file())
        data = read_portal_json(self.session)
        entry = next(item for item in data["assets"] if item["sha256"] == sha)
        self.assertEqual(entry["referenced_by"], [f"network:{node_id}"])
        self.assertEqual(data["network"]["nodes"], 1)
        self.assertEqual(data["network"]["by_type"], {"source": 1})
        self.assertEqual(data["missing_objects"], [])
        # 索引内联 SVG，且是合法 XML
        index_html = (root / "index.html").read_text(encoding="utf-8")
        self.assertIn("network-svg", index_html)
        self.assertIn('class="node"', index_html)

    def test_ref_entry_is_reference_only_not_missing(self):
        page_id = self.session_root_page_id()
        space = self.session.project_ref.space_ref
        _substrate.put_ref_file(
            space,
            page_id=page_id,
            filename="upstream.png",
            sha256="a" * 64,
            size=10,
            media_type="image/png",
            ref={
                "project": "p-20260101-up",
                "page": "page_upstream",
                "sha256": "a" * 64,
                "commit": "abc1234",
            },
        )
        page_mod.write_body(
            self.session,
            "上游图：\n\n![上游](__files__/upstream.png)",
            part="body",
        )
        self.init_network()
        self.add(
            "source",
            "上游节点",
            refs=[{"kind": "file", "value": "a" * 64}],
        )

        report = portal.build_portal(self.session)
        data = read_portal_json(self.session)
        self.assertEqual(data["assets"], [])
        self.assertEqual(data["missing_objects"], [])
        self.assertFalse((portal.portal_dir(self.session) / "assets" / ("a" * 64)).exists())
        html = read_part_html(self.session, "body")
        self.assertIn("reference-only", html)
        materials = {item["filename"]: item for item in data["materials"]}
        self.assertTrue(materials["upstream.png"]["reference_only"])
        self.assertFalse(materials["upstream.png"]["copied"])

    def test_deleted_object_degrades_and_strict_fails(self):
        blob = attach_file(self.session, self.source("pic.png", PNG_A))
        page_mod.write_body(
            self.session,
            "图：\n\n![示意图](__files__/pic.png)",
            part="body",
        )
        sha = blob["sha256"]
        self.object_path(sha).unlink()

        report = portal.build_portal(self.session)
        self.assertEqual(report["status"], "warn")
        data = read_portal_json(self.session)
        self.assertEqual(len(data["missing_objects"]), 1)
        missing = data["missing_objects"][0]
        self.assertEqual(missing["sha256"], sha)
        self.assertEqual(missing["reason"], "object_missing")
        self.assertIn("part:body", missing["referenced_by"])
        html = read_part_html(self.session, "body")
        self.assertIn("图片缺失", html)

        from study_arca import cli

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            strict_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--strict", "--json"]
            )
            plain_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--json"]
            )
        self.assertEqual(strict_rc, 1)
        self.assertEqual(plain_rc, 0)


class ExternalAndCrossPageTests(PortalV2Base):
    def test_external_images_not_missing_and_strict_ok(self):
        page_mod.write_body(
            self.session,
            "外链：\n\n![外链](https://example.com/a.png)\n\n"
            "![内联](data:image/png;base64,AAAA)",
            part="body",
        )
        report = portal.build_portal(self.session)
        self.assertEqual(report["missing_count"], 0)
        self.assertEqual(report["status"], "ok")
        html = read_part_html(self.session, "body")
        self.assertIn('class="external" src="https://example.com/a.png"', html)
        self.assertIn('src="data:image/png;base64,AAAA"', html)
        self.assertNotIn("图片缺失", html)
        self.assertEqual(read_portal_json(self.session)["missing_objects"], [])

        from study_arca import cli

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            strict_rc = cli.main(
                ["view", "portal", "build", str(self.session.root), "--strict", "--json"]
            )
        self.assertEqual(strict_rc, 0)

    def test_image_attached_to_root_referenced_from_subpages(self):
        blob = attach_file(self.session, self.source("pic.png", PNG_A))
        page_mod.write_body(
            self.session,
            "子页引用根页图：\n\n![图](../__files__/pic.png)",
            part="body.conclusions",
        )
        page_mod.write_body(
            self.session,
            "另一子页：\n\n![图](__files__/pic.png)",
            part="body.progress",
        )

        portal.build_portal(self.session)
        root = portal.portal_dir(self.session)
        sha = blob["sha256"]
        self.assertTrue((root / "assets" / sha).is_file())
        self.assertIn(f"../assets/{sha}", read_part_html(self.session, "body.conclusions"))
        self.assertIn(f"../assets/{sha}", read_part_html(self.session, "body.progress"))
        data = read_portal_json(self.session)
        self.assertEqual(data["missing_objects"], [])
        entry = next(item for item in data["assets"] if item["sha256"] == sha)
        self.assertIn("part:body.conclusions", entry["referenced_by"])
        self.assertIn("part:body.progress", entry["referenced_by"])

    def test_ambiguous_same_name_not_guessed(self):
        parts = self.session_payload["card"]["parts"]
        progress_page = parts["body.progress"]["page_id"]
        attach_file(self.session, self.source("dup.png", PNG_A))
        attach_file(
            self.session, self.source("dup-b.png", PNG_B), page_id=progress_page, name="dup.png"
        )
        page_mod.write_body(
            self.session, "引用歧义：\n\n![图](__files__/dup.png)", part="body.conclusions"
        )

        report = portal.build_portal(self.session)
        data = read_portal_json(self.session)
        self.assertEqual(data["assets"], [])
        self.assertEqual(len(data["missing_objects"]), 1)
        missing = data["missing_objects"][0]
        self.assertEqual(missing["reason"], "ambiguous_source")
        self.assertEqual(missing["source"], "__files__/dup.png")
        self.assertEqual(missing["filename"], "dup.png")
        self.assertIn("part:body.conclusions", missing["referenced_by"])
        self.assertIn("图片缺失", read_part_html(self.session, "body.conclusions"))
        self.assertEqual(report["missing_count"], 1)

    def test_unresolved_local_image_records_source(self):
        page_mod.write_body(
            self.session, "坏图：\n\n![图](__files__/nope.png)", part="body"
        )
        portal.build_portal(self.session)
        missing = read_portal_json(self.session)["missing_objects"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["reason"], "not_in_manifest")
        self.assertEqual(missing[0]["filename"], "nope.png")
        self.assertEqual(missing[0]["source"], "__files__/nope.png")


class MultiNodeRefTests(PortalV2Base):
    def test_multiple_nodes_same_sha_all_referenced(self):
        blob = attach_file(self.session, self.source("note.pdf", b"%PDF-1.7 multi"))
        self.init_network()
        first = self.add(
            "source", "节点一", refs=[{"kind": "file", "value": blob["sha256"]}]
        )
        second = self.add(
            "material", "节点二", refs=[{"kind": "file", "value": blob["sha256"]}]
        )
        portal.build_portal(self.session)
        data = read_portal_json(self.session)
        entry = next(item for item in data["assets"] if item["sha256"] == blob["sha256"])
        self.assertEqual(
            set(entry["referenced_by"]),
            {f"network:{first}", f"network:{second}"},
        )


class CitationTests(PortalV2Base):
    def _write_citation(self) -> tuple[str, str]:
        source_project, commit = "p-20260101-up", "b" * 40
        citation_mod._save_records(
            self.session,
            [
                {
                    "schema": "sa.citation/1",
                    "source_project": source_project,
                    "commit": commit,
                    "text_tree_hash": "c" * 64,
                    "node_ids": ["n-x", "n-y"],
                    "blobs": [{"sha256": "d" * 64, "state": "present"}],
                    "created_at": "2026-11-30T00:00:00+00:00",
                }
            ],
        )
        return source_project, commit

    def test_default_not_checked_then_verify(self):
        source_project, commit = self._write_citation()

        with patch.object(
            portal.citation, "verify_entity", return_value={"entries": []}
        ) as fake:
            portal.build_portal(self.session)
        self.assertEqual(fake.call_count, 0, "默认不得调用 verify_entity（不解析 commit）")
        data = read_portal_json(self.session)
        self.assertEqual(len(data["citations"]), 1)
        citation_entry = data["citations"][0]
        self.assertEqual(citation_entry["verify_status"], "not_checked")
        self.assertEqual(citation_entry["node_count"], 2)
        self.assertEqual(citation_entry["blobs"], [{"sha256": "d" * 64, "state": "present"}])

        with patch.object(
            portal.citation,
            "verify_entity",
            return_value={
                "entries": [
                    {
                        "source_project": source_project,
                        "commit": commit,
                        "status": "drifted",
                    }
                ]
            },
        ) as fake2:
            portal.build_portal(self.session, verify_citations=True)
        self.assertEqual(fake2.call_count, 1)
        data = read_portal_json(self.session)
        self.assertEqual(data["citations"][0]["verify_status"], "drifted")


class AssetTotalWarningTests(PortalV2Base):
    def test_total_over_threshold_warns_not_blocks(self):
        blob = attach_file(self.session, self.source("pic.png", PNG_A))
        page_mod.write_body(
            self.session, "![图](__files__/pic.png)", part="body"
        )
        with patch.object(portal, "ASSET_TOTAL_WARN_BYTES", 8):
            report = portal.build_portal(self.session)
        self.assertEqual(report["status"], "warn")
        self.assertTrue(any("阈值" in item for item in report["warnings"]))
        # 不阻断：对象照样复制
        self.assertTrue(
            (portal.portal_dir(self.session) / "assets" / blob["sha256"]).is_file()
        )


class NetworkSvgTests(unittest.TestCase):
    def test_layering_escaping_and_xml(self):
        network = {
            "nodes": [
                {"node_id": "n-a", "type": "source", "label": "A < B & C"},
                {"node_id": "n-b", "type": "material", "label": "B"},
                {"node_id": "n-c", "type": "structured", "label": "C"},
                {"node_id": "n-d", "type": "dispute", "label": "D"},
            ],
            "edges": [
                {"rel": "basis", "from": "n-a", "to": "n-b"},
                {"rel": "basis", "from": "n-b", "to": "n-c"},
                {"rel": "contradiction", "from": "n-c", "to": "n-d"},
            ],
        }
        svg = view_svg.render_network_svg(network)
        ET.fromstring(svg)  # 合法 XML
        self.assertIn("&lt;", svg)
        self.assertIn("&amp;", svg)
        self.assertIn('class="edge contradiction"', svg)
        self.assertIn("stroke-dasharray", svg)
        self.assertIn('class="edge basis"', svg)

        import re

        ys: dict[str, float] = {}
        for match in re.finditer(
            r'data-node-id="(n-[a-z])"[^>]*transform="translate\(([0-9.]+),([0-9.]+)\)"',
            svg,
        ):
            ys[match.group(1)] = float(match.group(3))
        self.assertLess(ys["n-a"], ys["n-b"])
        self.assertLess(ys["n-b"], ys["n-c"])

    def test_empty_and_cycles_do_not_crash(self):
        ET.fromstring(view_svg.render_network_svg({}))
        ET.fromstring(view_svg.render_network_svg({"nodes": [], "edges": []}))
        cyclic = {
            "nodes": [
                {"node_id": "n-a", "type": "source", "label": "A"},
                {"node_id": "n-b", "type": "source", "label": "B"},
            ],
            "edges": [
                {"rel": "basis", "from": "n-a", "to": "n-b"},
                {"rel": "basis", "from": "n-b", "to": "n-a"},
            ],
        }
        ET.fromstring(view_svg.render_network_svg(cyclic))


class V2ReadOnlyTests(PortalV2Base):
    def _snapshot(self) -> dict[str, bytes]:
        space_root = self.project.space_ref.root
        snap: dict[str, bytes] = {}
        for path in space_root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(space_root)
            if ".git" in rel.parts or "__cache__" in rel.parts:
                continue
            if rel.as_posix() == ".gitignore":
                continue
            snap[rel.as_posix()] = path.read_bytes()
        return snap

    def _catalogs(self) -> dict[str, bytes]:
        space_root = self.project.space_ref.root
        return {
            path.relative_to(space_root).as_posix(): path.read_bytes()
            for path in space_root.rglob("catalog.json")
            if ".wiki" in path.relative_to(space_root).parts
        }

    def test_build_with_assets_touches_only_cache(self):
        blob = attach_file(self.session, self.source("pic.png", PNG_A))
        page_mod.write_body(self.session, "![图](__files__/pic.png)", part="body")
        self.init_network()
        self.add("source", "节点", refs=[{"kind": "file", "value": blob["sha256"]}])

        before = self._snapshot()
        catalogs_before = self._catalogs()
        portal.build_portal(self.session)
        self.assertEqual(before, self._snapshot())
        self.assertEqual(catalogs_before, self._catalogs())


class IndentedH1Tests(PortalV2Base):
    """P3：行首带缩进的 `# H1` 不应渲染出字面量 `#`。"""

    def test_indented_h1_has_no_literal_hash(self):
        page_mod.write_body(
            self.session, "  # 缩进一级标题\n\n正文内容XYZ", part="body.conclusions"
        )
        portal.build_portal(self.session)
        html = read_part_html(self.session, "body.conclusions")
        self.assertIn("缩进一级标题", html)
        self.assertIn("正文内容XYZ", html)
        self.assertNotIn("# 缩进一级标题", html)


class BuildReparseTests(PortalV2Base):
    """P3：build 也拒绝 junction/symlink 落点（与 clean 对称）。"""

    def test_build_refuses_junction(self):
        import os
        import subprocess

        if os.name != "nt":
            self.skipTest("junction 仅 Windows")
        target = portal.portal_dir(self.session)
        outside = self.root / "outside-portal-build"
        outside.mkdir(parents=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(target), str(outside)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode != 0:
            self.skipTest(f"无法创建 junction：{result.stdout} {result.stderr}")

        def _cleanup():
            subprocess.run(["cmd", "/c", "rmdir", str(target)], capture_output=True)
            import shutil

            shutil.rmtree(outside, ignore_errors=True)

        self.addCleanup(_cleanup)
        from study_arca.entity.errors import SessionError

        with self.assertRaises(SessionError):
            portal.build_portal(self.session)

    def test_build_refuses_data_junction(self):
        import os
        import shutil
        import subprocess

        if os.name != "nt":
            self.skipTest("junction 仅 Windows")
        out = portal.portal_dir(self.session)
        out.mkdir(parents=True, exist_ok=True)
        data = out / "data"
        outside = self.root / "outside-data-build"
        outside.mkdir(parents=True)
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(data), str(outside)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode != 0:
            self.skipTest(f"无法创建 junction：{result.stdout} {result.stderr}")

        def _cleanup():
            subprocess.run(["cmd", "/c", "rmdir", str(data)], capture_output=True)
            shutil.rmtree(outside, ignore_errors=True)
            shutil.rmtree(out, ignore_errors=True)

        self.addCleanup(_cleanup)
        from study_arca.entity.errors import SessionError

        with self.assertRaises(SessionError):
            portal.build_portal(self.session)
        # 外部目标未被写入（门户目录外零写入）
        self.assertEqual(list(outside.iterdir()), [])

    def test_build_refuses_index_link(self):
        import os

        from study_arca.entity.errors import SessionError

        out = portal.portal_dir(self.session)
        out.mkdir(parents=True, exist_ok=True)
        index = out / "index.html"
        covered = False

        # 场景 A：符号链接（POSIX symlink / Windows symlink）
        symlink_outside = self.root / "outside-index-symlink.html"
        symlink_outside.write_text("SAFE", encoding="utf-8")
        try:
            index.symlink_to(symlink_outside)
        except (OSError, NotImplementedError):
            index.unlink(missing_ok=True)
        else:
            covered = True
            with self.assertRaises(SessionError):
                portal.build_portal(self.session)
            self.assertEqual(
                symlink_outside.read_text(encoding="utf-8"), "SAFE"
            )
            index.unlink(missing_ok=True)

        # 场景 B：硬链接（mklink /H 等价；写穿外部文件）
        hardlink_outside = self.root / "outside-index-hardlink.html"
        hardlink_outside.write_text("SAFE", encoding="utf-8")
        try:
            os.link(hardlink_outside, index)
        except (OSError, NotImplementedError):
            index.unlink(missing_ok=True)
        else:
            covered = True
            with self.assertRaises(SessionError):
                portal.build_portal(self.session)
            self.assertEqual(
                hardlink_outside.read_text(encoding="utf-8"), "SAFE"
            )
            index.unlink(missing_ok=True)

        if not covered:
            self.skipTest("当前平台无法创建符号链接/硬链接")


class CrossPageResolverTests(unittest.TestCase):
    """V2 复审建议：跨页解析两阶段的定点回归（此前只有临时探针覆盖）。"""

    @staticmethod
    def _record(path, filename, owner_page_id, file_id):
        from types import SimpleNamespace

        return SimpleNamespace(
            path=path,
            filename=filename,
            owner_page_id=owner_page_id,
            file_id=file_id,
        )

    def _resolver(self, files_by_page):
        return portal._PortalAssets(
            space_root=Path("."),
            page_paths={},
            files_by_page=files_by_page,
            files_by_sha={},
            assets_root=Path("assets"),
            out_dir=Path("."),
            warnings=[],
        )

    def test_stage1_logical_path_beats_basename_conflict(self):
        logical_hit = self._record("docs/pic.png", "pic.png", "p-root", "f-logical")
        basename_hit = self._record(None, "pic.png", "p-progress", "f-basename")
        resolver = self._resolver(
            {"p-root": [logical_hit], "p-progress": [basename_hit]}
        )
        found = resolver._match_across_pages("../__files__/docs/pic.png", "p-current")
        self.assertIs(found, logical_hit, "阶段 1 逻辑路径唯一命中必须压过同名 basename")

    def test_stage2_basename_unique_hit(self):
        basename_hit = self._record(None, "pic.png", "p-progress", "f-basename")
        resolver = self._resolver({"p-progress": [basename_hit]})
        found = resolver._match_across_pages("../__files__/docs/pic.png", "p-current")
        self.assertIs(found, basename_hit, "阶段 2 basename 唯一命中应解析到该记录")


def _assert_no_duplicate_test_definitions() -> None:
    """防回归：同名顶层类 / 同类内重复 `test_*` 方法会被后定义静默覆盖（测试丢收集）。

    模块级检查（不是测试用例，不占收集数）：扫描 `tests/test_*.py` 的 AST——
    同一文件顶层 `ClassDef` 重名、或同一类内 `test_*` 方法（`FunctionDef`/
    `AsyncFunctionDef`）重名，任一出现即抛错，让收集阶段直接失败。
    """

    tests_dir = Path(__file__).resolve().parent
    duplicates: dict[str, list[str]] = {}
    for path in sorted(tests_dir.glob("test_*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError):
            continue
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
        names = [node.name for node in classes]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            duplicates[f"{path.name}::<module>"] = repeated
        for class_node in classes:
            methods = [
                item.name
                for item in class_node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                and item.name.startswith("test_")
            ]
            repeated_methods = sorted(
                {name for name in methods if methods.count(name) > 1}
            )
            if repeated_methods:
                duplicates[f"{path.name}::{class_node.name}"] = repeated_methods
    if duplicates:
        raise AssertionError(
            "测试模块存在同名顶层类或同类重复 test_* 方法"
            f"（后定义会静默覆盖，测试被丢收集）：{duplicates}"
        )


_assert_no_duplicate_test_definitions()


if __name__ == "__main__":
    unittest.main()
