#!/usr/bin/env python
"""sa 旧入口（已弃用）：保留转发以兼容既有脚本，正式入口为 console script ``sa``。"""

from __future__ import annotations

import sys
from pathlib import Path

print(
    "sa: scripts/sa.py 已弃用（P5.1 包数据化），请改用 `sa`（pipx/pip 安装）或 "
    "`python -m study_arca`；本壳仅保留转发。",
    file=sys.stderr,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from study_arca.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
