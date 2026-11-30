"""底座读写的最小封装（session 包内唯一触达 arca_wiki 的位置）。

分层铁律（01 §2）：业务层只经承载层**公开 Python API** 触达物理写入，禁子进程、禁
import `arca_forge`。本模块把「加载 Space 模型 + 全量物化」压成两个函数，session 的
各业务模块只面向 :class:`SessionRef` / `ProjectRef` 这类引用对象（ACL）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from arca_wiki import fsops as wiki_fsops
from arca_wiki.actions import snapshot_into_store
from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.errors import AdapterRejected
from arca_wiki.snapshot.errors import SnapshotError
from arca_wiki.store import FilesystemStore

from ..refs import SpaceRef
from .errors import ArchiveConflict, SessionError


def rel_posix(base: Path, target: Path) -> str:
    """`target` 相对 `base` 的 POSIX 路径（Windows 大小写不同也接受；逃逸即拒）。"""

    relative = os.path.relpath(str(target), str(base))
    if relative.startswith(".."):
        raise SessionError(f"落点不在该 Space 内：{target}（Space：{base}）")
    return Path(relative).as_posix()


def require_space(space: Any) -> SpaceRef:
    """硬校验：底座写入只接受 :class:`SpaceRef`。

    传裸 `Path` 会静默落到**盘符根**（`Path("C:/x").root == "\\"`），是真实事故来源；
    这里直接拒，而不是等 `load_space` 报一个看不懂的 `missing_space_meta`。
    """

    if not isinstance(space, SpaceRef):
        raise SessionError(f"Space 必须是 SpaceRef（不接受裸路径）：{space!r}")
    return space


def load_model(space: SpaceRef) -> tuple[Any, dict[str, str]]:
    """加载 Space 模型 + 物理页目录映射；不可用即拒（不拿半套模型做业务写入）。"""

    space = require_space(space)
    result = wiki_backend.load_space(str(space.root))
    if result.model is None or result.errors:
        detail = "; ".join(f"{item.code}: {item.message}" for item in result.errors[:5])
        raise SessionError(f"Space 物理树不可用（{space.root}）：{detail}")
    return result.model, dict(result.page_paths)


def save_model(
    space: SpaceRef,
    model: Any,
    *,
    page_paths: Mapping[str, str],
    blobs: Mapping[str, bytes] | None = None,
) -> None:
    """全量物化（暂存-发布两阶段由承载层实现；本层只负责给全量输入）。"""

    space = require_space(space)
    try:
        wiki_backend.save_space(
            model,
            str(space.root),
            page_paths=dict(page_paths),
            blobs=dict(blobs or {}),
        )
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise SessionError(f"session 落盘被拒绝：{exc.message}{suffix}") from exc
    except OSError as exc:
        raise SessionError(f"session 落盘失败：{exc}") from exc


# ---------------------------------------------------------------------------
# P2.4 归档所需的两项底座动作（快照 / 不可变写）
# ---------------------------------------------------------------------------


def owner_page_id(
    space: SpaceRef, page_paths: Mapping[str, str], target: Path
) -> str | None:
    """按物理落点反查 PageId（路径是权威落点，与 P2.2 `write_card` 同法）。"""

    relative = rel_posix(require_space(space).root, target)
    return next((page_id for page_id, path in page_paths.items() if path == relative), None)


def write_immutable(space: SpaceRef, relative: str, payload: bytes) -> Path:
    """**只创建一次**地写一个文件（P1.10 R2 条件写：`if_match_sha256=MATCH_ABSENT`）。

    用于归档切片：同版本二次写必拒（不可变链），而不是「静默覆盖」。写在 `files/` 下的
    子目录里（如 `files/archive/v1.json`）：这不是受管 File（不进 `manifest.json`），
    承载层扫描对 `files/` 的子目录显式跳过，因此既不报 `file_unregistered`，也不会被
    全量物化的 prune 逻辑当成受管产物删除。
    """

    try:
        guarded = wiki_fsops.write_guarded(
            str(require_space(space).root), relative, payload, if_match_sha256=wiki_fsops.MATCH_ABSENT
        )
    except wiki_fsops.PathGuardError as exc:
        if exc.code == wiki_fsops.E_REVISION_CONFLICT:
            raise ArchiveConflict(
                f"切片已存在，拒绝覆盖（归档切片不可变）：{relative}"
            ) from exc
        raise SessionError(f"切片写入被拒绝（{exc.code}）：{relative}（{exc.message}）") from exc
    except OSError as exc:  # pragma: no cover - 极端 IO 故障
        raise SessionError(f"切片写入失败：{relative}（{exc}）") from exc
    return Path(guarded.path)


def snapshot_subtree(
    space: SpaceRef,
    *,
    page_id: str,
    label: str,
    trigger: str = "archive",
) -> dict[str, Any]:
    """对 `<page_id>` 子树打一次快照并记入账本（P1.10 R1 子树快照 + P1.6 快照动作）。

    切片里的 `snapshot_id` 就是本函数的返回值：账本行 `scope` = `subtree:<page_id>`，
    因此「切片指向的那份底层凭证」可被解析（`store.read()` 按 `snap_id` 能查到）。
    """

    store = FilesystemStore.open(str(require_space(space).root))
    try:
        document, record, _result = snapshot_into_store(
            store,
            str(space.root),
            label=label,
            trigger=trigger,
            subtree=page_id,
        )
    except SnapshotError as exc:
        raise SessionError(f"子树快照被拒绝（{page_id}）：{exc}") from exc
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise SessionError(f"子树快照被拒绝（{page_id}）：{exc.message}{suffix}") from exc
    return {
        "snapshot_id": record.snap_id,
        "semantic_hash": record.semantic_hash,
        "scope": record.scope,
        "seq": record.seq,
        "document_digest": document.document_digest,
        "files": len(document.semantics.get("files") or ()),
        "pages": len(document.semantics.get("pages") or ()),
    }
