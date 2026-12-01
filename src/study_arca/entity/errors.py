"""四级实体（session/section/chapter/book）的领域错误。

P3.0：`SessionError` / `TemplateError` 的类本体上提到顶层 :mod:`study_arca.errors`
（模板层在 entity 之下，不能反向 import；两类继承关系必须保持），此处再导出。
其余实体错误定义在本模块，统一继承 `SessionError`（语义拒绝 ≠ 崩溃，CLI 转
`ProjectError`，退出码 2）。
"""

from __future__ import annotations

from ..errors import SessionError, TemplateError


class NarrativeError(SessionError):
    """叙事级（section/chapter/book）业务操作被拒绝（P2.5）。"""


class CardError(SessionError):
    """实体卡字段不合法或不可读（`arca.session/1`、`arca.section/1` 等）。"""


class LifecycleError(SessionError):
    """生命周期操作被拒绝（P3.2）：归档态优先、操作与当前状态不相容等。"""


class ArchiveError(SessionError):
    """归档操作被拒绝（切片内容、版本链、引用坐标等不成立）。"""


class ArchiveConflict(ArchiveError):
    """切片不可变：同版本二次写被拒（或版本链在并发写入后已前移）。"""


__all__ = [
    "ArchiveConflict",
    "ArchiveError",
    "CardError",
    "LifecycleError",
    "NarrativeError",
    "SessionError",
    "TemplateError",
]
