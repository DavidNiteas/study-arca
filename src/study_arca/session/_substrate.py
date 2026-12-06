"""session 底座封装门面。

保留/ 的模块路径（`study_arca.session._substrate`）供既有测试/调用方使用。
"""

from __future__ import annotations

from ..entity._substrate import (
    load_model,
    owner_page_id,
    rel_posix,
    require_space,
    save_model,
    snapshot_subtree,
    write_immutable,
)

__all__ = [
    "load_model",
    "owner_page_id",
    "rel_posix",
    "require_space",
    "save_model",
    "snapshot_subtree",
    "write_immutable",
]
