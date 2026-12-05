"""模板层的 part 形态与物理目录名（P3.0 上提，供 entity.card 反向复用）。

`PART_RE` 原来住在 :mod:`study_arca.entity.card`，模板层要 import 它就会形成
`templates → entity`。按依赖方向 `templates ← entity`，把它移到这里，由
`entity.card` 反过来 import（纯正则/常量，无行为）。
"""

from __future__ import annotations

import re

#: part 名形态：骨架部分 + 归档 + 特征段落契约的锚点（goal/progress/conclusions/
#: participants/survey/materials，P3.1R；view-definition/view-outputs，P8.1 视图谱系）
#: + `body.*`/`extra.*` 扩展命名空间。
PART_RE = re.compile(
    r"^(abstract|archive|body|"
    r"goal|progress|conclusions|participants|survey|materials|"
    r"view-definition|view-outputs|"
    r"body\.[a-z0-9][a-z0-9._-]*|extra\.[a-z0-9][a-z0-9._-]*)$"
)

#: Page 目录里的底座保留条目名：part 末段同名会让部分页写进底座自己的条目
#: （`files/` = 附属文件区；`page.json`/`index.md`/… = 页级产物；`.wiki` = 控制区）。
#: 与承载层 `arca_wiki.adapters.filesystem.layout` 的常量对齐——由
#: `test_reserved_entry_names_cover_layout_constants` 钉住，漂移即测试失败。
RESERVED_PAGE_ENTRY_NAMES = frozenset(
    {"files", ".wiki", "page.json", "index.md", "content.json", "index.manual.md"}
)

#: 需要物理目录的 page_policy（会生成 `<session>/<part 末段>/`，故受保留名约束）
DIRECTORY_PAGE_POLICIES = ("own-page", "sub-pages")


def part_dirname(part: str) -> str:
    """part → 物理目录基名（末段 + 文件系统安全化；与 entity.instantiate 的落目录同源）。"""

    base = part.split(".")[-1].lower()
    cleaned = re.sub(r"[^a-z0-9-]+", "-", base).strip("-")
    return cleaned or "part"
