"""M3-B · `commit_reader` 单元测试（真实临时 git 仓，不 checkout）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from study_arca import commit_reader


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    result = _git(
        root,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@localhost",
        "commit",
        "-q",
        "-m",
        message,
    )
    assert result.returncode == 0, result.stderr
    return _git(root, "rev-parse", "HEAD").stdout.strip()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _manifest(page: str, sha: str, size: int) -> dict:
    return {
        "schema": "wiki-files/v2",
        "files": [
            {
                "file_id": "file_01",
                "owner_page_id": page,
                "filename": "evidence.pdf",
                "path": "evidence.pdf",
                "media_type": "application/pdf",
                "size": size,
                "sha256": sha,
                "storage": "objects",
            }
        ],
    }


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "-q")
    _write(root / "__record__.json", b'{"schema":"sa.project/1","project_id":"p-20261207-x"}\n')
    _write(root / "ses-1" / "__index__.md", b"# session\n")
    sha = "a" * 64
    _write(root / "ses-1" / "__files__" / "manifest.json", json.dumps(_manifest("ses-1", sha, 5)).encode())
    _write(root / "ses-1" / "__files__" / "network.json", b'{"schema":"sa.network/1","nodes":[]}\n')
    _write(root / "ses-1" / "__files__" / "objects" / sha[:2] / sha[2:4] / sha, b"bytes")
    # 根页（page_rel=""）：manifest + network 都在 `__files__/` 下（无前导目录）
    root_sha = "e" * 64
    _write(root / "__files__" / "manifest.json", json.dumps(_manifest("", root_sha, 7)).encode())
    _write(
        root / "__files__" / "network.json",
        b'{"schema":"sa.network/1","network_id":"net-root-01","nodes":[{"node_id":"n-root"}],"edges":[]}\n',
    )
    _write(root / "__files__" / "objects" / root_sha[:2] / root_sha[2:4] / root_sha, b"rootbytes")
    _write(root / "__cache__" / "x.txt", b"cache\n")
    _write(root / "__temp__" / "y.txt", b"temp\n")
    _write(root / ".arca" / "logs" / "z.log", b"log\n")
    _write(root / "__files__" / "report" / "rpt-0001" / "plans" / "p.json", b"{}\n")
    _write(root / "__files__" / "report" / "rpt-0001" / "previews" / "p.png", b"\x00")
    _commit(root, "one")
    return root


def test_text_tree_hash_excludes_objects_and_report_derived(repo: Path):
    commit = _git(repo, "rev-parse", "HEAD").stdout.strip()
    paths = [path for path, _sha in commit_reader.text_entries(repo, commit)]
    assert "__record__.json" in paths
    assert "ses-1/__files__/manifest.json" in paths
    assert "ses-1/__files__/network.json" in paths
    assert not any("objects" in path for path in paths)
    assert not any("__cache__" in path or "__temp__" in path for path in paths)
    assert not any(".arca/logs/" in path for path in paths)
    assert not any("plans" in path or "previews" in path for path in paths)

    again = commit_reader.text_tree_hash(repo, commit)
    blob_shas = {path: sha for path, sha in commit_reader.text_entries(repo, commit)}
    import hashlib

    expected = hashlib.sha256(
        "\n".join(f"{path}\0{blob_shas[path]}" for path in sorted(blob_shas)).encode()
    ).hexdigest()
    assert again == expected


def test_blobs_at_present_missing_folded(repo: Path):
    commit = _git(repo, "rev-parse", "HEAD").stdout.strip()
    sha = "a" * 64

    def states() -> dict[str, str]:
        return {item["sha256"]: item["state"] for item in commit_reader.blobs_at(repo, commit)}

    assert states()[sha] == "present"
    assert states()["e" * 64] == "present"

    object_path = repo / "ses-1" / "__files__" / "objects" / sha[:2] / sha[2:4] / sha
    object_path.unlink()
    assert states()[sha] == "missing"

    from arca_wiki.adapters.filesystem import folds as wiki_folds

    fold = wiki_folds.Fold(
        fold_id="fold_" + "0" * 16,
        created_at="2026-12-07T00:00:00+00:00",
        reason="gc",
        keep={},
        drop=(sha,),
        objects_digest=wiki_folds.objects_digest({}, [sha]),
        trusted=True,
    )
    wiki_folds.write_folds(str(repo), "ses-1", [fold])
    assert states()[sha] == "folded"


def test_root_page_manifest_and_network_are_read(repo: Path):
    commit = _git(repo, "rev-parse", "HEAD").stdout.strip()
    manifests = dict(commit_reader.iter_manifests(repo, commit))
    assert "" in manifests, "根页 __files__/manifest.json 必须被读到"
    assert manifests[""]["files"][0]["sha256"] == "e" * 64

    networks = dict(commit_reader.iter_network_files(repo, commit))
    assert "" in networks, "根页 __files__/network.json 必须被读到"
    assert networks[""]["network_id"] == "net-root-01"

    entries = commit_reader.object_entries(repo, commit)
    assert any(item["page"] == "" and item["sha256"] == "e" * 64 for item in entries)
    states = commit_reader.blobs_at(repo, commit)
    assert {"sha256": "e" * 64, "state": "present"} in states

    root_object = repo / "__files__" / "objects" / ("e" * 2) / ("e" * 2) / ("e" * 64)
    root_object.unlink()
    states = commit_reader.blobs_at(repo, commit)
    assert {"sha256": "e" * 64, "state": "missing"} in states


def test_new_layout_with_files_index_is_not_legacy(repo: Path):
    """P2 回归：新布局 commit 里的 `__files__/index.md` 不是旧布局标记。

    `is_legacy_layout` 曾只按 basename 匹配，任何 `index.md`（包括
    `<page>/__files__/index.md` 这种新布局材料索引）都会被误判旧布局。
    """

    _write(repo / "ses-1" / "__files__" / "index.md", b"# material index\n")
    commit = _commit(repo, "files-index")
    assert commit_reader.is_legacy_layout(repo, commit) is False


def test_legacy_layout_markers_still_detected(tmp_path: Path):
    """正判据缺位时，页根深度的旧名仍必须判旧布局。"""

    root = tmp_path / "legacy"
    root.mkdir()
    _git(root, "init", "-q")
    _write(root / "record.json", b"{}")
    _write(root / "ses-1" / "page.json", b"{}")
    _write(root / "ses-1" / "index.md", b"# old\n")
    _write(root / "ses-1" / "files" / "manifest.json", b"{}")
    commit = _commit(root, "legacy")
    assert commit_reader.is_legacy_layout(root, commit) is True


def test_legacy_material_named_page_meta_is_not_mistaken_for_new_layout(tmp_path: Path):
    """P3 回归：旧树里恰好有名为 `__page__.json` 的材料文件 → 仍是旧布局。

    正判据若按任意深度 basename 匹配 `__page__.json`，会把 `ses-1/files/__page__.json`
    （旧布局材料）误判成新布局，从而放过一棵纯旧树。修正后正判据只认页根/项目根位置。
    """

    root = tmp_path / "legacy-material"
    root.mkdir()
    _git(root, "init", "-q")
    _write(root / "record.json", b"{}")
    _write(root / "ses-1" / "page.json", b"{}")
    _write(root / "ses-1" / "index.md", b"# old\n")
    _write(root / "ses-1" / "files" / "manifest.json", b"{}")
    # 材料名恰好是 `__page__.json`（旧布局的 files/ 材料区）
    _write(root / "ses-1" / "files" / "__page__.json", b"material\n")
    commit = _commit(root, "legacy material")
    assert commit_reader.is_legacy_layout(root, commit) is True


def test_upstream_ahead(repo: Path):
    first = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert commit_reader.upstream_ahead(repo, first) is False
    _write(repo / "later.md", b"later\n")
    _commit(repo, "two")
    assert commit_reader.upstream_ahead(repo, first) is True


def test_split_ref_and_unreachable(repo: Path):
    assert commit_reader.split_ref("p-20261207-x@abc123") == ("p-20261207-x", "abc123")
    with pytest.raises(commit_reader.CommitReaderError):
        commit_reader.split_ref("no-at-sign")
    with pytest.raises(commit_reader.CommitReaderError):
        commit_reader.split_ref("@abc")
    assert commit_reader.resolve_commit(repo, "0" * 40) is None
