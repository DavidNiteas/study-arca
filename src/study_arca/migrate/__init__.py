"""源工作区 → v1 迁移工具。

模块分工：

- :mod:`.v0` —— 读取器：``scan`` 产出 ``sa.v0-snapshot/1``（只枚举，不解释）；
- :mod:`.v0.rules` —— 映射规则表（type → 谱系/标签/形态 + 语义理由）；
- :mod:`.plan` —— ``plan`` 产出 ``sa.migration-plan/1``（待用户确认的分组方案）；
- :mod:`.apply` —— ``apply`` 执行方案并产出 ``sa.migration-report/1``；
- :mod:`.alias` —— M2 legacy alias 注册表（v0 ID → 新引用，追加式）；
- :mod:`.preserve` —— M3 原字节子树打包（``sa.preserved-tree/1``）；
- :mod:`.report` —— 迁移报告 schema 与结构校验；
- :mod:`.fold` —— preserved 产物折叠/回填（``sa.preserved-fold/1``，1.0.2）；
- :mod:`.repair` —— 二次 apply 后 preserved alias 悬空修复（domain → v0-<domain> 树，1.0.6）；
- :mod:`.layout_v2` —— 旧页面布局 → ``__xxx__`` 薄转换器（1.4.0）；
- :mod:`.verify` —— 报告四层复验。
"""

from .alias import AliasTable, register_alias, resolve_legacy
from .apply import ApplyError, ApplyResult, apply
from .fold import (
    FOLD_FILENAME,
    FOLD_SCHEMA,
    FoldError,
    fold_preserved,
    ledger_entries_by_label,
    ledger_folded_file_ids,
    load_fold_ledger,
    restore_preserved,
)
from .layout_v2 import LayoutMigrationError, migrate_layout_v2
from .plan import MigrationPlan, plan
from .preserve import preserve_tree
from .repair import RepairError, repair_aliases
from .report import validate_report
from .v0 import ScanResult, scan
from .verify import VerifyError, report_lines, verify_report

__all__ = [
    "AliasTable",
    "ApplyError",
    "ApplyResult",
    "FOLD_FILENAME",
    "FOLD_SCHEMA",
    "FoldError",
    "LayoutMigrationError",
    "MigrationPlan",
    "ScanResult",
    "VerifyError",
    "RepairError",
    "apply",
    "fold_preserved",
    "ledger_entries_by_label",
    "ledger_folded_file_ids",
    "load_fold_ledger",
    "migrate_layout_v2",
    "plan",
    "preserve_tree",
    "register_alias",
    "repair_aliases",
    "report_lines",
    "resolve_legacy",
    "restore_preserved",
    "scan",
    "validate_report",
    "verify_report",
]
