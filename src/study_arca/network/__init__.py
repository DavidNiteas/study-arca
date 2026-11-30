"""推理网络元类的业务实现（P2.3）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9.2（推理网络定形）+
`02-施工路线图.md` P2.3。

- 元类不变量（代码对应校验器）：两类节点 + 两类边 + 反向 DAG + 单文件
  `files/network.json` + 跨 session 走 fork；
- :mod:`study_arca.network.model`：schema 常量、载入校验、节点/边构造；
- :mod:`study_arca.network.ops`：init / add_node / link / retract / fork；
- :mod:`study_arca.network.lint`：结构错误 + 提示 + 开放矛盾清单；
- :mod:`study_arca.network.view`：摘要 / 依据链回溯 / 矛盾清单 / 缺口清单 / 节点覆盖。

本包只做网络领域语义，**不写物理原语**（底座写入经 arca_wiki 公开 API，唯一入口是
:mod:`study_arca.network._substrate`）；收据/协议字段由 CLI 层组装。
"""

from __future__ import annotations

from .errors import (
    NetworkError,
    NetworkMissingError,
    NetworkOpError,
    NetworkValidationError,
)
from .lint import lint_network
from .model import (
    BASE_NODE_TYPES,
    EDGE_RELS,
    FILENAME,
    LOGIC_NODE_TYPES,
    NODE_TYPES,
    SCHEMA,
    collect_issues,
    load_network,
    network_bytes,
    new_network,
    validate_network,
)
from .ops import add_node, fork, init_network, link, retract
from .view import (
    contradictions_network,
    coverage_network,
    gaps_network,
    show_network,
    trace_network,
)

__all__ = [
    "BASE_NODE_TYPES",
    "EDGE_RELS",
    "FILENAME",
    "LOGIC_NODE_TYPES",
    "NODE_TYPES",
    "SCHEMA",
    "NetworkError",
    "NetworkMissingError",
    "NetworkOpError",
    "NetworkValidationError",
    "add_node",
    "collect_issues",
    "contradictions_network",
    "coverage_network",
    "fork",
    "gaps_network",
    "init_network",
    "lint_network",
    "link",
    "load_network",
    "network_bytes",
    "new_network",
    "retract",
    "show_network",
    "trace_network",
    "validate_network",
]
