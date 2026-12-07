"""受管写入的**单一分类入口**（version-chain M2-A / P1-1）。

所有「项目内文件写入」都必须先经过这里拿到 `storage` 决策（或直接被拒绝），
不允许任何调用方自行决定按 `text` 落盘：

- `blob` → 强制 `storage=objects`（Page 自持对象区，不进 git）；
- `text` → `storage=text`（正常物化，进 git）；
- `large_text` 未在 `.arca/large-text.json` 注册 → 拒绝（附两条出路）。

`put_managed_file` 是单文件写入的规范入口；批量模型路径（card/network/instantiate/
migrate）用 :func:`plan_write` 拿决策后再构造 `PutFile(storage=…)`。
:func:`_substrate.put_file` 内部也调用 :func:`plan_write`（纵深：即使调用方传
`storage="text"`，判为 blob 时也会被改成 objects）。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import blob_policy, large_text
from .project import ProjectError
from .refs import PROJECT_RECORD_NAME
from arca_wiki.adapters.filesystem.layout import FILES_DIR


class ManagedWriteError(ProjectError):
    """受管写入被拒绝（分类/注册表/git 可见性）。"""


@dataclass(frozen=True)
class WritePlan:
    storage: str
    classification: blob_policy.Classification
    project_root: Path | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "storage": self.storage,
            "classification": self.classification.to_dict(),
            "project_root": str(self.project_root) if self.project_root else None,
        }


def project_root_for(space_root: str | Path, page_rel: str) -> Path | None:
    """从 Page 物理落点向上找项目根（含 `__record__.json`）。"""

    base = Path(space_root) / page_rel if page_rel else Path(space_root)
    return large_text.find_project_root(base)


def _project_relative(project_root: Path, page_dir: Path, filename: str) -> str:
    return (page_dir.relative_to(project_root) / FILES_DIR / filename).as_posix()


def plan_write(
    space_root: str | Path,
    page_rel: str,
    filename: str,
    payload: bytes,
    *,
    project_root: str | Path | None = None,
) -> WritePlan:
    """分类并给出存放域；`large_text` 未注册即抛 `LargeTextError`（不落盘）。"""

    root = Path(project_root) if project_root is not None else project_root_for(space_root, page_rel)
    threshold = (
        blob_policy.large_text_threshold(root)
        if root is not None
        else blob_policy.DEFAULT_LARGE_TEXT_THRESHOLD
    )
    classification = blob_policy.classify(filename, payload, threshold_bytes=threshold)
    if classification.kind == blob_policy.KIND_BLOB:
        return WritePlan("objects", classification, root)
    if classification.kind == blob_policy.KIND_TEXT:
        return WritePlan("text", classification, root)

    if root is None:
        raise large_text.LargeTextError(
            f"超阈值文本（{classification.size} bytes）需要项目级 large-text 注册表，"
            f"但无法从 {space_root}/{page_rel} 推断项目根"
        )
    page_dir = Path(space_root) / page_rel if page_rel else Path(space_root)
    relative = _project_relative(root, page_dir, filename)
    large_text.require_registered(
        root,
        relative,
        hashlib.sha256(payload).hexdigest(),
        size=classification.size,
        threshold=threshold,
    )
    return WritePlan("text", classification, root)


def guard_plain_write(
    project_root: str | Path,
    relative: str,
    filename: str,
    payload: bytes,
) -> blob_policy.Classification:
    """非 Page-File 的普通文件写入（报告预览/归档）的可见性闸门。

    - `text`：放行；
    - `large_text`：必须已注册（项目内相对路径 = `relative`）；
    - `blob`：项目已有 `.git` 或含 `__record__.json`（必将 git 化的 v1 项目）→ 拒绝；
      只有真正的临时/非项目目录放行。
    """

    root = Path(project_root)
    threshold = blob_policy.large_text_threshold(root)
    classification = blob_policy.classify(filename, payload, threshold_bytes=threshold)
    if classification.kind == blob_policy.KIND_TEXT:
        return classification
    if classification.kind == blob_policy.KIND_LARGE_TEXT:
        large_text.require_registered(
            root,
            relative,
            hashlib.sha256(payload).hexdigest(),
            size=classification.size,
            threshold=threshold,
        )
        return classification
    # v1 项目（含 `__record__.json`）一定会被 git 化（可能正处于 `ensure_project_git`
    # 之前的迁移窗口）——不能靠「此刻没有 .git」放行，否则随后 `git add -A`
    # 会把 blob 提交。只有真正的临时/非项目目录才放行。
    if (root / ".git").exists() or (root / PROJECT_RECORD_NAME).is_file():
        raise ManagedWriteError(
            f"二进制文件不允许落进项目 git 可见路径：{relative} "
            f"（{classification.reason}）。版本链下 blob 只能进 Page 自持对象区；"
            "报告预览/归档结构无法挂对象时请移除该二进制，或登记为大文本（仅文本）。"
        )
    return classification


def put_managed_file(
    space: Any,
    *,
    page_id: str,
    filename: str,
    payload: bytes,
    media_type: str,
    file_id: str | None = None,
) -> dict[str, Any]:
    """单文件写入的规范入口（Page 受管 File）：分类 → 写对象/文本。"""

    from .entity import _substrate

    return _substrate.put_file(
        space,
        page_id=page_id,
        filename=filename,
        payload=payload,
        media_type=media_type,
        file_id=file_id,
    )


__all__ = [
    "ManagedWriteError",
    "WritePlan",
    "guard_plain_write",
    "plan_write",
    "project_root_for",
    "put_managed_file",
]
