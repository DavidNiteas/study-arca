"""项目级 git 版本链（version-chain 01 §2.1：版本 = 项目 git 的每一次 commit）。

git **强制启用、不可关闭**：`sa project new` / 迁移建项目都无条件走
:func:`ensure_project_git`；缺 git 可执行文件是**硬错误**（核心依赖，不降级）。

本模块只负责「把项目目录变成一个可提交的 git 仓库」这一层：

- `.gitignore`（增量合并）：忽略 `<page>/__files__/objects/`（任意深度）、`**/__cache__/`、
  `**/__temp__/`、`.arca/logs/`、报告派生目录，以及 **`.arca/hooks/_runner.json`**
  （本机解释器/安装记录，不进 git）；
  **不**忽略 manifest / 卡 / 正文 / `__record__.json` / `.arca/large-text.json` / `pre-commit`；
- `.arca/hooks/` 目录 + `core.hooksPath=.arca/hooks`：`pre-commit`（可版本化机制）进 git，
  `_runner.json`（本机事实）被忽略；存量误跟踪的 runner 在下次 ensure 时 `git rm --cached`；
- 首次 `git init` + 基线提交（缺省身份时用 `-c user.name/email` 兜底，保证基线落地）。

M2-B/M4 可复用 :func:`ensure_project_git` 做「确保 git 化」。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from arca_wiki import fsops
from arca_wiki.adapters.filesystem.layout import FILES_DIR

GITIGNORE_NAME = ".gitignore"
GITATTRIBUTES_NAME = ".gitattributes"
GITATTRIBUTES_RULE = "* -text"
HOOKS_REL = ".arca/hooks"
HOOKS_PATH_CONFIG = ".arca/hooks"
LOGS_REL = ".arca/logs"
RUNNER_NAME = "_runner.json"
RUNNER_REL = f"{HOOKS_REL}/{RUNNER_NAME}"
HOOK_NAME = "pre-commit"
RUNNER_SCHEMA = "sa.hook-runner/1"
RUNNER_MODULE = "study_arca.hooks.pre_commit"
#: 受管忽略规则（顺序即追加顺序）。`**/` = 任意深度，覆盖每个 Page 的对象区。
GITIGNORE_RULES: tuple[str, ...] = (
    "**/__files__/objects/",
    # 业务缓存与临时区：页面根、不进 git；无 manifest、不参与完整性
    "**/__cache__/",
    "**/__temp__/",
    # hook 跳过日志（本机事实，不进 git）
    ".arca/logs/",
    # hook 解释器/安装记录是**本机**事实，不进 git（pre-commit 脚本才进 git）
    ".arca/hooks/_runner.json",
    # 报告派生件（可再生：预览 / 渲染中间物 / layout、plan 缓存 / HTML 渲染结果）。
    # 版本化交付物（docx/pptx/归档 zip）走 Page 对象区，不落这些目录。
    "**/__files__/report/*/plans/",
    "**/__files__/report/*/previews/",
    "**/__files__/report/*/artifacts/",
    # 旧顶层 `report/<id>/…` 布局的派生件规则：layout-v2 之后 v1 项目只用
    # `__files__/report/`，但这两组行**保留**——删除会改变既有项目 `.gitignore`
    # 的增量合并结果（新项目少拿三条规则），属行为变化，故只注释不改。
    "report/*/plans/",
    "report/*/previews/",
    "report/*/artifacts/",
)
_MANAGED_MARKER = "# --- study-arca 受管（版本链）---"
_FALLBACK_IDENTITY = ("-c", "user.name=study-arca", "-c", "user.email=study-arca@localhost")


class VersionControlError(RuntimeError):
    """git 不可用或初始化失败（核心依赖，不降级）。"""


def is_objects_path(path: str | Path) -> bool:
    """路径是否落在 Page 对象区（`__files__/objects/` 任意深度）。

    大小写不敏感：Windows 文件系统不区分大小写，`git add -f Files/Objects/...`
    必须同样被判为对象区。hook 与 `sa verify` 共用本函数（不复制口径）。
    """

    parts = [part.casefold() for part in PurePosixPath(str(path).replace("\\", "/")).parts]
    return any(
        parts[index] == FILES_DIR and parts[index + 1] == "objects"
        for index in range(len(parts) - 1)
    )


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
            "# blob 域不进 git：每个 Page 的 __files__/objects/ 任意深度\n"
            "**/__files__/objects/\n"
            "# 业务缓存与临时区（页面根；无 manifest、不参与完整性）\n"
            "**/__cache__/\n"
            "**/__temp__/\n"
            "# hook 跳过日志（本机事实，不进 git）\n"
            ".arca/logs/\n"
            "# hook 解释器/安装记录（本机事实，不进 git）\n"
            ".arca/hooks/_runner.json\n"
            "# 报告派生件（预览 / 中间物 / plan·layout 缓存）；交付物走对象区\n"
            "**/__files__/report/*/plans/\n"
            "**/__files__/report/*/previews/\n"
            "**/__files__/report/*/artifacts/\n"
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


def ensure_gitattributes(project_root: Path | str) -> tuple[str, ...]:
    """增量确保项目 `.gitattributes` 含 `* -text`（禁止任何行尾/编码转换）。

    - 文件存在但缺规则 → 追加受管段，保留用户内容与顺序；
    - 已有规则 → 幂等 no-op（不写盘）；
    - 不覆盖用户已有规则（追加在最后，git 以后匹配者为准）。
    """

    root = Path(project_root)
    relative = GITATTRIBUTES_NAME
    try:
        existing = fsops.read_guarded(str(root), relative).data
    except fsops.PathGuardError as exc:
        if exc.code != fsops.E_PATH_MISSING:
            raise VersionControlError(
                f"读取 {GITATTRIBUTES_NAME} 失败（{exc.code}）"
            ) from exc
        payload = (
            "# --- study-arca 受管（版本链）---\n"
            "# 禁止行尾/编码转换：large-text 注册与 pre-commit 都按工作树字节校验\n"
            f"{GITATTRIBUTES_RULE}\n"
        ).encode("utf-8")
        fsops.write_guarded(str(root), relative, payload)
        return (GITATTRIBUTES_RULE,)

    text = existing.decode("utf-8", errors="surrogateescape")
    present = {
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    if GITATTRIBUTES_RULE in present:
        return ()
    newline = "\r\n" if "\r\n" in text else "\n"
    addition = newline.join([_MANAGED_MARKER, GITATTRIBUTES_RULE]) + newline
    if text and not text.endswith("\n"):
        addition = newline + addition
    fsops.write_guarded(
        str(root), relative, (text + addition).encode("utf-8", errors="surrogateescape")
    )
    return (GITATTRIBUTES_RULE,)


def _hook_script() -> str:
    """生成的 pre-commit sh 脚本（git-for-windows 用 sh 执行）。

    解释器从 `.arca/hooks/_runner.json` 读取（`sed` 提取单行 `"python"` 值）——
    这样安装记录的路径是唯一真相源；脚本本身不含机器路径，便于跨机器审阅。
    """

    return r"""#!/bin/sh
