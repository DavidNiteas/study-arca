"""v0 → v1 迁移工具（P4）。

当前只提供 v0 读取器：把 v0 工作区**忠实枚举并转存**为
``study_arca.v0-snapshot/1``，不做任何业务语义判断或取舍。
语义映射（plan/apply）属于后续 P4.2。
"""

from .v0 import ScanResult, scan

__all__ = ["ScanResult", "scan"]
