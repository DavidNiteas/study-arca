"""生命周期派生（P2.5：实现已上提 :mod:`study_arca.entity.lifecycle`，此处再导出）。

**只存输入，不存派生值**（无闭合判据）：`archived_at` → archived；否则
`suspended_at` → suspended；否则 active。派生值不落卡。
"""

from __future__ import annotations

from ..entity.lifecycle import (
    LIFECYCLE_VALUES,
    derive,
    is_archived,
    is_suspended,
    lifecycle_inputs,
    with_archived,
    with_resumed,
    with_suspended,
)

__all__ = [
    "LIFECYCLE_VALUES",
    "derive",
    "is_archived",
    "is_suspended",
    "lifecycle_inputs",
    "with_archived",
    "with_resumed",
    "with_suspended",
]
