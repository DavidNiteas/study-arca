"""项目级 git 版本链（version-chain M2-A）：强制 init / 基线提交 / gitignore / hooks。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from study_arca import version_control as VC


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _seed_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "__record__.json").write_text(
        json.dumps({"schema": "sa.project/1", "project_id": "p-20261130-demo"}),
        encoding="utf-8",
    )
    (root / "__page__.json").write_text('{"schema": "wiki-page/v1"}', encoding="utf-8")
    (root / "__index__.md").write_text("# 根页\n", encoding="utf-8")
    return root


def test_ensure_project_git_creates_repo_baseline_and_ignores(tmp_path):
    root = _seed_project(tmp_path)

    report = VC.ensure_project_git(root, message="chore: init demo")

    assert report["initialized"] is True
    assert report["committed"] is True
    assert report["commit"]
    assert (root / ".git").is_dir()
    assert (root / ".arca" / "hooks").is_dir()
    assert (root / ".gitignore").read_text(encoding="utf-8").find("**/__files__/objects/") >= 0
    assert _git(root, "config", "core.hooksPath").stdout.strip() == VC.HOOKS_PATH_CONFIG
    assert _git(root, "status", "--porcelain").stdout.strip() == ""

    tracked = set(_git(root, "ls-files").stdout.splitlines())
    assert "__record__.json" in tracked
    assert "__page__.json" in tracked
    assert "__index__.md" in tracked
    assert ".gitignore" in tracked

    object_path = root / "session" / "__files__" / "objects" / "ab" / "cd" / ("a" * 64)
    object_path.parent.mkdir(parents=True)
    object_path.write_bytes(b"blob")
    assert _git(root, "check-ignore", "-q", object_path.relative_to(root).as_posix()).returncode == 0
    # 文本域不得被忽略
    assert _git(root, "check-ignore", "-q", "__record__.json").returncode == 1
    assert _git(root, "check-ignore", "-q", "__page__.json").returncode == 1


def test_ensure_project_git_is_idempotent(tmp_path):
    root = _seed_project(tmp_path)
    first = VC.ensure_project_git(root, message="init")
    second = VC.ensure_project_git(root, message="init again")

    assert first["committed"] is True
    assert second["initialized"] is False
    assert second["committed"] is False
    assert _git(root, "status", "--porcelain").stdout.strip() == ""
    assert _git(root, "rev-parse", "HEAD").stdout.strip() == first["commit"]


def test_gitignore_merge_preserves_user_lines_and_is_idempotent(tmp_path):
    root = _seed_project(tmp_path)
    (root / ".gitignore").write_text("# 用户规则\ndrafts/\n", encoding="utf-8")

    added = VC.ensure_gitignore(root)
    text = (root / ".gitignore").read_text(encoding="utf-8")

    assert added == VC.GITIGNORE_RULES
    assert text.startswith("# 用户规则\ndrafts/\n")
    assert "**/__files__/objects/" in text
    assert "**/__cache__/" in text
    assert "**/__temp__/" in text
    assert ".arca/logs/" in text
    assert ".arca/tmp/" not in text
    # 第二次无任何字节变化
    before = (root / ".gitignore").read_bytes()
    assert VC.ensure_gitignore(root) == ()
    assert (root / ".gitignore").read_bytes() == before


def test_gitignore_backfills_new_rules_in_old_project(tmp_path):
    """旧项目的 `.gitignore` 只有旧规则：ensure 追加缺失项，保留既有内容。"""

    root = _seed_project(tmp_path)
    (root / ".gitignore").write_text(
        "# 旧项目\n**/__files__/objects/\n.arca/tmp/\n", encoding="utf-8"
    )

    added = VC.ensure_gitignore(root)
    text = (root / ".gitignore").read_text(encoding="utf-8")

    assert "**/__cache__/" in added
    assert "**/__temp__/" in added
    assert ".arca/logs/" in added
    assert text.startswith("# 旧项目\n**/__files__/objects/\n.arca/tmp/\n")
    assert "**/__cache__/" in text and "**/__temp__/" in text and ".arca/logs/" in text
    assert VC.ensure_gitignore(root) == ()


def test_ensure_git_disables_eol_conversion_under_global_autocrlf(tmp_path, monkeypatch):
    root = _seed_project(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.autocrlf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")

    report = VC.ensure_project_git(root, message="init")

    assert report["gitattributes_added"] == [VC.GITATTRIBUTES_RULE]
    assert _git(root, "config", "--local", "--get", "core.autocrlf").stdout.strip() == "false"
    attributes = (root / VC.GITATTRIBUTES_NAME).read_text(encoding="utf-8")
    assert VC.GITATTRIBUTES_RULE in attributes
    assert "gitattributes" in _git(root, "ls-files").stdout
    assert _git(root, "status", "--porcelain").stdout.strip() == ""


def test_gitattributes_merge_preserves_user_lines_and_is_idempotent(tmp_path):
    root = _seed_project(tmp_path)
    (root / VC.GITATTRIBUTES_NAME).write_text("*.md text\n", encoding="utf-8")

    added = VC.ensure_gitattributes(root)
    text = (root / VC.GITATTRIBUTES_NAME).read_text(encoding="utf-8")

    assert added == (VC.GITATTRIBUTES_RULE,)
    assert text.startswith("*.md text\n")
    assert VC.GITATTRIBUTES_RULE in text
    before = (root / VC.GITATTRIBUTES_NAME).read_bytes()
    assert VC.ensure_gitattributes(root) == ()
    assert (root / VC.GITATTRIBUTES_NAME).read_bytes() == before


def test_guard_rejects_blob_in_v1_dir_without_git(tmp_path):
    """P2-1：目录含 __record__.json（必将 git 化）即拒绝 blob，即使此刻没有 .git。"""
    import pytest as _pytest

    from study_arca.managed_write import ManagedWriteError, guard_plain_write

    root = tmp_path / "v1-no-git"
    root.mkdir()
    (root / "__record__.json").write_text(
        json.dumps({"schema": "sa.project/1", "project_id": "p-20261130-demo"}),
        encoding="utf-8",
    )
    with _pytest.raises(ManagedWriteError):
        guard_plain_write(
            root,
            "__files__/report/rpt-0001/artifacts/report.docx",
            "report.docx",
            b"PK\x03\x04",
        )
    assert not (root / "__files__").exists()


def test_missing_git_is_hard_error(monkeypatch):
    monkeypatch.setattr(VC.shutil, "which", lambda name: None)
    with pytest.raises(VC.VersionControlError) as excinfo:
        VC.require_git()
    assert "git" in str(excinfo.value)


def test_new_project_is_git_versioned(tmp_path):
    from datetime import datetime

    from study_arca import arca as arca_ops
    from study_arca import refs

    cache = tmp_path / "cfg" / "spaces.json"
    arca_root = tmp_path / "arca"
    space_root = arca_root / "research"
    arca_ops.init_arca(arca_root, name="demo", cache_path=cache)
    arca_ops.create_space(arca_root, name="research", cache_path=cache)

    payload = arca_ops.new_project(
        space_root, title="Demo", slug="demo", date=datetime(2026, 11, 30), cache_path=cache
    )

    project_root = Path(payload["project_ref"])
    assert payload["git"]["initialized"] is True
    assert payload["git"]["committed"] is True
    assert (project_root / ".git").is_dir()
    assert _git(project_root, "rev-parse", "HEAD").returncode == 0
    record = refs.read_project_record(project_root)
    assert record["git"]["large_text_threshold_bytes"] == 1 << 20
