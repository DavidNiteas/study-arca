"""底座读写的最小封装（session 包内唯一触达 arca_wiki 的位置）。

分层铁律（01 §2）：业务层只经承载层**公开 Python API** 触达物理写入，禁子进程、禁
import `arca_forge`。本模块把「加载 Space 模型 + 全量物化」压成两个函数，session 的
各业务模块只面向 :class:`SessionRef` / `ProjectRef` 这类引用对象（ACL）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.errors import AdapterRejected

from ..refs import SpaceRef
from .errors import SessionError


def rel_posix(base: Path, target: Path) -> str:
    """`target` 相对 `base` 的 POSIX 路径（Windows 大小写不同也接受；逃逸即拒）。"""

    relative = os.path.relpath(str(target), str(base))
    if relative.startswith(".."):
        raise SessionError(f"落点不在该 Space 内：{target}（Space：{base}）")
    return Path(relative).as_posix()


def load_model(space: SpaceRef) -> tuple[Any, dict[str, str]]:
    """加载 Space 模型 + 物理页目录映射；不可用即拒（不拿半套模型做业务写入）。"""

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
