"""session 领域错误。

CLI 层把 :class:`SessionError` 转成 `ProjectError`（退出码 2，与 arca/space/project
命令同一口径）：**语义拒绝不是崩溃**——未注册模板、骨架缺失、重名落点等都属于
「调用者给的东西不成立」，不是程序缺陷。
"""

from __future__ import annotations


class SessionError(Exception):
    """session 业务操作被拒绝。"""


class CardError(SessionError):
    """Session 卡（`arca.session/1`）字段不合法或不可读。"""


class TemplateError(SessionError):
    """session-like 模板（`arca.session-template/1`）不合法、未注册或已存在。"""
