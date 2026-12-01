"""跨层共用的最小语义错误链（P3.0）。

为什么放在顶层而不是 `entity/errors.py`：模板层（:mod:`study_arca.templates`）在
`entity` 之下（依赖方向 `templates ← entity/session/narrative`），不能反向 import
`entity`；但 `TemplateError` 又必须是 `SessionError` 的子类——CLI 统一用
`except SessionError` 把语义拒绝转成 `ProjectError`（退出码 2）。这条两类的继承链
不依赖任何其它模块，放在顶层最干净：`entity.errors` 与 `templates.errors` 都从这里取。

类对象只有一份：`study_arca.errors.TemplateError is study_arca.entity.errors.TemplateError
is study_arca.session.errors.TemplateError`，历史 `except` 语义不变。
"""

from __future__ import annotations


class SessionError(Exception):
    """实体/模板语义被拒绝（P2.2 起的统一基类；四级实体与模板层共用）。"""


class TemplateError(SessionError):
    """session-like / 叙事级模板（`arca.session-template/1`）不合法、未注册或已存在。"""
