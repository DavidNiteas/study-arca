"""pytest 路径注入：产品测试已迁至开发仓（tests-product/），产品源码在 ../study-arca/src。

注入顺序：产品 src 优先；联邦根 D-118 模式（第三方依赖从产品 venv 注入）由
federation.json 的 env/PYTHONPATH 兜底。本 conftest 保证从任意 cwd 直跑也成立。
"""

import sys
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1]
SRC = PRODUCT / "src"
for candidate in (SRC,):
    if str(candidate) not in sys.path and candidate.is_dir():
        sys.path.insert(0, str(candidate))
