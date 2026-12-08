"""SF-3：`SA_TEST_NO_HOOKS` 测试旁路的生效/失效两条用例。

旁路口径：只在 ``version_control._commit`` 里读取 `SA_TEST_NO_HOOKS=1`，对
``ensure_project_git`` 的提交加 `--no-verify`。这里用「必然被 pre-commit 拒绝的
二进制文件」作为判据：

- 不设变量（生产默认 / 失效）→ hook 真跑 → 提交被拒 → `VersionControlError`；
- 设变量（测试旁路生效）→ 跳过 hook → 基线提交成功。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from study_arca import version_control as VC


def _seed(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "__record__.json").write_text(
        json.dumps({"schema": "sa.project/1", "project_id": "p-20261130-demo"}),
        encoding="utf-8",
    )
    (root / "__page__.json").write_text('{"schema": "wiki-page/v1"}', encoding="utf-8")
    (root / "__index__.md").write_text("# 根页\n", encoding="utf-8")
    # 已知 blob 扩展名：pre-commit 必然拒绝（与内容无关）
    (root / "manual.pdf").write_bytes(b"%PDF-1.7 payload")
    return root


def test_test_no_hooks_bypass_is_effective(tmp_path, monkeypatch):
    monkeypatch.setenv(VC.TEST_NO_HOOKS_ENV, "1")
    root = _seed(tmp_path / "proj")

    report = VC.ensure_project_git(root, message="chore: init with bypass")

    assert report["committed"] is True
    assert report["commit"]
    assert (root / ".git").is_dir()


def test_test_no_hooks_bypass_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv(VC.TEST_NO_HOOKS_ENV, raising=False)
    root = _seed(tmp_path / "proj")

    with pytest.raises(VC.VersionControlError):
        VC.ensure_project_git(root, message="chore: init without bypass")
