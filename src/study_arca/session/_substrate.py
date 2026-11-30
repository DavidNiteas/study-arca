"""session 底座封装门面（P2.5：实现已上提 :mod:`study_arca.entity._substrate`）。

保留 P2.2/P2.4 的模块路径（`study_arca.session._substrate`）供既有测试/调用方使用。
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
