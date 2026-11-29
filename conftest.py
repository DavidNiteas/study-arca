"""pytest 路径注入：study-arca 使用 src 布局，测试下沉后须能独立运行。

本仓无 pyproject 构建配置（v0 形态，P2.1 起改造），故用最小 conftest 把
``src/`` 加入 ``sys.path``——从仓根执行 ``pytest tests`` 即可直接跑通，
不依赖联邦根 build.py 的 PYTHONPATH 补丁。
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
