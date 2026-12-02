"""v0 读取器（scan）。

唯一入口：``scan(fixture_root, *, project_ids=None) -> ScanResult``。

设计约束（P4.1 工单 + 01 §2.8）：
- 输入是 **fixture 根**（不是 workspace backup），按**文件系统**枚举——
  MetaEngine fixture 工作树 dirty，HEAD ≠ 字节。
- 只枚举、哈希、转存记录；不解释业务、不做语义取舍（P4.2 才做）。
- fixture 全程只读：不调用会写 ``.git`` 的 git 命令，git 身份优先读
  ``fixtures.json`` 的冻结凭证，缺失时只读 ``.git/HEAD``。
"""

from .scanner import SCHEMA, ScanResult, scan

__all__ = ["SCHEMA", "ScanResult", "scan"]
