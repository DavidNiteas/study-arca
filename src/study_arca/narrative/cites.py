"""叙事级跨级引用门面（P2.5：实现在 :mod:`study_arca.entity.cites`）。

P3.2 起同一实现还提供**修订原语**（`add` / `remove`）：卡的 `cites[]` 不再「创建期冻结」，
追加/删除都走受管写卡 + 与创建期相同的方向/存在性校验。
"""

from __future__ import annotations

from ..entity.cites import add, check, normalize, parse_specs, remove

__all__ = ["add", "check", "normalize", "parse_specs", "remove"]
