"""底座读写的最小封装（network 包内**唯一**触达 arca_wiki 的位置）。

分层铁律（01 §2）：业务层只经承载层公开 Python API 触达物理写入，禁子进程、禁
import `arca_forge`。本模块把「加载 Space 模型 + 受管写一个附属文件 + 全量物化」
压成三个函数；network 的业务模块只面向 :class:`~study_arca.refs.SessionRef`（ACL）。

为什么不直写 `__files__/network.json`：它与 session 卡同属受管 File（`__files__/manifest.json`
记 sha256），绕过承载层直写会让整棵 Space 在 `load_space` 校验时判 `file_hash_mismatch`。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Mapping

from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.identity.ids import mint_id
from arca_wiki.core.space import commands as wiki_commands
from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.errors import AdapterRejected

from ..refs import SpaceRef
from .. import blob_transport, managed_write
from ..large_text import LargeTextError
from .errors import NetworkError


MEDIA_TYPE = "application/json"


def rel_posix(base: Path, target: Path) -> str:
    """`target` 相对 `base` 的 POSIX 路径（Windows 大小写不同也接受；逃逸即拒）。"""

    relative = os.path.relpath(str(target), str(base))
    if relative.startswith(".."):
        raise NetworkError(f"落点不在该 Space 内：{target}（Space：{base}）")
    return Path(relative).as_posix()


def load_model(space: SpaceRef) -> tuple[Any, dict[str, str]]:
    """加载 Space 模型 + 物理页目录映射；不可用即拒（不拿半套模型做业务写入）。"""

    result = wiki_backend.load_space(
        str(space.root),
        catalog_write=True,
        allow_hardlinks=blob_transport.hardlinks_criterion(space),
    )
    if result.model is None or result.errors:
        detail = "; ".join(f"{item.code}: {item.message}" for item in result.errors[:5])
        raise NetworkError(f"Space 物理树不可用（{space.root}）：{detail}")
    return result.model, dict(result.page_paths)


def load_model_lenient(
    space: SpaceRef, *, verify_files: bool = False
) -> tuple[Any, dict[str, str], list[Any], list[Any]]:
    """只读视图：不因其它页字节问题阻断（M3-B fork 默认路径用）。"""

    result = wiki_backend.load_space(
        str(space.root),
        verify_files=verify_files,
        catalog_write=True,
        allow_hardlinks=blob_transport.hardlinks_criterion(space),
    )
    return (
        result.model,
        dict(result.page_paths),
        list(result.errors),
        list(result.notices),
    )


def save_model(
    space: SpaceRef,
    model: Any,
    *,
    page_paths: Mapping[str, str],
    blobs: Mapping[str, bytes] | None = None,
) -> None:
    """全量物化（暂存-发布两阶段由承载层实现；本层只负责给全量输入）。"""

    try:
        wiki_backend.save_space(
            model,
            str(space.root),
            page_paths=dict(page_paths),
            blobs=dict(blobs or {}),
            allow_hardlinks=blob_transport.hardlinks_criterion(space),
        )
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise NetworkError(f"网络落盘被拒绝：{exc.message}{suffix}") from exc
    except OSError as exc:
        raise NetworkError(f"网络落盘失败：{exc}") from exc


def write_file(
    space: SpaceRef,
    owner_root: Path,
    filename: str,
    payload: bytes,
) -> Path:
    """受管写入某个 session 根页下的附属文件（新建或原地更新），返回物理路径。

        - owner 页按物理落点（`owner_root` 相对 Space 根的 POSIX 路径）反查 PageId，
          不靠卡里的 id；
        - 已存在同名 File 记录时沿用其 `file_id`（更新语义），否则铸新 FileId；
        - 全量物化一次，sha256 由本函数按真实字节计算——manifest 永远与实际字节一致。
    """

    model, page_paths = load_model(space)
    relative = rel_posix(space.root, owner_root)
    owner = next((page_id for page_id, path in page_paths.items() if path == relative), None)
    if owner is None:
        raise NetworkError(f"session 根页不在 Page 树中（落点 {relative!r}）")
    record = next(
        (
            item
            for item in model.files.values()
            if item.owner_page_id == owner and item.filename == filename
        ),
        None,
    )
    digest = hashlib.sha256(payload).hexdigest()
    try:
        plan = managed_write.plan_write(space.root, relative, filename, payload)
    except LargeTextError as exc:
        raise NetworkError(str(exc)) from exc
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=owner,
                filename=filename,
                media_type=record.media_type if record is not None else MEDIA_TYPE,
                size=len(payload),
                sha256=digest,
                file_id=record.file_id if record is not None else mint_id("file"),
                storage=plan.storage,
            ),
        )
    except CommandRejected as exc:
        raise NetworkError(f"网络文件写入被拒绝：{exc}") from exc
    file_id = next(
        item.file_id
        for item in model.files.values()
        if item.owner_page_id == owner and item.filename == filename
    )
    save_model(space, model, page_paths=page_paths, blobs={file_id: payload})
    return owner_root / filename
