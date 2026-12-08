"""pytest 路径注入 + 测试进程专用旁路。

产品测试已迁至开发仓（tests-product/），产品源码在 ../study-arca/src。
注入顺序：产品 src 优先；联邦根 D-118 模式（第三方依赖从产品 venv 注入）由
federation.json 的 env/PYTHONPATH 兜底。本 conftest 保证从任意 cwd 直跑也成立。

SF-3：每个用例的 `new_project` 都会真的跑一次 pre-commit hook 子进程（约 0.8s）。
这里为**测试进程**默认打开 `SA_TEST_NO_HOOKS=1`（只在 `version_control._commit`
里生效，提交走 `--no-verify`）；生产路径不设置该变量，行为完全不变。需要真 hook 的
用例（test_hook / test_blob_transport）用直接 `git commit`，不经过该旁路，照常验证。
"""

import os
import sys
from pathlib import Path

# 测试进程专用：跳过 ensure_project_git 内部提交的 hook 子进程（见 version_control）
os.environ.setdefault("SA_TEST_NO_HOOKS", "1")

PRODUCT = Path(__file__).resolve().parents[1]
SRC = PRODUCT / "src"
for candidate in (SRC,):
    if str(candidate) not in sys.path and candidate.is_dir():
        sys.path.insert(0, str(candidate))
