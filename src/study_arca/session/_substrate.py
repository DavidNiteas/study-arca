"""session 底座封装门面。

保留既有模块路径（`study_arca.session._substrate`）供测试/调用方使用。
"""

from __future__ import annotations

from ..entity._substrate import (
    load_model,
    owner_page_id,
    rel_posix,
    require_space,
    save_model,
)

__all__ = [
    "load_model",
    "owner_page_id",
    "rel_posix",
    "require_space",
    "save_model",
]
