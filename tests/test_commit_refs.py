"""M3-B · cite 钉 commit + fork 节点引用（ref / deepcopy）。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca import citation, commit_reader, refs
from study_arca.entity import _substrate
from study_arca.entity.page import attach_file
from study_arca.network import ops as network_ops


class CommitRefsTests(SessionWorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.git = shutil.which("git")
        assert self.git
        self.register()
        source_payload = self.instantiate(
            template_id="stl-demo", title="源轮次", slug="source-round"
        )
        self.source = self.session_ref(source_payload)
        target_payload = self.instantiate(
            template_id="stl-demo", title="目标轮次", slug="target-round"
        )
        self.target = self.session_ref(target_payload)
        network_ops.init_network(self.target)
        self.project = refs.resolve_project(str(self.project_root))
        self.project_id = self.project.project_id

        blob = self.root / "evidence.pdf"
        blob.write_bytes(b"%PDF-1.7 cross-page")
        attachment = attach_file(self.source, blob, name="evidence.pdf")
        self.sha256 = attachment["sha256"]
        network_ops.init_network(self.source)
        network_ops.add_node(
            self.source,
            type="material",
            label="共享材料",
            props={"part": "body"},
            refs=[{"kind": "file", "value": self.sha256, "note": "evidence.pdf"}],
            node_id="n-mat-01",
        )
        network_ops.add_node(
            self.source,
            type="structured",
            label="结论",
            props={"part": "body.conclusions"},
            node_id="n-claim-01",
        )
        network_ops.link(
            self.source, rel="basis", from_node="n-claim-01", to_node="n-mat-01"
        )
        self.commit = self._commit("source round")

    # -- helpers -----------------------------------------------------------

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.git, "-C", str(self.project_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def _commit(self, message: str) -> str:
        self._git("add", "-A")
        result = self._git(
            "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-q", "-m", message
        )
        assert result.returncode == 0, result.stderr
        return self._git("rev-parse", "HEAD").stdout.strip()

    def _commit_staged(self, message: str) -> str:
        result = self._git(
            "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-q", "-m", message
        )
        assert result.returncode == 0, result.stderr
        return self._git("rev-parse", "HEAD").stdout.strip()

    def _source_object(self) -> Path:
        return (
            self.source.root
            / "__files__"
            / "objects"
            / self.sha256[:2]
            / self.sha256[2:4]
            / self.sha256
        )

    def _target_object(self) -> Path:
        return (
            self.target.root
            / "__files__"
            / "objects"
            / self.sha256[:2]
            / self.sha256[2:4]
            / self.sha256
        )

    def _target_records(self):
        model, _paths = _substrate.load_model(self.project.space_ref)
        return [
            record
            for record in model.files.values()
            if record.owner_page_id
            == next(
                page_id
                for page_id, rel in _paths.items()
                if rel == self.target.root.relative_to(self.project.space_ref.root).as_posix()
            )
        ]

    # -- cite --------------------------------------------------------------

    def test_cite_from_commit_writes_record_and_nodes(self):
        result = citation.cite_from_commit(
            self.target, self.project, self.commit, ["n-claim-01"]
        )
        self.assertEqual(result["commit"], self.commit)
        self.assertEqual(result["text_tree_hash"], commit_reader.text_tree_hash(self.project_root, self.commit))
        records = citation.load_records(self.target)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(
            set(record),
            {
                "schema",
                "source_project",
                "commit",
                "text_tree_hash",
                "node_ids",
                "blobs",
                "created_at",
            },
        )
        self.assertEqual(record["source_project"], self.project_id)
        self.assertEqual(record["node_ids"], ["n-claim-01"])
        self.assertTrue(
            any(item["sha256"] == self.sha256 and item["state"] == "present" for item in record["blobs"])
        )
        network = json.loads(self.target.network_path.read_text(encoding="utf-8"))
        node = next(item for item in network["nodes"] if item.get("forked_from"))
        self.assertEqual(node["forked_from"]["commit"], self.commit)

        # 往返稳定：load → save → load
        before = citation.load_records(self.target)
        citation._save_records(self.target, before)
        self.assertEqual(citation.load_records(self.target), before)

    def test_cite_verify_ok_drifted_broken_and_upstream_ahead(self):
        citation.cite_from_commit(self.target, self.project, self.commit, ["n-claim-01"])
        verify = citation.verify_entity(self.target)
        self.assertEqual(verify["status"], "ok")
        self.assertFalse(verify["entries"][0]["upstream_ahead"])

        # 上游 HEAD 前进
        (self.project_root / "later.md").write_text("later\n", encoding="utf-8")
        self._commit("later")
        verify = citation.verify_entity(self.target)
        self.assertTrue(verify["entries"][0]["upstream_ahead"])

        # drifted：篡改记录里的 text_tree_hash
        records = citation.load_records(self.target)
        records[0]["text_tree_hash"] = "0" * 64
        citation._save_records(self.target, records)
        self.assertEqual(citation.verify_entity(self.target)["status"], "drifted")

        # broken：commit 不可达
        records[0]["text_tree_hash"] = commit_reader.text_tree_hash(
            self.project_root, self.commit
        )
        records[0]["commit"] = "0" * 40
        citation._save_records(self.target, records)
        self.assertEqual(citation.verify_entity(self.target)["status"], "broken")

        # broken：blob 被删
        records[0]["commit"] = self.commit
        citation._save_records(self.target, records)
        self._source_object().unlink()
        verify = citation.verify_entity(self.target)
        self.assertEqual(verify["status"], "broken")
        self.assertIn(self.sha256, verify["entries"][0]["missing"])

        # CLI 退出码：broken → 1
        import contextlib
        import io

        from study_arca.cli import main

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            self.assertEqual(
                main(["session", "cite", str(self.target.root), "--verify"]), 1
            )

    def test_legacy_layout_commit_is_unreadable(self):
        """1.4.0 前的旧布局 commit：verify 标 unreadable，不判 broken。

        commit 必须**真的只有旧布局**——新布局标记（`__page__.json` /
        `__files__/manifest.json`）只要在同一棵树里，就按正判据算新布局。
        这里清空索引后只提交 `page.json`，构造一棵纯旧布局的树；cite 记录直接写，
        因为旧布局 commit 里没有 `__files__/network.json` 可供导入节点。
        """

        self._git("rm", "-r", "-q", "--cached", ".")
        (self.project_root / "page.json").write_text("{}", encoding="utf-8")
        self._git("add", "page.json")
        legacy = self._commit_staged("legacy layout")

        citation.citations_path(self.target).write_text(
            json.dumps(
                {
                    "schema": citation.CITATIONS_SCHEMA,
                    "entries": [
                        {
                            "schema": citation.RECORD_SCHEMA,
                            "source_project": self.project_id,
                            "commit": legacy,
                            "text_tree_hash": "0" * 64,
                            "node_ids": ["n-claim-01"],
                            "blobs": [],
                            "created_at": "2026-12-07T00:00:00+00:00",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        verify = citation.verify_entity(self.target)

        self.assertEqual(verify["status"], "unreadable")
        self.assertEqual(verify["entries"][0]["status"], "unreadable")
        self.assertEqual(verify["entries"][0]["reason"], "legacy_layout")

        # CLI 退出码：unreadable → 0（历史不可读不算引用损坏）
        import contextlib
        import io

        from study_arca.cli import main

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            self.assertEqual(
                main(["session", "cite", str(self.target.root), "--verify"]), 0
            )

    def test_unresolvable_project_with_legacy_record_is_unreadable(self):
        """源项目解析失败但磁盘有旧 `record.json`：判 unreadable，不判 broken。"""

        legacy_project_id = "p-20261207-legacy"
        legacy_dir = self.space_root / legacy_project_id
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "record.json").write_text(
            json.dumps(
                {"schema": refs.PROJECT_SCHEMA, "project_id": legacy_project_id}
            ),
            encoding="utf-8",
        )
        # 直接写 citations.json：_save_records 会先 load 整个 Space 模型，而裸目录
        # （只有 record.json、没有 __page__.json）会让 Space 模型不可用，干扰本用例。
        citation.citations_path(self.target).write_text(
            json.dumps(
                {
                    "schema": citation.CITATIONS_SCHEMA,
                    "entries": [
                        {
                            "schema": citation.RECORD_SCHEMA,
                            "source_project": legacy_project_id,
                            "commit": self.commit,
                            "text_tree_hash": "0" * 64,
                            "node_ids": [],
                            "blobs": [],
                            "created_at": "2026-12-07T00:00:00+00:00",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        verify = citation.verify_entity(self.target)

        self.assertEqual(verify["status"], "unreadable")
        self.assertEqual(verify["entries"][0]["status"], "unreadable")
        self.assertEqual(verify["entries"][0]["reason"], "legacy_layout")

    def test_report_from_commit_source(self):
        from study_arca import reporting

        plan_file = reporting.init_report(
            self.project_root,
            "rpt-0001",
            "commit 来源报告",
            from_source=f"{self.project_id}@{self.commit}",
        )
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        self.assertEqual(plan["sources"][0]["kind"], "commit")
        self.assertEqual(plan["sources"][0]["ref"], f"{self.project_id}@{self.commit}")
        item, errors = reporting._resolve_v1_commit_source(
            self.project_root, "s-0001", plan["sources"][0]["ref"]
        )
        self.assertEqual(errors, [])
        self.assertEqual(item["kind"], "commit")
        self.assertEqual(
            item["sha256"], commit_reader.text_tree_hash(self.project_root, self.commit)
        )

    def test_cli_cite_verify_and_fork_deepcopy(self):
        import contextlib
        import io

        from study_arca.cli import main

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(
                main(
                    [
                        "session",
                        "cite",
                        str(self.target.root),
                        "--from",
                        f"{self.project_id}@{self.commit}",
                        "--node",
                        "n-claim-01",
                    ]
                ),
                0,
            )
            self.assertEqual(
                main(["session", "cite", str(self.target.root), "--verify"]), 0
            )
            self.assertEqual(
                main(
                    [
                        "network",
                        "fork",
                        str(self.target.root),
                        "--from",
                        str(self.source.root),
                        "--node",
                        "n-mat-01",
                        "--deepcopy",
                    ]
                ),
                0,
            )
        self.assertTrue(self._target_object().is_file())

    def test_fork_deepcopy_after_ref_upgrades_in_place(self):
        network_ops.fork(self.target, self.source, "n-mat-01")
        ref_record = next(r for r in self._target_records() if r.ref is not None)
        self.assertFalse(self._target_object().exists())

        payload = network_ops.fork(
            self.target, self.source, "n-mat-01", deepcopy=True
        )
        self.assertEqual(payload["blobs"][0]["mode"], "deepcopy")
        owned = next(
            r for r in self._target_records() if r.filename == ref_record.filename
        )
        # ref → own：同一逻辑文件原地升级（FileId 复用合法且被记录），关键是字节真的写出
        self.assertEqual(owned.file_id, ref_record.file_id)
        self.assertIsNone(owned.ref)
        self.assertTrue(self._target_object().is_file())
        self.assertEqual(self._target_object().read_bytes(), b"%PDF-1.7 cross-page")

        result = _substrate.load_space_result(self.project.space_ref, integrity=True)
        page_rel = self.target.root.relative_to(self.project.space_ref.root).as_posix()
        page = next(item for item in result.integrity["pages"] if item["path"] == page_rel)
        self.assertEqual(page["state"], "complete")
        self.assertEqual(page["counts"].get("reference-only", 0), 0)

    def test_cite_includes_root_page_blob(self):
        record = json.loads(
            (self.project_root / "__record__.json").read_text(encoding="utf-8")
        )
        root_page_id = record["root_page_id"]
        media_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        written = _substrate.put_file(
            self.project.space_ref,
            page_id=root_page_id,
            filename="rpt-0001-docx.docx",
            payload=b"PK\x03\x04root-docx",
            media_type=media_type,
        )
        root_sha = written["sha256"]
        commit = self._commit("root page deliverable")

        result = citation.cite_from_commit(
            self.target, self.project, commit, ["n-claim-01"]
        )
        self.assertIn(root_sha, {item["sha256"] for item in result["blobs"]})
        cited = citation.load_records(self.target)[0]
        self.assertIn(root_sha, {item["sha256"] for item in cited["blobs"]})
        self.assertEqual(citation.verify_entity(self.target)["status"], "ok")

        root_object = (
            self.project_root
            / "__files__"
            / "objects"
            / root_sha[:2]
            / root_sha[2:4]
            / root_sha
        )
        root_object.unlink()
        verify = citation.verify_entity(self.target)
        self.assertEqual(verify["status"], "broken")
        self.assertIn(root_sha, verify["entries"][0]["missing"])

    # -- fork --------------------------------------------------------------

    def test_fork_default_writes_ref_without_copying_bytes(self):
        payload = network_ops.fork(self.target, self.source, "n-mat-01")
        self.assertEqual(payload["source"]["commit"], self.commit)
        node = payload["node"]
        self.assertEqual(node["forked_from"]["commit"], self.commit)

        records = self._target_records()
        refs_records = [record for record in records if record.ref is not None]
        self.assertEqual(len(refs_records), 1)
        record = refs_records[0]
        self.assertEqual(record.storage, "objects")
        self.assertEqual(record.sha256, self.sha256)
        self.assertEqual(
            dict(record.ref),
            {
                "project": self.project_id,
                "page": "ses-20261130-source-round",
                "sha256": self.sha256,
                "commit": self.commit,
            },
        )
        # 目标 Page 无该字节；上游字节仍在
        self.assertFalse(self._target_object().exists())
        self.assertTrue(self._source_object().is_file())

        # integrity：reference-only，不计 broken
        result = _substrate.load_space_result(self.project.space_ref, integrity=True)
        page_rel = self.target.root.relative_to(self.project.space_ref.root).as_posix()
        page = next(
            item for item in result.integrity["pages"] if item["path"] == page_rel
        )
        self.assertNotEqual(page["state"], "broken")
        self.assertGreaterEqual(page["counts"].get("reference-only", 0), 1)

    def test_fork_deepcopy_writes_bytes_with_new_file_id_and_no_ref(self):
        payload = network_ops.fork(
            self.target, self.source, "n-mat-01", deepcopy=True
        )
        self.assertTrue(payload["blobs"])
        records = self._target_records()
        copied = [record for record in records if record.filename in {item["filename"] for item in payload["blobs"]}]
        self.assertEqual(len(copied), 1)
        record = copied[0]
        self.assertIsNone(record.ref)
        self.assertEqual(record.storage, "objects")
        self.assertTrue(self._target_object().is_file())
        self.assertEqual(self._target_object().read_bytes(), b"%PDF-1.7 cross-page")
        self.assertNotEqual(record.file_id, "file_01")

    def test_default_fork_does_not_read_source_object_bytes(self):
        from arca_wiki import fsops

        original = Path.read_bytes
        original_guarded = fsops.read_guarded
        reads: list[str] = []
        source_object = self._source_object()
        source_rel = source_object.relative_to(self.project.space_ref.root).as_posix()

        def counting_read(self_path):  # noqa: ANN001
            if str(self_path) == str(source_object):
                reads.append(str(self_path))
            return original(self_path)

        def counting_guarded(root, relative, *args, **kwargs):  # noqa: ANN001
            if str(relative).replace("\\", "/") == source_rel:
                reads.append(str(relative))
            return original_guarded(root, relative, *args, **kwargs)

        Path.read_bytes = counting_read  # type: ignore[method-assign]
        fsops.read_guarded = counting_guarded  # type: ignore[assignment]
        try:
            network_ops.fork(self.target, self.source, "n-mat-01")
        finally:
            Path.read_bytes = original  # type: ignore[method-assign]
            fsops.read_guarded = original_guarded  # type: ignore[assignment]
        self.assertEqual(reads, [], "默认 fork 不得读上游对象字节")
