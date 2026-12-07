"""network 领域错误。

CLI 层把 :class:`NetworkError` 转成 `ProjectError`（退出码 2）——**语义拒绝不是崩溃**：
环、悬空端点、非法 type/rel、重复 id、网络未初始化等都属于「调用者给的东西不成立」，
必须以结构化错误拒载，而不是 traceback。
"""

from __future__ import annotations


class NetworkError(Exception):
    """推理网络业务操作被拒绝。"""


class NetworkMissingError(NetworkError):
    """网络尚未初始化（`__files__/network.json` 不存在；显式创建口径）。"""


class NetworkValidationError(NetworkError):
    """`network.json`（`arca.network/1`）结构不合法：坏 JSON、白名单外字段、环、悬空端点等。"""


class NetworkOpError(NetworkError):
    """操作原语被拒绝：重复 id、端点不存在、向已撤回节点连边、网络未初始化等。"""
