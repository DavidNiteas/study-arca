"""storage-classes S2：`__temp__` 过期清理与 `sa temp clean`。"""

from __future__ import annotations

import json
import os
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest

from session_support import SessionWorkspaceTest

from study_arca import tempdirs
from study_arca.cli import main


def _age(path: Path, seconds: float = 2 * 86400) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def test_clean_expired_deletes_old_keeps_fresh(tmp_path):
    root = tmp_path / "__temp__"
    root.mkdir()
    old = root / "old.txt"
    old.write_text("old", encoding="utf-8")
    fresh = root / "fresh.txt"
    fresh.write_text("fresh", encoding="utf-8")
    nested = root / "old-dir"
    nested.mkdir()
    (nested / "child.txt").write_text("child", encoding="utf-8")

    _age(old)
    _age(nested / "child.txt")
    _age(nested)

    removed = tempdirs.clean_expired(root)

    assert not old.exists()
    assert not nested.exists()
    assert fresh.is_file()
    assert "old.txt" in removed
    assert "old-dir" in removed
    assert "fresh.txt" not in removed


def test_clean_expired_skips_symlink(tmp_path):
    root = tmp_path / "__temp__"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    link = root / "link.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")
    _age(outside)

    removed = tempdirs.clean_expired(root)

    assert outside.is_file()
    assert link.exists() or link.is_symlink()
    assert "link.txt" not in removed


def test_clean_project_temp_covers_root_and_nested_page_temp(tmp_path):
    project = tmp_path / "proj"
    (project / "sub").mkdir(parents=True)
    root_temp = project / "__temp__"
    root_temp.mkdir()
    sub_temp = project / "sub" / "__temp__"
    sub_temp.mkdir()
    a = root_temp / "a.txt"
    a.write_text("aaa", encoding="utf-8")
    b = sub_temp / "b.txt"
    b.write_text("bbb", encoding="utf-8")
    _age(a)
    _age(b)

    result = tempdirs.clean_project_temp(project, older_than=timedelta(days=1))

    assert result["errors"] == []
    assert set(result["removed"]) == {"__temp__/a.txt", "sub/__temp__/b.txt"}
    assert result["bytes"] == 6
    assert not a.exists() and not b.exists()


def test_is_cache_or_temp_path():
    assert tempdirs.is_cache_or_temp_path("a/__cache__/x")
    assert tempdirs.is_cache_or_temp_path("a/__TEMP__/x")
    assert not tempdirs.is_cache_or_temp_path("a/__files__/objects/x")


class TempCleanCliTests(SessionWorkspaceTest):
    def _run(self, *argv: str):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_temp_clean_reports_removed(self):
        root = self.project_root / "__temp__"
        root.mkdir(parents=True, exist_ok=True)
        old = root / "old.txt"
        old.write_text("old", encoding="utf-8")
        fresh = root / "fresh.txt"
        fresh.write_text("fresh", encoding="utf-8")
        _age(old)

        code, out, _ = self._run(
            "temp", "clean", str(self.project_root), "--older-than", "1", "--json"
        )

        payload = json.loads(out)
        assert code == 0
        assert payload["command"] == "temp clean"
        assert payload["removed"] == 1
        assert payload["paths"] == ["__temp__/old.txt"]
        assert payload["bytes"] == 3
        assert not old.exists() and fresh.is_file()
