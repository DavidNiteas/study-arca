"""门面（P3.0：注册表已上提 :mod:`study_arca.templates.registry`，此处逐名再导出）。

P2.2 公开面保持不变：`study_arca.session.registry.TemplateRegistry` 等仍可按原路径 import。
"""

from __future__ import annotations

from ..templates.errors import TemplateError
from ..templates.registry import (
    LEVELS,
    LEVEL_DIRNAMES,
    RegisteredTemplate,
    TemplateRegistry,
    available_versions,
    pick_latest,
)

__all__ = [
    "LEVELS",
    "LEVEL_DIRNAMES",
    "RegisteredTemplate",
    "TemplateError",
    "TemplateRegistry",
    "available_versions",
    "pick_latest",
]
