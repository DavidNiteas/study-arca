"""项目级 git 版本链（version-chain 01 §2.1：版本 = 项目 git 的每一次 commit）。

git **强制启用、不可关闭**：`sa project new` / 迁移建项目都无条件走
:func:`ensure_project_git`；缺 git 可执行文件是**硬错误**（核心依赖，不降级）。

本模块只负责「把项目目录变成一个可提交的 git 仓库」这一层：

- `.gitignore`（增量合并）：忽略 `<page>/files/objects/`（任意深度）与 `.arca/tmp/`；
  **不**忽略 manifest / 卡 / 正文 / `record.json` / `.arca/large-text.json`；
- `.arca/hooks/` 目录 + `core.hooksPath=.arca/hooks`（hook 本体在 M2-B；目录为空/缺
  hook 时 git 会直接跳过，**不会让 commit 失败**）；
- 首次 `git init` + 基线提交（缺省身份时用 `-c user.name/email` 兜底，保证基线落地）。

M2-B/M4 可复用 :func:`ensure_project_git` 做「确保 git 化」。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from arca_wiki import fsops

GITIGNORE_NAME = ".gitignore"
HOOKS_REL = ".arca/hooks"
HOOKS_PATH_CONFIG = ".arca/hooks"
#: 受管忽略规则（顺序即追加顺序）。`**/` = 任意深度，覆盖每个 Page 的对象区。
GITIGNORE_RULES: tuple[str, ...] = (
    "**/files/objects/",
    ".arca/tmp/",
    # 报告派生件（可再生：预览 / 渲染中间物 / layout、plan 缓存 / HTML 渲染结果）。
    # 版本化交付物（docx/pptx/归档 zip）走 Page 对象区，不落这些目录。
    "**/files/report/*/plans/",
    "**/files/report/*/previews/",
    "**/files/report/*/artifacts/",
    "report/*/plans/",
    "report/*/previews/",
    "report/*/artifacts/",
)
_MANAGED_MARKER = "# --- study-arca 受管（版本链）---"
_FALLBACK_IDENTITY = ("-c", "user.name=study-arca", "-c", "user.email=study-arca@localhost")


class VersionControlError(RuntimeError):
    """git 不可用或初始化失败（核心依赖，不降级）。"""


def require_git() -> str:
    """返回 git 可执行路径；不存在即硬错误。"""

    executable = shutil.which("git")
    if not executable:
        raise VersionControlError(
            "未找到 git 可执行文件：版本链强制依赖 git（版本 = 项目的每一次 commit），"
            "请先安装 git 并确保 PATH 可见"
        )
    return executable


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and result.returncode != 0:
        raise VersionControlError(
            result.stderr.strip() or result.stdout.strip() or f"git 命令失败：{' '.join(args)}"
        )
    return result


def ensure_gitignore(project_root: Path | str) -> tuple[str, ...]:
    """增量合并项目 `.gitignore`：缺的受管规则追加、用户内容与顺序保留、幂等。

    返回本次追加的规则（空 = 已齐全，未写盘）。
    """

    root = Path(project_root)
    relative = GITIGNORE_NAME
    try:
        existing = fsops.read_guarded(str(root), relative).data
    except fsops.PathGuardError as exc:
        if exc.code != fsops.E_PATH_MISSING:
            raise VersionControlError(f"读取 {GITIGNORE_NAME} 失败（{exc.code}）") from exc
        payload = (
            "# --- study-arca 受管（版本链）---\n"
            "# blob 域不进 git：每个 Page 的 files/objects/ 任意深度\n"
            "**/files/objects/\n"
            "# 临时/派生目录\n"
            ".arca/tmp/\n"
            "# 报告派生件（预览 / 中间物 / plan·layout 缓存）；交付物走对象区\n"
            "**/files/report/*/plans/\n"
            "**/files/report/*/previews/\n"
            "**/files/report/*/artifacts/\n"
            "report/*/plans/\n"
            "report/*/previews/\n"
            "report/*/artifacts/\n"
        ).encode("utf-8")
        fsops.write_guarded(str(root), relative, payload)
        return GITIGNORE_RULES

    text = existing.decode("utf-8", errors="surrogateescape")
    present = {
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    missing = tuple(rule for rule in GITIGNORE_RULES if rule not in present)
    if not missing:
        return ()
    newline = "\r\n" if "\r\n" in text else "\n"
    block = [_MANAGED_MARKER, *missing]
    addition = newline.join(block) + newline
    if text and not text.endswith("\n"):
        addition = newline + addition
    fsops.write_guarded(
        str(root), relative, (text + addition).encode("utf-8", errors="surrogateescape")
    )
    return missing


def ensure_hooks(project_root: Path | str) -> None:
    """建 `.arca/hooks/` 目录并设置 `core.hooksPath`（hook 缺失不阻断 commit）。"""

    root = Path(project_root)
    hooks = root / HOOKS_REL
    hooks.mkdir(parents=True, exist_ok=True)
    keep = hooks / ".gitkeep"
    if not keep.exists():
        keep.write_text("", encoding="utf-8")
    _git(root, "config", "core.hooksPath", HOOKS_PATH_CONFIG)


def _commit(root: Path, message: str) -> None:
    """提交；缺省身份时用 `-c user.name/email` 兜底（保证基线一定落地）。"""

    result = _git(root, "commit", "-q", "-m", message, check=False)
    if result.returncode == 0:
        return
    import subprocess as _sp

    fallback = _sp.run(
        ["git", *_FALLBACK_IDENTITY, "-C", str(root), "commit", "-q", "-m", message],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if fallback.returncode != 0:
        raise VersionControlError(
            fallback.stderr.strip() or fallback.stdout.strip() or "git commit 失败（基线提交未完成）"
        )


def ensure_project_git(
    project_root: Path | str,
    *,
    message: str,
    commit_pending: bool = True,
) -> dict[str, Any]:
    """确保项目目录是 git 仓库：init（按需）+ `.gitignore` + hooksPath + 基线提交。

    幂等：已有 `.git` 不再 init；`core.hooksPath` 每次校正；`commit_pending=False` 时不提交
    未提交改动（M4 扫描场景可先只看 init 状态）。
    """

    require_git()
    root = Path(project_root)
    root.mkdir(parents=True, exist_ok=True)
    added = ensure_gitignore(root)

    initialized = not (root / ".git").exists()
    if initialized:
        _git(root, "init", "-q")
    ensure_hooks(root)

    _git(root, "add", "-A")
    committed = False
    status = _git(root, "status", "--porcelain").stdout.strip()
    if commit_pending and status:
        _commit(root, message)
        committed = True

    head = _git(root, "rev-parse", "HEAD", check=False)
    return {
        "initialized": initialized,
        "committed": committed,
        "commit": head.stdout.strip() if head.returncode == 0 else None,
        "hooks_path": HOOKS_PATH_CONFIG,
        "gitignore_added": list(added),
    }


__all__ = [
    "GITIGNORE_NAME",
    "GITIGNORE_RULES",
    "HOOKS_PATH_CONFIG",
    "HOOKS_REL",
    "VersionControlError",
    "ensure_gitignore",
    "ensure_hooks",
    "ensure_project_git",
    "require_git",
]
