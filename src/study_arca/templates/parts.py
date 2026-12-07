"""模板层的 part 形态与物理目录名。

`PART_RE` 原来住在 :mod:`study_arca.entity.card`，模板层要 import 它就会形成
`templates → entity`。按依赖方向 `templates ← entity`，把它移到这里，由
`entity.card` 反过来 import（纯正则/常量，无行为）。
"""

from __future__ import annotations

import re


PART_RE = re.compile(
    r"^(abstract|archive|body|"
    r"goal|progress|conclusions|participants|survey|materials|"
    r"view-definition|view-outputs|"
    r"app-entry|app-contract|"
    r"body\.[a-z0-9][a-z0-9._-]*|extra\.[a-z0-9][a-z0-9._-]*)$"
)


RESERVED_PAGE_ENTRY_NAMES = frozenset(
    {
        "__files__",
        ".wiki",
        "__page__.json",
        "__index__.md",
        "__content__.json",
        "__index__.manual.md",
        "__record__.json",
        "__cache__",
        "__temp__",
        "__src__",
    }
)


DIRECTORY_PAGE_POLICIES = ("own-page", "sub-pages")


def part_dirname(part: str) -> str:
    """part → 物理目录基名（末段 + 文件系统安全化；与 entity.instantiate 的落目录同源）。"""

    base = part.split(".")[-1].lower()
    cleaned = re.sub(r"[^a-z0-9-]+", "-", base).strip("-")
    return cleaned or "part"
