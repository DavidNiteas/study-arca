"""`sa view export --format svg`：网络图 → SVG 字节 → Page 对象区（V3）。

口径（01 §3.2 / §6 裁定 3、5）：

- **唯一写入入口**：SVG 字节经 :func:`entity._substrate.put_file` 落**本 session 根页**的
  Page 对象区（`<session>/__files__/objects/ab/cd/<sha256>`），manifest 登记
  `storage=objects`；本模块**不直接写盘**、不写 `__cache__` 以外的派生区。
- **同名幂等**：同 session 重复 export 走同一条 File 记录（FileId 不变、manifest 不重复），
  对象内容按 sha 覆写；旧对象无 GC（符合 1.3.0 口径）。
- **无网络不产空物**：`network.json` 不存在 / 不可读 / 0 节点 → `SessionError`，不生成产物。
- **`--out`（裁定 5）**：项目外普通目录允许（独立副本，不登记 File）；项目内仅 `__cache__/`
  下允许，其余拒绝；**其它 git 仓 / v1 项目一律拒绝（仓归属先判，不看扩展名/内容）**；
  写前一律过 :func:`managed_write.guard_plain_write`。目标已存在时拒绝**符号链接与硬链接**
  （`st_nlink > 1`）：否则写入会穿透到链接目标（可能是其它仓的已跟踪文件）。
- **顺序**：先判 `--out` → 先写副本 → 再登记对象。副本失败不留「对象+manifest 已落」的
  部分成功；重跑幂等。

`--out` 的 guard 口径说明：`guard_plain_write` 的作用是「blob 不得落进 git 可见路径」。
项目内 `__cache__/` 是派生区（`**/__cache__/` 已 ignore），因此把 `__cache__` 目录本身
作为分类根传给 guard；项目外则先向上找最近的 `.git` / `__record__.json` 祖先——
命中即无条件拒绝（否则 `.txt/.md/.json` 等文本扩展名会绕过按内容/扩展名的分类闸门），
未命中才按普通目录过 guard。
"""

from __future__ import annotations

import os
import stat as stat_mod
from pathlib import Path
from typing import Any, Mapping

from . import managed_write, view_svg
from .entity import _substrate
from .entity.errors import SessionError
from .network import model as network_model
from .network.errors import NetworkError, NetworkMissingError
from .refs import SessionRef

#: 导出格式（当前仅 SVG；HTML/SVG 属输出格式而非特征标签）。
EXPORT_FORMAT = "svg"
#: 对象区文件名（同 session 恒定 → 重复导出更新同一 FileId）。
SVG_FILENAME = "view-network.svg"
SVG_MEDIA_TYPE = "image/svg+xml"
#: Page 对象区的存储域标记（manifest `storage`）。
STORAGE_OBJECTS = "objects"
#: 派生区目录名（`--out` 项目内唯一允许的落点）。
CACHE_DIRNAME = "__cache__"


def export_view_svg(
    session: SessionRef | str | Path,
    *,
    out: str | Path | None = None,
    fmt: str = EXPORT_FORMAT,
) -> dict[str, Any]:
    """把本 session 网络渲染为 SVG，登记进对象区；可选额外导出一份副本。

    返回回执：``{status, session_id, format, file_id, sha256, size, storage,
    object_path, out_path}``。
    """

    if fmt != EXPORT_FORMAT:
        raise SessionError(f"不支持的导出格式：{fmt!r}（当前仅 {EXPORT_FORMAT}）")

    sess = _as_session(session)
    project = sess.project_ref
    if project is None:
        raise SessionError(
            f"session {sess.session_id} 缺少所属项目，无法解析 Page 对象区（需要 project_ref）"
        )
    space = project.space_ref

    model, page_paths, errors, _notices = _substrate.load_model_lenient(
        space, verify_files=False
    )
    if model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:3])
        raise SessionError(f"Space 物理树不可用，无法导出 SVG：{detail}")

    session_rel = _substrate.rel_posix(space.root, sess.root)
    root_page_id = next(
        (page_id for page_id, rel in page_paths.items() if rel == session_rel), None
    )
    if root_page_id is None:
        raise SessionError(f"session 根页不在 Page 树中，无法登记对象：{session_rel}")

    network = _load_network_for_export(sess)
    payload = view_svg.render_network_svg(network).encode("utf-8")

    # 先判 `--out` 再写对象：拒绝路径时不得产生任何写入（含对象区）。
    # 先判 `--out`、先写副本，最后才登记对象：副本写失败时不会留下「对象+manifest
    # 已落、副本失败」的部分成功；重跑幂等（同名 FileId 不变、对象按 sha 覆写）。
    out_target = _validate_out_path(sess, out, payload) if out is not None else None
    if out_target is not None:
        _write_copy(out_target, payload)

    stored = _substrate.put_file(
        space,
        page_id=root_page_id,
        filename=SVG_FILENAME,
        payload=payload,
        media_type=SVG_MEDIA_TYPE,
    )
    if stored.get("storage") != STORAGE_OBJECTS:
        raise SessionError(
            "SVG 未按对象域落盘（storage="
            f"{stored.get('storage')!r}），拒绝把 blob 写进 git 可见路径"
        )

    sha = str(stored["sha256"])
    page_rel = page_paths[root_page_id]
    object_path = (
        space.root
        / page_rel
        / "__files__"
        / "objects"
        / sha[:2]
        / sha[2:4]
        / sha
    )
    if not object_path.is_file():
        raise SessionError(f"对象区文件缺失（登记成功但字节不在位）：{object_path}")

    return {
        "status": "ok",
        "session_id": sess.session_id,
        "format": EXPORT_FORMAT,
        "file_id": stored["file_id"],
        "sha256": sha,
        "size": int(stored["size"]),
        "storage": stored["storage"],
        "object_path": str(object_path),
        "out_path": str(out_target) if out_target is not None else None,
    }


