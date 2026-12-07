"""large-text 注册表（version-chain M2-A）：写读、upsert、fail-closed、闸门提示。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from study_arca import large_text as LT


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "__record__.json").write_text(
        json.dumps(
            {
                "schema": "sa.project/1",
                "project_id": "p-20261130-demo",
                "root_page_id": "page_root",
                "git": {"large_text_threshold_bytes": 8},
            }
        ),
        encoding="utf-8",
    )
    return root


def _write(root: Path, relative: str, data: bytes) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_register_existing_text_then_gate_passes(tmp_path):
    root = _project(tmp_path)
    source = _write(root, "notes/long.md", b"0123456789")  # 10 > 阈值 8

    payload = LT.register(source, reason="大段摘录", project=root)

    entry = payload["entry"]
    assert entry["path"] == "notes/long.md"
    assert entry["size"] == 10
    assert entry["sha256"] == hashlib.sha256(b"0123456789").hexdigest()
    assert entry["reason"] == "大段摘录"
    assert entry["registered_at"]
    registry = json.loads((root / ".arca" / "large-text.json").read_text(encoding="utf-8"))
    assert registry["schema"] == LT.REGISTRY_SCHEMA
    assert LT.read_registry(root)[0].path == "notes/long.md"

    # 闸门放行
    LT.require_registered(root, "notes/long.md", entry["sha256"], size=10, threshold=8)


def test_register_upsert_replaces_old_sha(tmp_path):
    root = _project(tmp_path)
    source = _write(root, "notes.md", b"first-version")
    first = LT.register(source, reason="v1", project=root)["entry"]

    source.write_bytes(b"second-version")
    second = LT.register(source, reason="v2", project=root)["entry"]

    assert second["sha256"] != first["sha256"]
    assert len(LT.read_registry(root)) == 1, "同 path 只保留一条"
    assert not LT.is_registered(root, "notes.md", first["sha256"])
    assert LT.is_registered(root, "notes.md", second["sha256"])


def test_pre_register_missing_path_with_explicit_digest(tmp_path):
    root = _project(tmp_path)
    digest = hashlib.sha256(b"pending").hexdigest()

    entry = LT.register(
        "__files__/pending.md", reason="预登记", project=root, sha256=digest, size=7
    )["entry"]

    assert entry["path"] == "__files__/pending.md"
    assert LT.is_registered(root, "__files__/pending.md", digest)


def test_register_rejects_blob_file(tmp_path):
    root = _project(tmp_path)
    source = _write(root, "evidence.pdf", b"%PDF-1.7\n")

    with pytest.raises(LT.LargeTextError) as excinfo:
        LT.register(source, reason="x", project=root)
    assert "blob" in str(excinfo.value)
    assert not (root / ".arca" / "large-text.json").exists()


def test_require_registered_error_has_two_exits_and_command(tmp_path):
    root = _project(tmp_path)
    digest = hashlib.sha256(b"x" * 20).hexdigest()

    with pytest.raises(LT.LargeTextError) as excinfo:
        LT.require_registered(root, "__files__/big.md", digest, size=20, threshold=8)

    message = str(excinfo.value)
    assert "large-text" in message
    assert "blob" in message
    assert "sa project large-text __files__/big.md" in message
    assert digest in message
    assert excinfo.value.code == "large_text_unregistered"


def test_missing_registry_reads_empty(tmp_path):
    root = _project(tmp_path)
    assert LT.read_registry(root) == ()


@pytest.mark.parametrize(
    "payload",
    [
        {"schema": "wrong/v1", "entries": []},
        {"schema": LT.REGISTRY_SCHEMA, "entries": {}},
        {
            "schema": LT.REGISTRY_SCHEMA,
            "entries": [{"path": "a.md", "size": 1, "sha256": "x", "reason": "r", "registered_at": "t"}],
        },
        {
            "schema": LT.REGISTRY_SCHEMA,
            "entries": [{"path": "../escape.md", "size": 1, "sha256": "a" * 64, "reason": "r", "registered_at": "t"}],
        },
        {
            "schema": LT.REGISTRY_SCHEMA,
            "entries": [{"path": "a.md", "size": 1, "sha256": "a" * 64, "reason": "", "registered_at": "t"}],
        },
    ],
)
def test_invalid_registry_shape_rejected(tmp_path, payload):
    root = _project(tmp_path)
    (root / ".arca").mkdir()
    (root / ".arca" / "large-text.json").write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(LT.LargeTextError):
        LT.read_registry(root)


def test_cli_project_large_text_registers(tmp_path, capsys):
    from study_arca.cli import main

    root = _project(tmp_path)
    _write(root, "notes/long.md", b"0123456789")

    code = main(
        [
            "project",
            "large-text",
            "notes/long.md",
            "--project",
            str(root),
            "--reason",
            "大段摘录",
        ]
    )

    assert code == 0
    captured = capsys.readouterr()
    assert '"command": "project large-text"' in captured.out
    assert LT.is_registered(
        root, "notes/long.md", hashlib.sha256(b"0123456789").hexdigest()
    )
