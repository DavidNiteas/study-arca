"""`sa project ensure`：把存量项目的**受管配置**对齐到当前模板（幂等、不 commit）。

只碰受管内容：

- `__record__.json`：缺 `blob_transport` → 补 `local`（已有值一律不动，含 `lfs-*`）；
- `.gitattributes`：确保受管说明行与 `* -text`；`lfs-*` 模式确保对象区 LFS 规则；
- `.gitignore`：迁到当前受管规则集，移除 layout-v2 之前的旧受管规则（用户行/注释保留；
  用户注释逐字等于受管说明时会被当受管行回收）；
- `.arca/hooks`：确保 `pre-commit` / `_runner.json` 就位与 `core.hooksPath` 正确；
  `lfs-*` 模式确保 `.git/info/exclude` 的 git-lfs 转发 hook 规则。

业务内容、commit 历史、对象布局、传输模式**都不动**；不 stage、不 commit。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import blob_transport, refs, version_control as vc

#: 回执里 `changed[]` 使用的受管文件标签（`.git/info/exclude` 是本机文件）。
_EXCLUDE_LABEL = ".git/info/exclude"


def _managed_paths(root: Path) -> dict[str, Path]:
    """参与 `changed[]` 判定的受管文件（标签 → 实际路径）。"""

    return {
        refs.PROJECT_RECORD_NAME: root / refs.PROJECT_RECORD_NAME,
        vc.GITATTRIBUTES_NAME: root / vc.GITATTRIBUTES_NAME,
        vc.GITIGNORE_NAME: root / vc.GITIGNORE_NAME,
        f"{vc.HOOKS_REL}/{vc.HOOK_NAME}": root / vc.HOOKS_REL / vc.HOOK_NAME,
        vc.RUNNER_REL: root / vc.RUNNER_REL,
        f"{vc.HOOKS_REL}/.gitkeep": root / vc.HOOKS_REL / ".gitkeep",
        _EXCLUDE_LABEL: vc.local_exclude_path(root),
    }


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def ensure(project: Any = None) -> dict[str, Any]:
    """执行受管文件对齐，返回回执。

    边界：`.gitignore` 的用户注释若**逐字等于受管说明**，会被当作受管行回收（无法与
    模板行区分）；其余用户行/注释保留。

    `project` 可以是 `ProjectRef`、项目目录/ID，或 `None`（自 cwd 向上发现）。
    失败（非 git 仓库 / 缺 git / 记录不可读）抛 :class:`version_control.VersionControlError`
    或 :class:`refs.RefError`，由 CLI 转成非零退出。
    """

    ref = project if isinstance(project, refs.ProjectRef) else refs.resolve_project(project)
    root = ref.root
    vc.require_git()
    if not (root / refs.PROJECT_RECORD_NAME).is_file():
        raise vc.VersionControlError(f"不是 v1 项目（缺少 {refs.PROJECT_RECORD_NAME}）：{root}")
    if not vc.is_git_repository(root):
        raise vc.VersionControlError(f"项目不是 git 仓库：{root}")

    before = {label: _read_bytes(path) for label, path in _managed_paths(root).items()}

    mode = blob_transport.read_mode(root)
    lfs_rule = vc.GITATTRIBUTES_LFS_RULE if mode in blob_transport.LFS_MODES else None

    blob_transport.ensure_mode_field(root, mode=blob_transport.DEFAULT_MODE)
    removed_rules, added_rules = vc.migrate_gitignore(root)
    vc.ensure_gitattributes_managed(root, lfs_rule=lfs_rule)
    hooks = vc.ensure_hooks(root)

    after = {label: _read_bytes(path) for label, path in _managed_paths(root).items()}
    changed = [label for label in before if before[label] != after[label]]
    hooks["excludes_written"] = before[_EXCLUDE_LABEL] != after[_EXCLUDE_LABEL]

    return {
        "status": "ok" if not changed else "changed",
        "project": ref.project_id,
        "project_root": str(root),
        "mode": blob_transport.read_mode(root),
        "changed": changed,
        "removed_rules": removed_rules,
        "added_rules": list(added_rules),
        "hooks": hooks,
    }


def report_lines(receipt: dict[str, Any]) -> list[str]:
    """`sa project ensure` 的人读摘要（写 stderr，不影响 stdout 的 JSON）。"""

    lines = [
        f"== project ensure · {receipt['status']} · {receipt['project']}"
        f"（mode {receipt['mode']}） ==",
    ]
    changed = receipt.get("changed") or []
    if changed:
        lines.append("  已对齐：" + "、".join(changed))
    else:
        lines.append("  已对齐（无改动）")
    if receipt.get("removed_rules"):
        lines.append("  移除旧规则：" + "、".join(receipt["removed_rules"]))
    if receipt.get("added_rules"):
        lines.append("  补入规则：" + "、".join(receipt["added_rules"]))
    hooks = receipt.get("hooks") or {}
    if hooks.get("hooks_path"):
        lines.append(f"  hooksPath = {hooks['hooks_path']}")
    if hooks.get("excludes_written"):
        lines.append("  已写入 .git/info/exclude（git-lfs 转发 hook）")
    return lines


__all__ = ["ensure", "report_lines"]
