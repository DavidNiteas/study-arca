"""session 领域错误（P2.5：类本体已上提 :mod:`study_arca.entity.errors`，此处再导出）。

CLI 层把 :class:`SessionError` 转成 `ProjectError`（退出码 2，与 arca/space/project
命令同一口径）：**语义拒绝不是崩溃**——未注册模板、骨架缺失、重名落点等都属于
「调用者给的东西不成立」，不是程序缺陷。
"""

from __future__ import annotations

from ..entity.errors import (
    ArchiveConflict,
    ArchiveError,
    CardError,
    LifecycleError,
    NarrativeError,
    SessionError,
    TemplateError,
)

__all__ = [
    "ArchiveConflict",
    "ArchiveError",
    "CardError",
    "LifecycleError",
    "NarrativeError",
    "SessionError",
    "TemplateError",
]
