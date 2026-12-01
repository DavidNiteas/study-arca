"""统一模板层（P3.0）：元类 → 模板 → 实例 中的「模板」一级，级别无关。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.9（术语链 + 四级同构）+
`02-施工路线图.md` P3.0 行（模板继承与组合规则、跨级模板引用）。

**为什么独立成包**（P2.5 D-4/D-5 的临时分层在本批消解）：模板机器原住在
`session/` 包，`entity.instantiate` 反过来 import `session.template`，形成
`entity → session → entity` 的反向依赖。本包把模板机器上提为
`study_arca.templates`，依赖方向固定为：

```text
templates ← entity / session / narrative
```

`study_arca.session.template` / `study_arca.session.registry` 保留为门面（逐名再导出，
P2.2 公开面不变）。

模块：

- :mod:`.template`：`Template` / `Section` / `parse_template` / 继承合并 / 骨架校验；
- :mod:`.registry`：`TemplateRegistry` / `RegisteredTemplate`（两级注册、版本钉住、
  shadowing、继承解析、`effective_sha256`）；
- :mod:`.parts`：part 形态正则与物理目录名（`entity.card` 反向复用）；
- :mod:`.errors`：`TemplateError`（类本体在顶层 :mod:`study_arca.errors`）。
"""

from __future__ import annotations

from .errors import TemplateError
from .registry import (
    LEVELS,
    LEVEL_DIRNAMES,
    RegisteredTemplate,
    TemplateRegistry,
    available_versions,
    pick_latest,
)
from .template import (
    DEFAULT_TITLES,
    DIRECT_CHILD_KINDS,
    DIRECTORY_PAGE_POLICIES,
    MAX_INHERITANCE_DEPTH,
    PAGE_POLICIES,
    RESERVED_PAGE_ENTRY_NAMES,
    SECTION_KEYS,
    TEMPLATE_KEYS,
    TEMPLATE_ROLES,
    TEMPLATE_SCHEMA,
    VERSION_RE,
    Section,
    Template,
    allowed_child_kinds,
    filename_for,
    latest_version,
    merge_templates,
    parse_extends,
    parse_filename,
    parse_template,
    part_dirname,
    replace_sections,
    section_for_part,
    validate_skeleton,
    validate_structure,
    validate_sub_template_direction,
    validate_template,
    version_key,
)

__all__ = [
    "DEFAULT_TITLES",
    "DIRECT_CHILD_KINDS",
    "DIRECTORY_PAGE_POLICIES",
    "LEVELS",
    "LEVEL_DIRNAMES",
    "MAX_INHERITANCE_DEPTH",
    "PAGE_POLICIES",
    "RESERVED_PAGE_ENTRY_NAMES",
    "SECTION_KEYS",
    "TEMPLATE_KEYS",
    "TEMPLATE_ROLES",
    "TEMPLATE_SCHEMA",
    "VERSION_RE",
    "RegisteredTemplate",
    "Section",
    "Template",
    "TemplateError",
    "TemplateRegistry",
    "allowed_child_kinds",
    "available_versions",
    "filename_for",
    "latest_version",
    "merge_templates",
    "parse_extends",
    "parse_filename",
    "parse_template",
    "part_dirname",
    "pick_latest",
    "replace_sections",
    "section_for_part",
    "validate_skeleton",
    "validate_structure",
    "validate_sub_template_direction",
    "validate_template",
    "version_key",
]
