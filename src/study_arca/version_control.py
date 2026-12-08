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
from typing import Any, Mapping

from arca_wiki import fsops
from arca_wiki.adapters.filesystem.layout import FILES_DIR

GITIGNORE_NAME = ".gitignore"
GITATTRIBUTES_NAME = ".gitattributes"
GITATTRIBUTES_RULE = "* -text"
#: `lfs-swap` / `lfs-dedup` 模式下的对象区属性：交给 git-lfs 传输（工作树仍是真实字节）
GITATTRIBUTES_LFS_RULE = "**/__files__/objects/** filter=lfs diff=lfs merge=lfs -text"
HOOKS_REL = ".arca/hooks"
HOOKS_PATH_CONFIG = ".arca/hooks"
LOGS_REL = ".arca/logs"
RUNNER_NAME = "_runner.json"
RUNNER_REL = f"{HOOKS_REL}/{RUNNER_NAME}"
HOOK_NAME = "pre-commit"
RUNNER_SCHEMA = "sa.hook-runner/1"
RUNNER_MODULE = "study_arca.hooks.pre_commit"
#: **测试进程专用**旁路：只由测试夹具设置（产品测试 conftest），值为 "1" 时
#: `ensure_project_git` 的提交走 `git commit --no-verify`，省掉每次建项目都要拉起
#: sh + Python hook 子进程（实测 new_project 1.6s → 0.8s）。生产路径不读该变量
#: （用户环境不设置它，行为与之前完全一致）；hook 本身仍由 test_hook 等用例单独验证。
TEST_NO_HOOKS_ENV = "SA_TEST_NO_HOOKS"
#: 对象区受管忽略规则（`local` 模式忽略；LFS 模式下由 `remove_gitignore_rule` 移出）。
GITIGNORE_OBJECTS_RULE = "**/__files__/objects/"
#: git-lfs 自带的转发 hook（`lfs-swap`/`lfs-dedup` 下会被装进 core.hooksPath）：
#: 机器产物、不是项目内容。它们写进 **`.git/info/exclude`**（本机、不入库）——
#: 既保持 `.gitignore`（版本化）的规则集合不变，也不影响 `local ⇄ lfs-swap` 的
#: 字节级往返。
LFS_HOOK_EXCLUDES: tuple[str, ...] = (
    ".arca/hooks/post-checkout",
    ".arca/hooks/post-commit",
    ".arca/hooks/post-merge",
    ".arca/hooks/pre-push",
)
#: 受管忽略规则（顺序即追加顺序）。`**/` = 任意深度，覆盖每个 Page 的对象区。
GITIGNORE_RULES: tuple[str, ...] = (
    GITIGNORE_OBJECTS_RULE,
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
#: layout-v2 之前（`files/` 时代）的受管规则：`sa project ensure` 迁移时移除，
#: 避免存量项目长期保留已失效的忽略口径。`report/*/plans/` 等仍是**现行**受管
#: 规则（在 `GITIGNORE_RULES` 里），不能当旧规则删掉。
LEGACY_GITIGNORE_RULES: tuple[str, ...] = (
    "**/files/objects/",
    ".arca/tmp/",
    "**/files/report/*/plans/",
    "**/files/report/*/previews/",
    "**/files/report/*/artifacts/",
)
#: 旧模板里紧跟旧规则上方的说明行（只回收精确匹配的这几条；用户注释一律不动）。
_LEGACY_GITIGNORE_COMMENTS: dict[str, str] = {
    "**/files/objects/": "# blob 域不进 git：每个 Page 的 files/objects/ 任意深度",
    ".arca/tmp/": "# 临时/派生目录",
    "**/files/report/*/plans/": "# 报告派生件（预览 / 中间物 / plan·layout 缓存）；交付物走对象区",
}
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


def _read_optional_text(root: Path, relative: str) -> str | None:
    """读受管文本文件；不存在返回 `None`，其它读取失败硬错。"""

    try:
        data = fsops.read_guarded(str(root), relative).data
    except fsops.PathGuardError as exc:
        if exc.code != fsops.E_PATH_MISSING:
            raise VersionControlError(f"读取 {relative} 失败（{exc.code}）") from exc
        return None
    return data.decode("utf-8", errors="surrogateescape")


def _write_text(root: Path, relative: str, text: str) -> None:
    fsops.write_guarded(
        str(root), relative, text.encode("utf-8", errors="surrogateescape")
    )


def _active_rules(text: str) -> set[str]:
    """生效行集合（去注释、去空行、去行尾空白）。"""

    return {
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def _append_rules(
    root: Path,
    relative: str,
    rules: tuple[str, ...],
    *,
    comments: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """把缺的规则行追加到受管段尾（保留用户内容与顺序、沿用原行尾风格、幂等）。

    `comments` 只用于**首次创建文件**：给每条规则前加一行受管说明（如
    `.gitattributes` 的 `# 禁止行尾/编码转换…`）；对已有文件追加时不写说明行
    （与历史行为一致，也保证往返字节稳定）。
    返回本次追加的规则（空 = 已齐全，未写盘）。
    """

    text = _read_optional_text(root, relative)
    if text is None:
        lines = [_MANAGED_MARKER]
        for rule in rules:
            comment = (comments or {}).get(rule)
            if comment:
                lines.append(comment)
            lines.append(rule)
        _write_text(root, relative, "\n".join(lines) + "\n")
        return rules
    present = _active_rules(text)
    missing = tuple(rule for rule in rules if rule not in present)
    if not missing:
        return ()
    newline = "\r\n" if "\r\n" in text else "\n"
    addition = newline.join([_MANAGED_MARKER, *missing]) + newline
    if text and not text.endswith("\n"):
        addition = newline + addition
    _write_text(root, relative, text + addition)
    return missing


def _section_heads(lines: list[str]) -> list[int]:
    return [index for index, line in enumerate(lines) if line.strip() == _MANAGED_MARKER]


def _managed_comment_texts() -> frozenset[str]:
    """受管段头/说明行的精确文本（只回收这些，用户注释一律当用户行）。"""

    values: set[str] = set()
    for mapping in (_GITIGNORE_COMMENTS, _GITATTRIBUTES_COMMENTS):
        values.update(text for text in mapping.values() if text)
    return frozenset(values)


def _prune_empty_sections(lines: list[str]) -> list[str]:
    """删掉「已无生效规则、且只剩受管注释」的受管段：marker + 受管注释行。

    受管段 = 一个 `_MANAGED_MARKER` 到下一个 marker（或文件尾）之间的行。规则删光后
    留下空 marker 会让多次往返不断累积段头（B2 初审 P2-3），所以整段回收；但段内若
    还有**无法识别的注释**（用户自己写的），视为段非空、整段保留（复审 P2-1）。
    段内空行保留；用户行一律不动。
    """

    heads = _section_heads(lines)
    if not heads:
        return lines
    managed = _managed_comment_texts()
    drop: set[int] = set()
    for position, head in enumerate(heads):
        end = heads[position + 1] if position + 1 < len(heads) else len(lines)
        section = lines[head + 1 : end]
        if any(
            line.strip() and not line.lstrip().startswith("#") for line in section
        ):
            continue  # 还有生效规则
        comments = [line.strip() for line in section if line.strip()]
        if any(text not in managed for text in comments):
            continue  # 有用户注释 → 不是空受管段
        drop.add(head)
        for offset, line in enumerate(section, start=head + 1):
            if line.lstrip().startswith("#"):
                drop.add(offset)
    if not drop:
        return lines
    return [line for index, line in enumerate(lines) if index not in drop]


def _remove_rule(
    root: Path,
    relative: str,
    rule: str,
    *,
    comment: str | None = None,
) -> bool:
    """移除**精确匹配**的生效规则行（注释行与其它用户行一律保留）。

    `comment` 给出时，同时移除紧贴该规则行上方的同一行说明（受管注释随规则一起走）。
    规则删掉后若其所在受管段已无任何生效规则，连该段 marker/段内注释一并回收
    （否则反复切换会累积 marker，B2 初审 P2-3）。
    返回是否真的改写了文件（幂等：没有该行 → False）。
    """

    text = _read_optional_text(root, relative)
    if text is None:
        return False
    lines = text.splitlines(keepends=True)
    drop: set[int] = set()
    for index, line in enumerate(lines):
        if line.strip() == rule and not line.lstrip().startswith("#"):
            drop.add(index)
            if comment and index and lines[index - 1].strip() == comment:
                drop.add(index - 1)
    if not drop:
        return False
    kept = [line for index, line in enumerate(lines) if index not in drop]
    kept = _prune_empty_sections(kept)
    _write_text(root, relative, "".join(kept))
    return True


def ensure_gitattributes_rule(
    project_root: Path | str,
    rule: str,
    *,
    comment: str | None = None,
) -> bool:
    """增量确保 `.gitattributes` 含某条规则（幂等）。返回是否写盘。"""

    return bool(
        _append_rules(
            Path(project_root),
            GITATTRIBUTES_NAME,
            (rule,),
            comments={rule: comment} if comment else None,
        )
    )


def remove_gitattributes_rule(project_root: Path | str, rule: str) -> bool:
    """移除 `.gitattributes` 中的某条受管规则（保留用户行）。返回是否写盘。"""

    return _remove_rule(Path(project_root), GITATTRIBUTES_NAME, rule)


def ensure_gitignore_rule(project_root: Path | str, rule: str) -> bool:
    """增量确保 `.gitignore` 含某条规则（幂等）。返回是否写盘。"""

    return bool(_append_rules(Path(project_root), GITIGNORE_NAME, (rule,)))


def ensure_gitignore_rules(project_root: Path | str, rules: tuple[str, ...]) -> tuple[str, ...]:
    """增量确保 `.gitignore` 含一组规则（幂等）。返回本次追加的规则。"""

    return _append_rules(Path(project_root), GITIGNORE_NAME, rules)


def remove_gitignore_rule(project_root: Path | str, rule: str) -> bool:
    """移除 `.gitignore` 中的某条受管规则（保留用户行，受管说明随规则一并移除）。"""

    return _remove_rule(
        Path(project_root), GITIGNORE_NAME, rule, comment=_GITIGNORE_COMMENTS.get(rule) or None
    )


def restore_gitignore_rule(
    project_root: Path | str, rule: str, *, comment: str | None = None
) -> bool:
    """把规则（连同受管说明）插回**第一个受管段**的段首；幂等。

    用途：`lfs-swap → local` 恢复对象区忽略规则。插回段首（而不是追加到文件尾）
    才能让 `local ⇄ lfs-swap` 往返后 `.gitignore` 字节与初始**完全一致**
    （B2 初审 P2-3）。文件没有受管段时退回普通追加。
    返回是否写盘。
    """

    root = Path(project_root)
    text = _read_optional_text(root, GITIGNORE_NAME)
    if text is None:
        return bool(_append_rules(root, GITIGNORE_NAME, (rule,)))
    if rule in _active_rules(text):
        return False
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    note = comment if comment is not None else (_GITIGNORE_COMMENTS.get(rule) or None)
    block: list[str] = []
    if note and note not in {line.strip() for line in lines}:
        block.append(note + newline)
    block.append(rule + newline)
    heads = _section_heads(lines)
    if not heads:
        return bool(_append_rules(root, GITIGNORE_NAME, (rule,)))
    at = heads[0] + 1
    lines[at:at] = block
    _write_text(root, GITIGNORE_NAME, "".join(lines))
    return True


# ---------------------------------------------------------------------------
# 本机排除（`.git/info/exclude`）：git-lfs 的转发 hook 等机器产物
# ---------------------------------------------------------------------------


def _git_path(root: Path, relative: str) -> Path | None:
    """`git rev-parse --git-path <relative>`（worktree 下也能拿到正确路径）。"""

    result = _git(root, "rev-parse", "--git-path", relative, check=False)
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else root / path


def _local_exclude_path(root: Path) -> Path:
    return _git_path(root, "info/exclude") or (root / ".git" / "info" / "exclude")


def local_exclude_path(project_root: Path | str) -> Path:
    """项目的本机排除文件路径（`.git/info/exclude`；worktree 下由 git 解析）。"""

    return _local_exclude_path(Path(project_root))


def ensure_local_excludes(project_root: Path | str, rules: tuple[str, ...]) -> bool:
    """增量把规则写进 `.git/info/exclude`（本机、不入库；幂等）。返回是否写盘。"""

    root = Path(project_root)
    path = _local_exclude_path(root)
    try:
        text = path.read_text(encoding="utf-8", errors="surrogateescape") if path.is_file() else None
    except OSError as exc:
        raise VersionControlError(f"读取本机排除文件失败：{path}（{exc}）") from exc
    if text is None:
        payload = "\n".join(
            [f"{_MANAGED_MARKER}（git-lfs hook）", *rules]
        ) + "\n"
    else:
        present = _active_rules(text)
        missing = tuple(rule for rule in rules if rule not in present)
        if not missing:
            return False
        newline = "\r\n" if "\r\n" in text else "\n"
        addition = newline.join([f"{_MANAGED_MARKER}（git-lfs hook）", *missing]) + newline
        if text and not text.endswith("\n"):
            addition = newline + addition
        payload = text + addition
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8", errors="surrogateescape")
    except OSError as exc:
        raise VersionControlError(f"写入本机排除文件失败：{path}（{exc}）") from exc
    return True


def is_git_repository(project_root: Path | str) -> bool:
    """是否是 git 仓库（`git rev-parse --git-dir`；worktree 的 `.git` 是文件也成立）。"""

    result = _git(Path(project_root), "rev-parse", "--git-dir", check=False)
    return result.returncode == 0


def _ensure_lfs_excludes(root: Path) -> bool:
    """LFS 模式自愈：把 git-lfs 转发 hook 写进本机 `.git/info/exclude`。

    其它模式 / 非 git 仓库 / 缺 git 时 no-op（返回 False），由调用方忽略返回值。
    """

    from . import blob_transport

    if _blob_transport_mode(root) not in blob_transport.LFS_MODES:
        return False
    if not shutil.which("git") or not is_git_repository(root):
        return False
    return ensure_local_excludes(root, LFS_HOOK_EXCLUDES)


def _blob_transport_mode(root: Path) -> str:
    """best-effort 读项目 `blob_transport`；记录缺失/不可读 → `local`。

    只给「该不该忽略对象区」这类结构决策用；`sa blob` 命令本身用
    :func:`study_arca.blob_transport.read_mode`（未知值 fail-closed）。
    """

    from . import blob_transport

    try:
        return blob_transport.read_mode(root)
    except Exception:  # noqa: BLE001 - 无记录/记录损坏：保守按 local（对象区不进 git）
        return blob_transport.DEFAULT_MODE


def _required_gitignore_rules(root: Path) -> tuple[str, ...]:
    """`local` 模式忽略对象区；LFS 模式（swap/dedup）**不**忽略（指针要进 git）。"""

    from . import blob_transport

    if _blob_transport_mode(root) == blob_transport.TRANSPORT_LOCAL:
        return GITIGNORE_RULES
    return tuple(rule for rule in GITIGNORE_RULES if rule != GITIGNORE_OBJECTS_RULE)


#: 首建 `.gitignore` 时每条规则前的说明行（仅为可读性；空串 = 不写注释）
_GITIGNORE_COMMENTS: dict[str, str] = {
    GITIGNORE_OBJECTS_RULE: "# blob 域不进 git：每个 Page 的 __files__/objects/ 任意深度",
    "**/__cache__/": "# 业务缓存与临时区（页面根；无 manifest、不参与完整性）",
    "**/__temp__/": "",
    ".arca/logs/": "# hook 跳过日志（本机事实，不进 git）",
    ".arca/hooks/_runner.json": "# hook 解释器/安装记录（本机事实，不进 git）",
    "**/__files__/report/*/plans/": "# 报告派生件（预览 / 中间物 / plan·layout 缓存）；交付物走对象区",
    "**/__files__/report/*/previews/": "",
    "**/__files__/report/*/artifacts/": "",
    "report/*/plans/": "",
    "report/*/previews/": "",
    "report/*/artifacts/": "",
}

#: 首建 `.gitattributes` 时 `* -text` 前的受管说明（B1 文案，勿丢）
_GITATTRIBUTES_COMMENTS: dict[str, str] = {
    GITATTRIBUTES_RULE: "# 禁止行尾/编码转换：large-text 注册与 pre-commit 都按工作树字节校验",
}


def _initial_gitignore(rules: tuple[str, ...]) -> str:
    lines = [_MANAGED_MARKER]
    for rule in rules:
        comment = _GITIGNORE_COMMENTS.get(rule) or ""
        if comment:
            lines.append(comment)
        lines.append(rule)
    return "\n".join(lines) + "\n"


def ensure_gitignore(project_root: Path | str) -> tuple[str, ...]:
    """增量合并项目 `.gitignore`：缺的受管规则追加、用户内容与顺序保留、幂等。

    `blob_transport` 为 `lfs-swap` / `lfs-dedup` 时**不**把
    `**/__files__/objects/` 列为必需规则（对象指针要进 git）；`local` 模式照旧。
    返回本次追加的规则（空 = 已齐全，未写盘）。
    """

    root = Path(project_root)
    required = _required_gitignore_rules(root)
    text = _read_optional_text(root, GITIGNORE_NAME)
    if text is None:
        _write_text(root, GITIGNORE_NAME, _initial_gitignore(required))
        return required
    present = _active_rules(text)
    missing = tuple(rule for rule in required if rule not in present)
    if not missing:
        return ()
    newline = "\r\n" if "\r\n" in text else "\n"
    block = [_MANAGED_MARKER, *missing]
    addition = newline.join(block) + newline
    if text and not text.endswith("\n"):
        addition = newline + addition
    _write_text(root, GITIGNORE_NAME, text + addition)
    return missing


def ensure_gitattributes(project_root: Path | str) -> tuple[str, ...]:
    """增量确保项目 `.gitattributes` 含 `* -text`（禁止任何行尾/编码转换）。

    - 文件存在但缺规则 → 追加受管段，保留用户内容与顺序；
    - 已有规则 → 幂等 no-op（不写盘）；
    - 不覆盖用户已有规则（追加在最后，git 以后匹配者为准）。
    """

    if ensure_gitattributes_rule(
        project_root,
        GITATTRIBUTES_RULE,
        comment=_GITATTRIBUTES_COMMENTS.get(GITATTRIBUTES_RULE),
    ):
        return (GITATTRIBUTES_RULE,)
    return ()


def _ensure_managed_comment(
    root: Path,
    relative: str,
    comment: str,
    *,
    before_rule: str | None = None,
) -> bool:
    """确保文件含某条受管说明行（精确文本；已有则不写盘）。返回是否写盘。

    只用于**存量文件**：`_append_rules` 的 `comments` 仅在新文件创建时写说明，
    而旧项目可能已有规则但缺说明（说明行是后加的），需要单独补。

    优先**并入既有位置**，避免每次 `blob switch` 往返后都多出一个受管段头：
    给了 `before_rule` 时插在首条该规则行正上方；否则插在第一个受管段头之后；
    两者都不存在才在文件尾新开一个受管段。不拨动任何用户行。
    """

    text = _read_optional_text(root, relative)
    if text is None:
        _write_text(root, relative, f"{_MANAGED_MARKER}\n{comment}\n")
        return True
    if comment in {line.strip() for line in text.splitlines()}:
        return False
    lines = text.splitlines(keepends=True)
    eol = "\r\n" if "\r" in text else "\n"
    note = comment + eol
    if before_rule:
        for index, line in enumerate(lines):
            if line.strip() == before_rule and not line.lstrip().startswith("#"):
                lines.insert(index, note)
                _write_text(root, relative, "".join(lines))
                return True
    heads = _section_heads(lines)
    if heads:
        lines.insert(heads[0] + 1, note)
        _write_text(root, relative, "".join(lines))
        return True
    newline = "\r\n" if "\r" in text else "\n"
    addition = newline.join([_MANAGED_MARKER, comment]) + newline
    if text and not text.endswith("\n"):
        addition = newline + addition
    _write_text(root, relative, text + addition)
    return True


def ensure_gitattributes_managed(
    project_root: Path | str,
    *,
    lfs_rule: str | None = None,
) -> bool:
    """把 `.gitattributes` 对齐到当前受管集：`* -text` + 受管说明行（+ 可选 LFS 规则）。

    幂等：三者齐备时返回 False 且不写盘。`lfs_rule` 由调用方按传输模式给出
    （`lfs-*` 模式传 :data:`GITATTRIBUTES_LFS_RULE`；`local` 传 `None`）。
    """

    root = Path(project_root)
    changed = bool(ensure_gitattributes(root))
    changed = _ensure_managed_comment(
        root,
        GITATTRIBUTES_NAME,
        _GITATTRIBUTES_COMMENTS[GITATTRIBUTES_RULE],
        before_rule=GITATTRIBUTES_RULE,
    ) or changed
    if lfs_rule:
        changed = ensure_gitattributes_rule(root, lfs_rule) or changed
    return changed


def migrate_gitignore(project_root: Path | str) -> tuple[list[str], tuple[str, ...]]:
    """把 `.gitignore` 迁移到当前受管规则集。

    先移除 layout-v2 之前的旧受管规则（连同其受管说明），再补齐当前缺的规则；
    用户行/用户注释一律保留（只删精确匹配的旧规则行）。返回 `(removed, added)`。
    """

    root = Path(project_root)
    removed: list[str] = []
    for rule in LEGACY_GITIGNORE_RULES:
        if _remove_rule(
            root,
            GITIGNORE_NAME,
            rule,
            comment=_LEGACY_GITIGNORE_COMMENTS.get(rule) or None,
        ):
            removed.append(rule)
    added = ensure_gitignore(root)
    return removed, added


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
    # 自愈：clone 来的 lfs-swap 项目本地配置不带 hooksPath，ensure 装上 git-lfs 转发
    # hook 后必须同时把它们放回本机忽略（`.git/info/exclude`），否则会被 `git add -A` 收进仓
    _ensure_lfs_excludes(root)
    return {
        "hooks_path": HOOKS_PATH_CONFIG,
        "runner": str(runner_path),
        "interpreter": interpreter,
        "runner_written": runner_written,
        "hook_written": hook_written,
    }


def _commit(root: Path, message: str) -> None:
    """提交；缺省身份时用 `-c user.name/email` 兜底（保证基线一定落地）。

    测试旁路（``SA_TEST_NO_HOOKS=1``，只由测试 conftest 设置）：走 ``--no-verify``
    跳过 pre-commit 子进程；生产环境不设该变量，行为不变（hook 照常执行）。
    """

    hooks_bypassed = (os.environ.get(TEST_NO_HOOKS_ENV) or "").strip() == "1"
    commit_args = ["commit", "-q", "-m", message]
    if hooks_bypassed:
        commit_args.insert(1, "--no-verify")
    result = _git(root, *commit_args, check=False)
    if result.returncode == 0:
        return
    import subprocess as _sp

    fallback = _sp.run(
        ["git", *_FALLBACK_IDENTITY, "-C", str(root), *commit_args],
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
    # LFS 模式：对象区属性必须存在，否则 `git add -A` 会把真实字节收进索引（hook 会拒）
    if _blob_transport_mode(root) != "local":
        ensure_gitattributes_rule(root, GITATTRIBUTES_LFS_RULE)
    _git(root, "config", "--local", "core.autocrlf", "false")
    ensure_hooks(root)
    # 显式再走一次自愈（ensure_hooks 内已调用；幂等，保证 `git add -A` 前 exclude 已就位）
    _ensure_lfs_excludes(root)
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
    "GITATTRIBUTES_LFS_RULE",
    "GITATTRIBUTES_NAME",
    "GITATTRIBUTES_RULE",
    "GITIGNORE_NAME",
    "GITIGNORE_OBJECTS_RULE",
    "GITIGNORE_RULES",
    "HOOKS_PATH_CONFIG",
    "HOOKS_REL",
    "HOOK_NAME",
    "LEGACY_GITIGNORE_RULES",
    "LFS_HOOK_EXCLUDES",
    "RUNNER_NAME",
    "TEST_NO_HOOKS_ENV",
    "VersionControlError",
    "ensure_gitattributes",
    "ensure_gitattributes_managed",
    "ensure_gitattributes_rule",
    "ensure_gitignore",
    "ensure_gitignore_rule",
    "ensure_gitignore_rules",
    "ensure_hooks",
    "ensure_local_excludes",
    "ensure_project_git",
    "is_git_repository",
    "is_objects_path",
    "local_exclude_path",
    "migrate_gitignore",
    "remove_gitattributes_rule",
    "remove_gitignore_rule",
    "require_git",
    "restore_gitignore_rule",
]