# study-arca managed pre-commit (M2-B) — 不要手改。
# 机制：从 _runner.json 取解释器，交给 `python -m study_arca.hooks.pre_commit`。
# 解释器/模块不可用 => fail-closed（拒绝提交并给修复指引）。
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)

if [ "${SA_SKIP_HOOKS:-}" = "1" ]; then
  mkdir -p "$ROOT/.arca/logs" 2>/dev/null || true
  printf '%s\tSA_SKIP_HOOKS=1\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$ROOT/.arca/logs/hook-skips.log" 2>/dev/null || true
  echo "[study-arca] pre-commit 已按 SA_SKIP_HOOKS=1 显式跳过（已写日志）" >&2
  exit 0
fi

RUNNER="$ROOT/.arca/hooks/_runner.json"
PY=$(sed -n 's/.*"python"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$RUNNER" 2>/dev/null | head -n 1)
PKG=$(sed -n 's/.*"pythonpath"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$RUNNER" 2>/dev/null | head -n 1)
if [ -n "$PKG" ]; then
  PYTHONPATH="$PKG"
  export PYTHONPATH
fi
# git/sh 是字节管道：强制 Python UTF-8 模式，避免 Windows 代码页把中文/符号转义
if [ -z "${PYTHONUTF8:-}" ]; then PYTHONUTF8=1; export PYTHONUTF8; fi
if [ -z "${PYTHONIOENCODING:-}" ]; then PYTHONIOENCODING=utf-8; export PYTHONIOENCODING; fi
if [ -z "$PY" ]; then
  echo "[study-arca] pre-commit: 未记录解释器（.arca/hooks/_runner.json 缺失/损坏）" >&2
  echo "修复：在项目根执行  sa verify --install-hooks ." >&2
  exit 1
fi
if [ ! -x "$PY" ]; then
  echo "[study-arca] pre-commit: 解释器不可用：$PY" >&2
  echo "修复：在项目根执行  sa verify --install-hooks ." >&2
  exit 1
fi
if ! "$PY" -c "import study_arca.hooks.pre_commit" >/dev/null 2>&1; then
  echo "[study-arca] pre-commit: 无法加载 study_arca（解释器 $PY）" >&2
  echo "修复：确认该解释器装有所述包，或运行  sa verify --install-hooks ." >&2
  exit 1
fi
exec "$PY" -m study_arca.hooks.pre_commit
"""


def _write_if_changed(path: Path, payload: bytes) -> bool:
    try:
        if path.read_bytes() == payload:
            return False
    except OSError:
        pass
    path.write_bytes(payload)
    return True


def ensure_hooks(project_root: Path | str) -> dict[str, Any]:
    """安装/刷新受管 hook：`.arca/hooks/{_runner.json,pre-commit,.gitkeep}` + hooksPath。

    - `_runner.json` 记录安装时解释器（唯一真相源）；幂等：解释器/模块不变则不重写
      （避免每次 `ensure_project_git` 都改文件、把仓库弄脏）。
    - `pre-commit` 是生成物，内容固定；不存在或不同才写。
    - hook 进入 git（由 `ensure_project_git` 的 `git add -A` 收录）。
    """

    root = Path(project_root)
    hooks = root / HOOKS_REL
    hooks.mkdir(parents=True, exist_ok=True)
    keep = hooks / ".gitkeep"
    if not keep.exists():
        keep.write_text("", encoding="utf-8")

    interpreter = (sys.executable or shutil.which("python") or "").replace("\\", "/")
    if not interpreter:
        raise VersionControlError(
            "无法确定 Python 解释器路径（sys.executable 为空）；hook 无法安装"
        )
    package_root = str(Path(__file__).resolve().parents[1]).replace("\\", "/")
    runner_path = hooks / RUNNER_NAME
    installed_at = None
    try:
        existing = json.loads(runner_path.read_text(encoding="utf-8"))
        if (
            isinstance(existing, dict)
            and existing.get("schema") == RUNNER_SCHEMA
            and existing.get("module") == RUNNER_MODULE
            and existing.get("python") == interpreter
            and existing.get("pythonpath") == package_root
        ):
            installed_at = existing.get("installed_at")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        installed_at = None
    runner = {
        "schema": RUNNER_SCHEMA,
        "module": RUNNER_MODULE,
        "python": interpreter,
        # src 布局下未安装到 site-packages 时，hook 需要把包父目录加进 PYTHONPATH
        "pythonpath": package_root,
        "installed_at": installed_at
        or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    runner_payload = (
        json.dumps(runner, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    runner_written = _write_if_changed(runner_path, runner_payload)

    hook_path = hooks / HOOK_NAME
    hook_written = _write_if_changed(hook_path, _hook_script().encode("utf-8"))
    try:
        os.chmod(hook_path, 0o755)
    except OSError:
        pass

    if (root / ".git").exists():
        _git(root, "config", "core.hooksPath", HOOKS_PATH_CONFIG)
    return {
        "hooks_path": HOOKS_PATH_CONFIG,
        "runner": str(runner_path),
        "interpreter": interpreter,
        "runner_written": runner_written,
        "hook_written": hook_written,
    }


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
    """确保项目目录是 git 仓库：init（按需）+ `.gitignore` + `.gitattributes` + hooksPath + 基线提交。

    幂等：已有 `.git` 不再 init；`core.hooksPath` / 本地 `core.autocrlf=false` 每次校正；
    `.gitattributes` 增量合并 `* -text`；`commit_pending=False` 时不提交未提交改动。
    """

    require_git()
    root = Path(project_root)
    root.mkdir(parents=True, exist_ok=True)
    added = ensure_gitignore(root)

    initialized = not (root / ".git").exists()
    if initialized:
        _git(root, "init", "-q")
    # 禁止行尾/编码转换：large-text 注册按工作树字节，hook 按 staged 字节；
    # 二者必须一致（否则 Windows autocrlf 会把 CRLF 归一成 LF，误拒已注册大文本）。
    attributes_added = ensure_gitattributes(root)
    _git(root, "config", "--local", "core.autocrlf", "false")
    ensure_hooks(root)
    # `_runner.json` 是本机安装事实：曾误入过索引的存量项目，下次 ensure 时从索引移除
    # （工作区文件保留；`.gitignore` 已覆盖，`git add -A` 不会再收）。
    tracked_runner = _git(
        root, "ls-files", "--error-unmatch", RUNNER_REL, check=False
    )
    if tracked_runner.returncode == 0:
        _git(root, "rm", "--cached", "--ignore-unmatch", RUNNER_REL, check=False)

    _git(root, "add", "-A")
    # hook 在 Windows 上不必可执行（git-for-windows 用 sh 执行），但 Linux 检出需要
    # 可执行位才能触发；显式在索引上标 +x，跨平台都可靠。
    hook_rel = f"{HOOKS_REL}/{HOOK_NAME}"
    if (root / HOOKS_REL / HOOK_NAME).is_file():
        _git(root, "update-index", "--add", "--chmod=+x", hook_rel, check=False)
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
        "gitattributes_added": list(attributes_added),
    }


__all__ = [
    "GITATTRIBUTES_NAME",
    "GITATTRIBUTES_RULE",
    "GITIGNORE_NAME",
    "GITIGNORE_RULES",
    "HOOKS_PATH_CONFIG",
    "HOOKS_REL",
    "HOOK_NAME",
    "RUNNER_NAME",
    "VersionControlError",
    "ensure_gitattributes",
    "ensure_gitignore",
    "ensure_hooks",
    "ensure_project_git",
    "is_objects_path",
    "require_git",
]
