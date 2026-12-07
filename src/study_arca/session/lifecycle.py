"""生命周期门面。

**只存输入，不存派生值**：`suspended_at` → suspended；否则 active。派生值不落卡。
四级实体共用一份实现（:mod:`study_arca.entity.lifecycle`）。
"""

from __future__ import annotations

from ..entity.errors import LifecycleError
from ..entity.lifecycle import (
    LIFECYCLE_VALUES,
    derive,
    is_suspended,
    lifecycle_inputs,
    resume,
    suspend,
    suspended_note,
    with_resumed,
    with_suspended,
)

__all__ = [
    "LIFECYCLE_VALUES",
    "LifecycleError",
    "derive",
    "is_suspended",
    "lifecycle_inputs",
    "resume",
    "suspend",
    "suspended_note",
    "with_resumed",
    "with_suspended",
]
