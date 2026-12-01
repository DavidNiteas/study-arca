"""归档门面（P2.5：实现已上提 :mod:`study_arca.entity.archive`，四级共用一份）。

保留 P2.4 公开面：`publish` / `versions` / `cite` / `read_slice` / `validate_slice` /
`list_slice_versions` / `SCHEMA` / `_drift_report`（测试与历史调用方依赖）。
"""

from __future__ import annotations

from ..entity.archive import (
    SCHEMA,
    SLICE_KEYS,
    SLICE_REQUIRED_KEYS,
    _drift_report,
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
    "_drift_report",
    "cite",
    "list_slice_versions",
    "publish",
    "read_slice",
    "revert",
    "validate_slice",
    "versions",
]
