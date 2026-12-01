"""生命周期门面（P2.5：实现已上提 :mod:`study_arca.entity.lifecycle`，此处再导出）。

**只存输入，不存派生值**（无闭合判据）：`archived_at` → archived；否则
`suspended_at` → suspended；否则 active。派生值不落卡。

P3.2 起同一模块还提供**操作面**（受管写卡）：`suspend` / `resume` /
`archive_inputs` / `clear_archive_inputs`——四级实体共用一份实现。
"""

from __future__ import annotations

from ..entity.errors import LifecycleError
from ..entity.lifecycle import (
    LIFECYCLE_VALUES,
    archive_inputs,
    clear_archive_inputs,
    derive,
    is_archived,
    is_suspended,
    lifecycle_inputs,
    resume,
    suspend,
    suspended_note,
    with_archived,
    with_resumed,
    with_suspended,
    with_unarchived,
)

__all__ = [
    "LIFECYCLE_VALUES",
    "LifecycleError",
    "archive_inputs",
    "clear_archive_inputs",
    "derive",
    "is_archived",
    "is_suspended",
    "lifecycle_inputs",
    "resume",
    "suspend",
    "suspended_note",
    "with_archived",
    "with_resumed",
    "with_suspended",
    "with_unarchived",
]
