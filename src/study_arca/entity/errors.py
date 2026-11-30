"""四级实体（session/section/chapter/book）的领域错误。

P2.5 把 session 包的错误类型上提到实体层（同一批类对象，`:mod:`study_arca.session.errors`
只是再导出）：语义拒绝 ≠ 崩溃，CLI 层统一转 `ProjectError`（退出码 2）。
"""

from __future__ import annotations


class SessionError(Exception):
    """实体业务操作被拒绝（P2.2 起的统一基类；叙事级同用）。"""


class NarrativeError(SessionError):
    """叙事级（section/chapter/book）业务操作被拒绝（P2.5）。"""


class CardError(SessionError):
    """实体卡字段不合法或不可读（`arca.session/1`、`arca.section/1` 等）。"""


class TemplateError(SessionError):
    """session-like / 叙事级模板（`arca.session-template/1`）不合法、未注册或已存在。"""


class ArchiveError(SessionError):
    """归档操作被拒绝（切片内容、版本链、引用坐标等不成立）。"""


class ArchiveConflict(ArchiveError):
    """切片不可变：同版本二次写被拒（或版本链在并发写入后已前移）。"""
