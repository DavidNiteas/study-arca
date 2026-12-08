"""blob 分发模式开关 + `local ⇄ lfs-swap` 迁移（blob-transport B2）。

**模式**（`__record__.json` 的顶层字段 `blob_transport`，项目级）：

============= ==========================================================================
`local`       现状：对象区 gitignored；分发靠带外拷贝（robocopy/rsync/S3）
`lfs-swap`    只把 git-lfs 当兼容 GitHub 的**传输**工具：对象路径在 git 里是 LFS 指针，
              工作树仍是每页一份**真实字节**（零去重语义不变、`st_nlink` 守卫继续生效）
`lfs-dedup`   LFS 接管 link（工作树对象为硬链接）——**行为在 B3 实现**，本版仅校验接受
============= ==========================================================================

读取/写入只碰项目侧车 `__record__.json`（不进 Space 语义投影）：

- :func:`read_mode`：字段缺失 → `local`（存量项目口径）；记录不可读/未知值 **fail-closed**；
- :func:`write_mode`：校验合法值后原子写回（保留其它字段与顺序）。

迁移（:func:`switch_mode`）只改工作树/索引/两个受管 dotfile 与 record，**不 commit**：

- `local → lfs-swap`：`.gitattributes` 加 LFS 规则 → `.gitignore` 移除对象区忽略 →
  `git add` 对象路径（生成指针，真实字节同时进 `.git/lfs` 缓存）→ 写 record；
- `lfs-swap → local`：`git rm --cached` 对象路径（工作树文件保留）→ `.gitattributes`
  移除 LFS 规则 → `.gitignore` 恢复对象区忽略 → 写 record。

两个方向都**幂等**：重复执行不再改动任何字节，回执 `changed=false`。指针生成后配
`git lfs prune` 回收 `.git/lfs` 缓存属于 LFS 自身运维，工具不代做。

迁移是**事务**（B2 初审 P2-1）：开始前快照三个 dotfile、索引里的对象区/dotfile 条目
与本机排除文件，任一步失败即全部还原后抛错（不会留下「record=local 但对象已按 LFS
属性入库」的半套状态）。

实现备注：git-lfs 首次把对象写进索引时，会在 `core.hooksPath`（本项目 = `.arca/hooks/`）
装自己的转发 hook；那些路径写进 `.git/info/exclude`（本机、不入库），所以版本化的
`.gitignore` 规则集合不变，`local ⇄ lfs-swap` 往返字节能对齐。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from . import refs, version_control

#: 合法模式（顺序即 CLI 提示顺序）
TRANSPORT_LOCAL = "local"
TRANSPORT_LFS_SWAP = "lfs-swap"
TRANSPORT_LFS_DEDUP = "lfs-dedup"
MODES: tuple[str, ...] = (TRANSPORT_LOCAL, TRANSPORT_LFS_SWAP, TRANSPORT_LFS_DEDUP)
#: 走 LFS 的模式（对象指针进 git）
LFS_MODES: tuple[str, ...] = (TRANSPORT_LFS_SWAP, TRANSPORT_LFS_DEDUP)
DEFAULT_MODE = TRANSPORT_LOCAL
#: `__record__.json` 里的字段名
FIELD = "blob_transport"

SWITCH_SCHEMA = "sa.blob-switch/1"
#: 一次 `git add` / `git rm` 批量传参的路径上限（Windows 命令行长度有限）
_BATCH = 200


class BlobTransportError(RuntimeError):
    """`blob_transport` 不可判定，或迁移失败（fail-closed）。"""


def _root(project: Any) -> Path:
    # 注意：`Path("C:/x").root` 是盘符根 `\`——先判路径类型，别让 getattr 命中原生属性
    if isinstance(project, (str, os.PathLike)):
        return Path(project)
    return Path(project.root)


def _record(root: Path) -> dict[str, Any]:
    try:
        return refs.read_project_record(root)
    except refs.RefError as exc:
        raise BlobTransportError(f"无法读取项目记录：{exc}") from exc


def _mode_of(record: dict[str, Any], root: Path) -> str:
    value = record.get(FIELD, DEFAULT_MODE)
    if not isinstance(value, str) or value not in MODES:
        raise BlobTransportError(
            f"{root / refs.PROJECT_RECORD_NAME} 的 {FIELD} 非法：{value!r}"
            f"（允许：{' / '.join(MODES)}）"
        )
    return value


def _write_record(root: Path, record: dict[str, Any]) -> None:
    """原子写回 `__record__.json`（同目录 tmp + `os.replace`）。"""

    path = root / refs.PROJECT_RECORD_NAME
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def read_mode(project: Any) -> str:
    """读项目 `blob_transport`（字段缺失 → `local`；记录不可读/未知值 fail-closed）。"""

    root = _root(project)
    return _mode_of(_record(root), root)


def write_mode(project: Any, mode: str) -> bool:
    """写项目 `blob_transport`；返回是否真的改写（幂等）。未知模式 fail-closed。"""

    root = _root(project)
    if not isinstance(mode, str) or mode not in MODES:
        raise BlobTransportError(
            f"未知 blob_transport 模式：{mode!r}（允许：{' / '.join(MODES)}）"
        )
    record = _record(root)
    if record.get(FIELD) == mode:
        return False
    record[FIELD] = mode
    _write_record(root, record)
    return True


# ---------------------------------------------------------------------------
# git 侧（只在项目仓库内做 add / rm --cached，不 commit）
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git_or_raise(root: Path, *args: str) -> subprocess.CompletedProcess:
    result = _git(root, *args)
    if result.returncode != 0:
        raise BlobTransportError(
            result.stderr.strip()
            or result.stdout.strip()
            or f"git 命令失败：{' '.join(args)}"
        )
    return result


def _tracked(root: Path) -> list[str]:
    raw = _git_or_raise(root, "ls-files", "-z").stdout
    return [path for path in raw.split("\0") if path]


def _candidate_object_paths(root: Path) -> list[str]:
    """工作树里**未被忽略**的对象路径（`git ls-files -c -o --exclude-standard`）。"""

    raw = _git_or_raise(
        root, "ls-files", "-c", "-o", "--exclude-standard", "-z"
    ).stdout
    paths = [path for path in raw.split("\0") if path]
    return sorted(
        {path.replace("\\", "/") for path in paths if version_control.is_objects_path(path)}
    )


def _batches(items: list[str]) -> list[list[str]]:
    return [items[index : index + _BATCH] for index in range(0, len(items), _BATCH)]


def _require_git_lfs() -> None:
    """`lfs-swap` 必须能真的生成指针：缺 git-lfs 直接拒（不做「静默存真实字节」）。"""

    result = subprocess.run(
        ["git", "lfs", "version"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    combined = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 or "git-lfs" not in combined:
        raise BlobTransportError(
            "lfs-swap 需要 git-lfs：未找到可用的 `git lfs`（"
            f"{combined.strip() or result.returncode}）。先安装 git-lfs 并执行 `git lfs install`"
        )


def _index_state(root: Path) -> dict[str, tuple[str, str]]:
    """索引里 stage=0 的 `path → (mode, blob sha)`。"""

    raw = _git_or_raise(root, "ls-files", "--stage", "-z").stdout
    state: dict[str, tuple[str, str]] = {}
    for record in raw.split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        fields = meta.split(" ")
        if len(fields) != 3 or fields[2] != "0":
            continue
        state[path] = (fields[0], fields[1])
    return state


def _index_entries(root: Path) -> dict[str, str]:
    """索引里 stage=0 的 `path → blob sha`（不遍历工作树）。"""

    return {path: state[1] for path, state in _index_state(root).items()}


def _blob_contents(root: Path, shas: list[str]) -> dict[str, bytes]:
    """一次 `git cat-file --batch` 读多条 blob（对象多时避免逐条起进程）。"""

    if not shas:
        return {}
    result = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch"],
        input=("\n".join(shas) + "\n").encode("ascii"),
        capture_output=True,
        text=False,
    )
    data = result.stdout or b""
    contents: dict[str, bytes] = {}
    pos = 0
    while pos < len(data):
        newline = data.find(b"\n", pos)
        if newline < 0:
            break
        header = data[pos:newline].decode("ascii", "replace").split()
        pos = newline + 1
        if len(header) < 3:
            continue  # "<obj> missing"
        sha, size = header[0], int(header[2])
        contents[sha] = data[pos : pos + size]
        pos += size + 1  # 内容后跟一个换行
    return contents


def _stage_paths(root: Path, paths: list[str]) -> int:
    for batch in _batches(paths):
        _git_or_raise(root, "add", "--", *batch)
    return len(paths)


def _stage_objects(root: Path) -> dict[str, int]:
    """把工作树对象路径加入索引（生成 LFS 指针）。

    返回 `{"tracked": 索引里的对象路径总数, "new": 本次新进索引的条数}`。
    指针内容回读校验：过滤器没生效（真实字节进索引）即**抛错**——回滚由
    :func:`switch_mode` 的事务统一做（全有或全无，B2 初审 P2-1）。
    """

    before = {path for path in _tracked(root) if version_control.is_objects_path(path)}
    _stage_paths(root, _candidate_object_paths(root))
    entries = _index_entries(root)
    tracked = sorted(path for path in entries if version_control.is_objects_path(path))

    from arca_wiki.adapters.filesystem.objects import is_lfs_pointer

    contents = _blob_contents(root, [entries[path] for path in tracked])
    offenders = [
        path for path in tracked if not is_lfs_pointer(contents.get(entries[path]) or b"")
    ]
    if offenders:
        raise BlobTransportError(
            "git-lfs 过滤器未生效：对象路径被以真实字节写入索引（"
            f"{len(offenders)} 个，如 {offenders[0]}）。执行 `git lfs install` 后重试"
        )
    return {"tracked": len(tracked), "new": len(set(tracked) - before)}


def _unstage_objects(root: Path) -> int:
    """把对象路径从索引移除（`git rm --cached`，工作树文件保留）。返回移除条数。"""

    tracked = [path for path in _tracked(root) if version_control.is_objects_path(path)]
    for batch in _batches(tracked):
        _git_or_raise(root, "rm", "--cached", "--quiet", "--ignore-unmatch", "--", *batch)
    return len(tracked)


def _object_files_on_disk(root: Path) -> int:
    """工作树里对象区文件总数（忽略 `.git`/`.wiki`/`.arca`；用于发现「被别的忽略规则挡掉」）。"""

    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in (".git", ".wiki", ".arca")
        ]
        if filenames and version_control.is_objects_path(Path(dirpath)):
            total += len(filenames)
    return total


def _stage_config(root: Path, changed: dict[str, bool]) -> list[str]:
    """把本次迁移改写的配置/记录文件一并 staged（让一次 `git commit` 状态一致）。

    只 stage 确实改动过、且确实存在的文件；不改动 → 空清单。
    """

    paths = [path for path, touched in changed.items() if touched and (root / path).is_file()]
    if paths:
        _stage_paths(root, paths)
    return paths


# ---------------------------------------------------------------------------
# 迁移事务（全有或全无，B2 初审 P2-1）
# ---------------------------------------------------------------------------

_DOTFILES: tuple[str, ...] = (
    version_control.GITATTRIBUTES_NAME,
    version_control.GITIGNORE_NAME,
    refs.PROJECT_RECORD_NAME,
)


def _snapshot(root: Path) -> dict[str, Any]:
    """迁移前快照：三个 dotfile 字节 + 相关索引条目 + 本机排除/机器 hook 文件字节。"""

    files: dict[str, bytes | None] = {}
    for name in _DOTFILES:
        path = root / name
        files[name] = path.read_bytes() if path.is_file() else None
    exclude = version_control.local_exclude_path(root)
    files["exclude"] = exclude.read_bytes() if exclude.is_file() else None
    # git-lfs 首次写入索引时会在 core.hooksPath 装自己的转发 hook：失败回滚时按快照清掉
    hooks: dict[str, bytes | None] = {}
    for relative in version_control.LFS_HOOK_EXCLUDES:
        path = root / relative
        hooks[relative] = path.read_bytes() if path.is_file() else None
    index = {
        path: state
        for path, state in _index_state(root).items()
        if version_control.is_objects_path(path) or path in _DOTFILES
    }
    return {"files": files, "index": index, "exclude": exclude, "hooks": hooks}


def _restore_index(root: Path, snapshot: dict[str, tuple[str, str]]) -> None:
    """把对象区 + dotfile 的索引条目恢复到快照（不多不少）。"""

    current_all = _index_state(root)
    scope = set(snapshot) | {path for path in current_all if version_control.is_objects_path(path)}
    current = {path: state for path, state in current_all.items() if path in scope}
    remove = sorted(set(current) - set(snapshot))
    for batch in _batches(remove):
        _git(root, "rm", "--cached", "--quiet", "--ignore-unmatch", "--", *batch)
    restore = [
        f"{mode} {sha} 0\t{path}"
        for path, (mode, sha) in snapshot.items()
        if current.get(path) != (mode, sha)
    ]
    if not restore:
        return
    for batch in _batches(restore):
        # `--index-info` 按**字节**读 stdin：统一 bytes 进 bytes 出，避免 locale 编码坑
        result = subprocess.run(
            ["git", "-C", str(root), "update-index", "--index-info"],
            input=("\n".join(batch) + "\n").encode("utf-8"),
            capture_output=True,
            text=False,
        )
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode("utf-8", "replace").strip()
            raise BlobTransportError(stderr or "git update-index --index-info 失败")


def _rollback(root: Path, snapshot: dict[str, Any]) -> None:
    """还原索引与文件字节（迁移失败路径）。"""

    _restore_index(root, snapshot["index"])
    for name in _DOTFILES:
        data = snapshot["files"][name]
        path = root / name
        if data is None:
            if path.exists():
                path.unlink()
        else:
            path.write_bytes(data)
    exclude: Path = snapshot["exclude"]
    exclude_data = snapshot["files"]["exclude"]
    if exclude_data is None:
        if exclude.exists():
            exclude.unlink()
    else:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_bytes(exclude_data)
    for relative, data in (snapshot.get("hooks") or {}).items():
        path = root / relative
        if data is None:
            if path.exists():
                path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


# ---------------------------------------------------------------------------
# 迁移
# ---------------------------------------------------------------------------


def switch_mode(project: Any, mode: str) -> dict[str, Any]:
    """把项目切到 `mode`（`local` / `lfs-swap`）；返回 `sa.blob-switch/1` 回执。

    `lfs-dedup` 的目标态迁移（`git lfs dedup`、关闭 nlink 守卫）留 B3：这里明确拒绝，
    不落一个「记录说 dedup、文件却没 dedup」的假状态。回执不自动 commit。

    **事务性**：迁移前快照三个 dotfile、索引里的对象区/dotfile 条目与本机排除文件；
    任一步失败 → 全部还原后抛错（避免「record=local 但对象已按 LFS 属性入库」的静默
    不一致，B2 初审 P2-1）。
    """

    root = _root(project)
    if not isinstance(mode, str) or mode not in MODES:
        raise BlobTransportError(
            f"未知 blob_transport 模式：{mode!r}（允许：{' / '.join(MODES)}）"
        )
    if mode == TRANSPORT_LFS_DEDUP:
        raise BlobTransportError(
            "lfs-dedup 的迁移/去重行为在 B3 实现；本版本支持 local ⇄ lfs-swap"
        )
    record = _record(root)
    current = _mode_of(record, root)
    try:
        version_control.require_git()
    except version_control.VersionControlError as exc:
        raise BlobTransportError(str(exc)) from exc
    if not version_control.is_git_repository(root):
        raise BlobTransportError(f"项目不是 git 仓库（git rev-parse --git-dir 失败）：{root}")

    if mode == TRANSPORT_LFS_SWAP:
        _require_git_lfs()

    snapshot = _snapshot(root)
    attributes_changed = False
    gitignore_changed = False
    exclude_changed = False
    staged_new = 0
    tracked_total = 0
    unstaged = 0
    record_changed = False
    staged_config: list[str] = []
    try:
        if mode == TRANSPORT_LFS_SWAP:
            attributes_changed = version_control.ensure_gitattributes_rule(
                root, version_control.GITATTRIBUTES_LFS_RULE
            )
            gitignore_changed = version_control.remove_gitignore_rule(
                root, version_control.GITIGNORE_OBJECTS_RULE
            )
            # git-lfs 会把自身转发 hook 装进 core.hooksPath（本项目 = .arca/hooks/）：
            # 那是 LFS 机器产物、不是项目内容，写进本机 `.git/info/exclude`
            # （不改版本化的 `.gitignore`，也不影响往返字节）
            exclude_changed = version_control.ensure_local_excludes(
                root, version_control.LFS_HOOK_EXCLUDES
            )
            staged = _stage_objects(root)
            staged_new = staged["new"]
            tracked_total = staged["tracked"]
        else:
            unstaged = _unstage_objects(root)
            attributes_changed = version_control.remove_gitattributes_rule(
                root, version_control.GITATTRIBUTES_LFS_RULE
            )
            gitignore_changed = version_control.restore_gitignore_rule(
                root, version_control.GITIGNORE_OBJECTS_RULE
            )

        if record.get(FIELD) != mode:
            record[FIELD] = mode
            _write_record(root, record)
            record_changed = True
        staged_config = _stage_config(
            root,
            {
                version_control.GITATTRIBUTES_NAME: attributes_changed,
                version_control.GITIGNORE_NAME: gitignore_changed,
                refs.PROJECT_RECORD_NAME: record_changed,
            },
        )
    except Exception as exc:  # noqa: BLE001 - 迁移要么整体成功，要么整体还原
        try:
            _rollback(root, snapshot)
        except Exception as rollback_exc:  # noqa: BLE001 - 如实报告双重失败
            raise BlobTransportError(
                f"迁移失败（{exc}），且回滚失败（{rollback_exc}）；"
                "请检查 dotfile 与 `git status`，必要时手工还原"
            ) from exc
        raise BlobTransportError(f"迁移失败，已回滚到迁移前状态：{exc}") from exc

    on_disk = _object_files_on_disk(root)
    changed = bool(
        attributes_changed
        or gitignore_changed
        or exclude_changed
        or record_changed
        or staged_new
        or unstaged
    )
    receipt: dict[str, Any] = {
        "schema": SWITCH_SCHEMA,
        "command": "blob switch",
        "project_id": record.get("project_id"),
        "project_root": str(root),
        "previous_mode": current,
        "mode": mode,
        "changed": changed,
        "gitattributes": {
            "rule": (
                version_control.GITATTRIBUTES_LFS_RULE
                if mode == TRANSPORT_LFS_SWAP
                else None
            ),
            "changed": attributes_changed,
        },
        "gitignore": {
            "rule": version_control.GITIGNORE_OBJECTS_RULE,
            "changed": gitignore_changed,
        },
        "local_exclude": {
            "rules": list(version_control.LFS_HOOK_EXCLUDES),
            "changed": exclude_changed,
        },
        "index": {
            "objects_tracked": tracked_total,
            "objects_staged_new": staged_new,
            "objects_unstaged": unstaged,
            "objects_on_disk": on_disk,
            "config_staged": staged_config,
        },
        "record": str(root / refs.PROJECT_RECORD_NAME),
        "next": (
            "对象已生成 LFS 指针，配置/记录已一并 staged；确认后自行 `git commit`"
            "（工具不自动提交）。宿主必须支持 LFS；缓存可用 `git lfs prune` 回收"
            if mode == TRANSPORT_LFS_SWAP
            else (
                "指针已从索引移除，对象区恢复忽略；工作树字节未动。"
                "如需清理 LFS 缓存：`git lfs prune`"
            )
        ),
    }
    if mode == TRANSPORT_LFS_SWAP and on_disk > tracked_total:
        receipt["warning"] = (
            f"工作树有 {on_disk} 个对象文件、索引里只有 {tracked_total} 个："
            "部分路径可能被其它 .gitignore 规则挡掉（未被 LFS 接管），请检查忽略规则"
        )
    return receipt


def report_lines(receipt: dict[str, Any]) -> list[str]:
    """人读摘要。"""

    index = receipt.get("index") or {}
    lines = [
        f"== blob switch · {receipt['previous_mode']} → {receipt['mode']} · "
        f"{receipt['project_id']} ==",
        f"  .gitattributes {'改动' if receipt['gitattributes']['changed'] else '未变'}"
        f"；.gitignore {'改动' if receipt['gitignore']['changed'] else '未变'}"
        f"；index 指针 {index.get('objects_tracked', 0)}"
        f"（本次新增 {index.get('objects_staged_new', 0)}）"
        f" / 移除 {index.get('objects_unstaged', 0)}"
        f" / 工作树 {index.get('objects_on_disk', 0)}",
    ]
    if receipt.get("warning"):
        lines.append(f"  WARN {receipt['warning']}")
    if not receipt.get("changed"):
        lines.append("  · 已是目标状态，未做改动（幂等）")
    lines.append(f"  {receipt['next']}")
    return lines


__all__ = [
    "DEFAULT_MODE",
    "FIELD",
    "LFS_MODES",
    "MODES",
    "SWITCH_SCHEMA",
    "TRANSPORT_LFS_DEDUP",
    "TRANSPORT_LFS_SWAP",
    "TRANSPORT_LOCAL",
    "BlobTransportError",
    "read_mode",
    "report_lines",
    "switch_mode",
    "write_mode",
]