# ---------------------------------------------------------------------------
# 读网络（无网络不产空物）
# ---------------------------------------------------------------------------


def _as_session(target: SessionRef | str | Path) -> SessionRef:
    if isinstance(target, SessionRef):
        return target
    from . import refs

    return refs.resolve_session(target, start=Path.cwd())


def _load_network_for_export(sess: SessionRef) -> dict[str, Any]:
    """读本 session 网络；不存在 / 不可读 / 空网络一律拒绝（不产空 SVG）。"""

    path = sess.network_path
    if not path.is_file():
        raise SessionError(
            f"无网络可导出：{path} 不存在（先 `sa network init` 并添加节点）"
        )
    try:
        network = network_model.load_network(sess)
    except NetworkMissingError as exc:
        raise SessionError(f"无网络可导出：{exc}") from exc
    except NetworkError as exc:
        raise SessionError(f"网络不可读，拒绝导出：{exc}") from exc
    nodes = [node for node in network.get("nodes") or [] if isinstance(node, Mapping)]
    if not nodes:
        raise SessionError(
            f"网络为空（0 节点），拒绝生成空 SVG：{path}（先添加节点再导出）"
        )
    return network


# ---------------------------------------------------------------------------
# `--out` 落点（裁定 5）
# ---------------------------------------------------------------------------


def _validate_out_path(
    sess: SessionRef, out: str | Path, payload: bytes
) -> Path:
    """校验 `--out` 落点并过 `guard_plain_write`；返回（未解析链接的）写入目标。"""

    raw = str(out).strip()
    if not raw:
        raise SessionError("--out 路径为空")
    target = Path(raw).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    target = Path(os.path.abspath(target))
    if target.exists() and target.is_dir():
        raise SessionError(f"--out 需要文件路径，但给出的是目录：{target}")
    _refuse_link_target(target)

    assert sess.project_ref is not None  # 调用方已校验
    project_root = sess.project_ref.root.resolve()
    resolved_target = target.resolve()

    if resolved_target == project_root or project_root in resolved_target.parents:
        relative = resolved_target.relative_to(project_root)
        parts = relative.parts
        if CACHE_DIRNAME not in parts:
            raise SessionError(
                f"--out 拒绝写入项目 git 可见路径：{target}；"
                f"项目内仅允许 `{CACHE_DIRNAME}/` 下的派生路径，其余请导出到项目外"
            )
        index = parts.index(CACHE_DIRNAME)
        cache_root = project_root.joinpath(*parts[: index + 1])
        cache_relative = Path(*parts[index + 1 :]).as_posix()
        # `__cache__/` 是派生区（已 ignore）：以 cache 目录为分类根，blob 不违反可见性闸门。
        managed_write.guard_plain_write(
            cache_root, cache_relative, target.name, payload
        )
        return target

    # 项目外：先做**仓归属判定**（不看扩展名/内容）——命中 `.git` 或 v1 项目的
    # `__record__.json` 一律拒绝，避免用 `.txt/.md/.json` 等文本扩展名绕过 blob 闸门。
    owner = _repo_owner(resolved_target.parent)
    if owner is not None:
        owner_root, kind = owner
        label = "git 仓" if kind == "git" else "v1 项目（__record__.json）"
        raise SessionError(
            f"--out 拒绝写入其它{label}的 git 可见路径：{target}"
            f"（归属：{owner_root}）；请导出到项目外的普通目录"
        )
    # 普通目录：独立副本，不登记 File；仍过分类闸门（文本放行、blob 仅非项目目录放行）。
    managed_write.guard_plain_write(
        resolved_target.parent, target.name, target.name, payload
    )
    return target


def _refuse_link_target(target: Path) -> None:
    """拒绝已存在的符号链接 / 硬链接文件：写入会穿透到链接目标（可能是别的仓的已跟踪文件）。

    `--out` 是「额外副本」语义，落点必须是普通文件（不存在，或本身就是独立普通文件）。
    """

    if not os.path.lexists(target):
        return
    try:
        st = target.lstat()
    except OSError as exc:
        raise SessionError(f"--out 目标无法检查（{target}）：{exc}") from exc
    if stat_mod.S_ISLNK(st.st_mode):
        raise SessionError(
            f"--out 拒绝写入符号链接：{target}；请换一个普通文件路径，避免写穿到链接目标"
        )
    if st.st_nlink > 1:
        raise SessionError(
            f"--out 拒绝写入硬链接文件（st_nlink={st.st_nlink}）：{target}；"
            "写入会改到链接指向的其它文件（可能是别的仓的已跟踪文件），请换一个普通文件路径"
        )


def _repo_owner(start: Path) -> tuple[Path, str] | None:
    """向上找最近的仓归属：`.git` → ``("git")``；`__record__.json` → ``("v1")``。"""

    current = start
    while True:
        if (current / ".git").exists():
            return current, "git"
        if (current / "__record__.json").is_file():
            return current, "v1"
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _write_copy(target: Path, payload: bytes) -> None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    except OSError as exc:
        raise SessionError(f"--out 副本写入失败（{target}）：{exc}") from exc


__all__ = [
    "EXPORT_FORMAT",
    "STORAGE_OBJECTS",
    "SVG_FILENAME",
    "SVG_MEDIA_TYPE",
    "export_view_svg",
]
