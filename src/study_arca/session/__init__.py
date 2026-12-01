"""Session 元类的业务实现（P2.2）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9（Session 元类定稿）与
`research/p2-session-design.md`（§2 骨架、§4 Page 映射、§5 模板 schema 草案）。

术语链（01 §2.9.1）：**元类 → 模板 → 实例**。

- 元类（本包的不变量）：session = 摘要 + 正文 + 归档（P3.1R 元类收缩：正文不再强制
  目标/进展/结论三段，三段归任务谱系特征模板 `tst-task`）；
  代码对应 = :mod:`study_arca.session.card`（字段契约）+
  :mod:`study_arca.session.lifecycle`（生命周期派生）；
- 模板：元类的数据化具体形（JSON 文档 + 注册表），代码对应
  :mod:`study_arca.templates`（P3.0 上提；本包 `template`/`registry` 为门面）；
- 实例：模板的运行时存在（Page 子树 + Session 卡），代码对应
  :mod:`study_arca.session.instantiate`（模板 → Page 子树）；
- 归档（P2.4）：可演进版本切片（`files/archive/vN.json`，不可变）+ 引用（cite → fork），
  代码对应 :mod:`study_arca.session.archive`——**发布者/引用者解耦**（01 §2.9.1）。

本包只做 session 领域语义，**不写物理原语**（底座写入经 arca_wiki 公开 API，
见 :mod:`study_arca.session._substrate`）；收据/协议字段由 CLI 层组装。
"""

from __future__ import annotations

from .card import (
    ARCHIVE_PART,
    CARD_KEYS,
    CARD_OPTIONAL_KEYS,
    CARD_REQUIRED_KEYS,
    SKELETON_PARTS,
    card_bytes,
    load_card,
    new_card,
    next_archive_version,
    with_archive_version,
    write_card,
)
from .errors import (
    ArchiveConflict,
    ArchiveError,
    CardError,
    LifecycleError,
    SessionError,
    TemplateError,
)
from .lifecycle import (
    LIFECYCLE_VALUES,
    archive_inputs,
    clear_archive_inputs,
    derive,
    resume,
    suspend,
    with_archived,
    with_resumed,
    with_suspended,
)

__all__ = [
    "ARCHIVE_PART",
    "CARD_KEYS",
    "CARD_OPTIONAL_KEYS",
    "CARD_REQUIRED_KEYS",
    "LIFECYCLE_VALUES",
    "SKELETON_PARTS",
    "ArchiveConflict",
    "ArchiveError",
    "CardError",
    "LifecycleError",
    "SessionError",
    "TemplateError",
    "archive_inputs",
    "card_bytes",
    "clear_archive_inputs",
    "derive",
    "load_card",
    "new_card",
    "next_archive_version",
    "resume",
    "suspend",
    "with_archive_version",
    "with_archived",
    "with_resumed",
    "with_suspended",
    "write_card",
]
