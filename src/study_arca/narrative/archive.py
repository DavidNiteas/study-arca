"""叙事级归档门面。

归档在每级**对称存在但可选**：创建实体不要求归档；`publish` 才产生切片（`vN.json`
不可变链）。归档索引常备在卡里（`{current, versions, parts}`），空表示从未发布。
"""

from __future__ import annotations

from ..entity.archive import (
    SCHEMA,
    SLICE_KEYS,
    SLICE_REQUIRED_KEYS,
    cite,
    list_slice_versions,
    publish,
    read_slice,
    revert,
    validate_slice,
    versions,
)

__all__ = [
    "SCHEMA",
    "SLICE_KEYS",
    "SLICE_REQUIRED_KEYS",
    "cite",
    "list_slice_versions",
    "publish",
    "read_slice",
    "revert",
    "validate_slice",
    "versions",
]
