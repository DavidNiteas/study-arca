"""Session 元类的业务实现（P2.2）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9（Session 元类定稿）与
`research/p2-session-design.md`（§2 骨架、§4 Page 映射、§5 模板 schema 草案）。

术语链（01 §2.9.1）：**元类 → 模板 → 实例**。

- 元类（本包的不变量）：session = 摘要 + 正文（目标/进展/结论）+ 归档；
  代码对应 = :mod:`study_arca.session.card`（字段契约）+
  :mod:`study_arca.session.lifecycle`（生命周期派生）；
- 模板：元类的数据化具体形（JSON 文档 + 注册表），代码对应
  :mod:`study_arca.session.template` + :mod:`study_arca.session.registry`；
- 实例：模板的运行时存在（Page 子树 + Session 卡），代码对应
  :mod:`study_arca.session.instantiate`（模板 → Page 子树）。

本包只做 session 领域语义，**不写物理原语**（底座写入经 arca_wiki 公开 API，
见 :mod:`study_arca.session._substrate`）；收据/协议字段由 CLI 层组装。
"""

from __future__ import annotations

from .card import (
    ARCHIVE_PART,
    CARD_KEYS,
    SKELETON_PARTS,
    card_bytes,
    load_card,
    new_card,
    write_card,
)
from .errors import CardError, SessionError, TemplateError
from .lifecycle import LIFECYCLE_VALUES, derive, with_archived, with_resumed, with_suspended

__all__ = [
    "ARCHIVE_PART",
    "CARD_KEYS",
    "LIFECYCLE_VALUES",
    "SKELETON_PARTS",
    "CardError",
    "SessionError",
    "TemplateError",
    "card_bytes",
    "derive",
    "load_card",
    "new_card",
    "with_archived",
    "with_resumed",
    "with_suspended",
    "write_card",
]
