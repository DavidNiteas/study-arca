"""门面（P3.0：模板机器已上提 :mod:`study_arca.templates`，此处逐名再导出）。

P2.2 公开面保持不变：`study_arca.session.template` 下的名字仍可按原路径 import。
实现在 :mod:`study_arca.templates.template`；模板层级别无关（stl-/ntl- 同表）。
"""

from __future__ import annotations

from ..templates.errors import TemplateError
from ..templates.template import (
    DEFAULT_TITLES,
    DIRECT_CHILD_KINDS,
    DIRECTORY_PAGE_POLICIES,
    MAX_INHERITANCE_DEPTH,
    PAGE_POLICIES,
    RESERVED_PAGE_ENTRY_NAMES,
    SECTION_KEYS,
    TEMPLATE_KEYS,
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
    "MAX_INHERITANCE_DEPTH",
    "PAGE_POLICIES",
    "RESERVED_PAGE_ENTRY_NAMES",
    "SECTION_KEYS",
    "TEMPLATE_KEYS",
    "TEMPLATE_SCHEMA",
    "VERSION_RE",
    "Section",
    "Template",
    "TemplateError",
    "allowed_child_kinds",
    "filename_for",
    "latest_version",
    "merge_templates",
    "parse_extends",
    "parse_filename",
    "parse_template",
    "part_dirname",
    "section_for_part",
    "validate_skeleton",
    "validate_structure",
    "validate_sub_template_direction",
    "validate_template",
    "version_key",
]
