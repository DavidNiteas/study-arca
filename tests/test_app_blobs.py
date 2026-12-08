"""A2a 验收：本地对象字节 + 被引用外部 blob（ref）读取。"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from study_arca import refs
from study_arca.app import blobs as blobs_mod

APP_PROJECT_ID = "p-20260101-app"
SRC_PROJECT_ID = "p-20260101-src"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _write_manifest(page_dir: Path, schema: str, files: list[dict]) -> Path:
    return _write_json(
        page_dir / "__files__" / "manifest.json",
        {"schema": schema, "files": files},
    )


def _object_entry(sha: str, data: bytes, path: str = "asset.bin") -> dict:
    return {
        "file_id": "f-" + sha[:8],
        "path": path,
        "media_type": "application/octet-stream",
        "sha256": sha,
        "size": len(data),
        "storage": "objects",
    }


def _text_entry(sha: str, data: bytes, path: str) -> dict:
    return {
        "file_id": "f-" + sha[:8],
        "path": path,
        "media_type": "text/plain",
        "sha256": sha,
        "size": len(data),
    }


def _write_object(page_dir: Path, sha: str, data: bytes) -> Path:
    target = page_dir / "__files__" / "objects" / sha[:2] / sha[2:4] / sha
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


class BlobWorkspace:
    """一个 Space + 源项目 + app 会话（属另一个项目）。"""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.space_root = self.root / "space"
        _write_json(
            self.space_root / ".wiki" / "space.json",
            {"schema": "wiki-space/v2", "space_id": "space_test", "root_page_id": "root"},
        )
        self.space = refs.SpaceRef(root=self.space_root)
        self.app_project = refs.ProjectRef(self.space, APP_PROJECT_ID)
        _write_json(
            self.space_root / APP_PROJECT_ID / "__record__.json",
            {"schema": "sa.project/1", "project_id": APP_PROJECT_ID},
        )
        _write_json(
            self.space_root / SRC_PROJECT_ID / "__record__.json",
            {"schema": "sa.project/1", "project_id": SRC_PROJECT_ID},
        )
        self.session_id = "app-20261208-demo"
        self.session_root = self.app_project.root / self.session_id
        _write_json(
            self.session_root / "__files__" / "session.json",
            {"schema": "arca.session/1", "session_id": self.session_id},
        )
        self.session = refs.SessionRef(
            self.session_id, self.app_project, self.session_root
        )

    @property
    def source_root(self) -> Path:
        return self.space_root / SRC_PROJECT_ID

    def cleanup(self) -> None:
        self._tmp.cleanup()


class ReadRefBytesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = BlobWorkspace()
        self.addCleanup(self.ws.cleanup)
        self.session = self.ws.session

    def _ref(self, sha: str, *, page: str = "sub", project: str = SRC_PROJECT_ID) -> dict:
        return {
            "project": project,
            "page": page,
            "sha256": sha,
            "commit": "0" * 40,
        }

    def _prepare_object(self, data: bytes, *, page: str = "sub") -> str:
        sha = _sha(data)
        page_dir = self.ws.source_root / page if page else self.ws.source_root
        _write_manifest(page_dir, "wiki-files/v2", [_object_entry(sha, data)])
        _write_object(page_dir, sha, data)
        return sha

    def test_object_hit(self):
        data = b"svg-bytes"
        sha = self._prepare_object(data)
        payload, reason = blobs_mod.read_ref_bytes(self.session, self._ref(sha))
        self.assertEqual(reason, "")
        self.assertEqual(payload, data)

    def test_root_page_ref(self):
        data = b"root-asset"
        sha = self._prepare_object(data, page="")
        payload, reason = blobs_mod.read_ref_bytes(
            self.session, self._ref(sha, page="")
        )
        self.assertEqual(reason, "")
        self.assertEqual(payload, data)

    def test_text_entry_hit(self):
        data = b"plain text\n"
        sha = _sha(data)
        page_dir = self.ws.source_root / "sub"
        _write_manifest(page_dir, "wiki-files/v1", [_text_entry(sha, data, "data.txt")])
        (page_dir / "__files__" / "data.txt").write_bytes(data)
        payload, reason = blobs_mod.read_ref_bytes(self.session, self._ref(sha))
        self.assertEqual(reason, "")
        self.assertEqual(payload, data)

    def test_missing_object_returns_reason(self):
        payload, reason = blobs_mod.read_ref_bytes(
            self.session, self._ref("1" * 64)
        )
        self.assertIsNone(payload)
        self.assertEqual(reason, blobs_mod.REASON_OBJECT_MISSING)

    def test_sha_mismatch_returns_reason(self):
        data = b"expected-bytes"
        sha = _sha(data)
        page_dir = self.ws.source_root / "sub"
        _write_manifest(page_dir, "wiki-files/v2", [_object_entry(sha, data)])
        _write_object(page_dir, sha, b"tampered-bytes")
        payload, reason = blobs_mod.read_ref_bytes(self.session, self._ref(sha))
        self.assertIsNone(payload)
        self.assertEqual(reason, blobs_mod.REASON_SHA_MISMATCH)

    def test_ref_incomplete(self):
        sha = _sha(b"x")
        for ref in (
            {"project": SRC_PROJECT_ID, "page": "sub", "sha256": sha},  # 缺 commit
            {"project": SRC_PROJECT_ID, "page": "sub", "commit": "0" * 40},  # 缺 sha
            {"page": "sub", "sha256": sha, "commit": "0" * 40},  # 缺 project
            {
                "project": SRC_PROJECT_ID,
                "page": "../escape",
                "sha256": sha,
                "commit": "0" * 40,
            },
            {
                "project": SRC_PROJECT_ID,
                "page": "sub",
                "sha256": "not-a-sha",
                "commit": "0" * 40,
            },
            "not-a-mapping",
        ):
            payload, reason = blobs_mod.read_ref_bytes(self.session, ref)
            self.assertIsNone(payload)
            self.assertEqual(reason, blobs_mod.REASON_REF_INCOMPLETE, ref)

    def test_project_not_found(self):
        payload, reason = blobs_mod.read_ref_bytes(
            self.session, self._ref("2" * 64, project="p-20260101-missing")
        )
        self.assertIsNone(payload)
        self.assertEqual(reason, blobs_mod.REASON_PROJECT_NOT_FOUND)


class LocalObjectBytesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = BlobWorkspace()
        self.addCleanup(self.ws.cleanup)

    def test_root_objects_entry(self):
        data = b"local-object"
        sha = _sha(data)
        _write_manifest(
            self.ws.session_root,
            "wiki-files/v2",
            [_object_entry(sha, data)],
        )
        _write_object(self.ws.session_root, sha, data)
        payload, reason = blobs_mod.local_object_bytes(self.ws.session, sha)
        self.assertEqual(reason, "")
        self.assertEqual(payload, data)

    def test_cross_page_text_entry(self):
        data = b"nested text\n"
        sha = _sha(data)
        child = self.ws.session_root / "child-page"
        _write_manifest(child, "wiki-files/v1", [_text_entry(sha, data, "notes.md")])
        (child / "__files__" / "notes.md").write_bytes(data)
        payload, reason = blobs_mod.local_object_bytes(self.ws.session, sha)
        self.assertEqual(reason, "")
        self.assertEqual(payload, data)

    def test_missing_returns_reason(self):
        payload, reason = blobs_mod.local_object_bytes(self.ws.session, "3" * 64)
        self.assertIsNone(payload)
        self.assertEqual(reason, blobs_mod.REASON_OBJECT_MISSING)

    def test_does_not_leave_session(self):
        # 源项目里有同 sha 的字节，但 local_object_bytes 只应看本 session 页集。
        data = b"other-project"
        sha = _sha(data)
        _write_manifest(
            self.ws.source_root / "sub", "wiki-files/v2", [_object_entry(sha, data)]
        )
        _write_object(self.ws.source_root / "sub", sha, data)
        payload, reason = blobs_mod.local_object_bytes(self.ws.session, sha)
        self.assertIsNone(payload)
        self.assertEqual(reason, blobs_mod.REASON_OBJECT_MISSING)


if __name__ == "__main__":
    unittest.main()
