"""叙事级生命周期门面（P3.2：实现在 :mod:`study_arca.entity.lifecycle`，四级共用一份）。

叙事级与 session 同构：`suspend` / `resume` / `archive_inputs` / `clear_archive_inputs`
都接受任意实体的引用（`SessionRef` 或 `EntityRef`），不写 `if kind ==` 分支。
"""

from __future__ import annotations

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
