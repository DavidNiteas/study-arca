"""A2b 测试夹具：真实 app session 目录（卡 + `__src__/app.json` + 入口脚本）。

本文件不是测试模块（`test_*.py` 才被 discover）。夹具只造**最少但真实**的结构：
`__files__/session.json`（卡，`features=["app"]`）与 `__src__/` 下的契约与代码；
不含页正文/模板——A2b 只测运行态与 CLI，不测 schema。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

FIXED_SESSION_ID = "app-20261208-demo"

#: 观测型入口：把 SDK 环境 / cwd / argv 写进 `SA_APP_CACHE/report.json`，
#: 顺带 import 兄弟模块以验证 `__pycache__` 不落 `__src__`，最后按 `SA_TEST_EXIT` 退出。
OBSERVER_MAIN = """\
import json
import os
import sys
from pathlib import Path

_keys = [
    "SA_APP_ID",
    "SA_APP_SESSION",
    "SA_APP_CACHE",
    "SA_APP_READONLY",
    "SA_APP_TOKEN",
    "SA_APP_PORT",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONPYCACHEPREFIX",
]
cache = Path(os.environ["SA_APP_CACHE"])
cache.mkdir(parents=True, exist_ok=True)
import helper  # noqa: E402 - 触发 sibling 模块字节码落点


def _write(name, payload):
    (cache / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


_write(
    "report.json",
    {
        "env": {key: os.environ.get(key) for key in _keys},
        "cwd": os.getcwd(),
        "argv": sys.argv[1:],
        "helper": helper.VALUE,
    },
)
sys.exit(int(os.environ.get("SA_TEST_EXIT", "0")))
"""

#: 长驻入口：后台实例测试用（被 `stop` 杀掉）。
SLEEPER_MAIN = """\
import time

time.sleep(120)
"""

HELPER_PY = "VALUE = 1\n"

#: 构建脚本（A3）：生成 `dist/app.svg`（二进制域）与 `dist/report.md`（文本域）。
BUILD_SCRIPT = """\
import os
from pathlib import Path

cache = Path(os.environ["SA_APP_CACHE"])
dist = cache / "dist"
dist.mkdir(parents=True, exist_ok=True)
(dist / "app.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg"><text>demo</text></svg>\\n',
    encoding="utf-8",
)
(dist / "report.md").write_text("# 构建报告\\n\\n- ok\\n", encoding="utf-8")
print("build done")
"""

#: 非零退出：验证 build 回执的 exit_code 透传（`SA_TEST_EXIT` 复用同一变量口径）。
BUILD_SCRIPT_FAIL = """\
import os
import sys

print("build failed", file=sys.stderr)
sys.exit(int(os.environ.get("SA_TEST_EXIT", "3")))
"""

#: 什么都不产出：验证产物缺失 → 失败。
BUILD_SCRIPT_EMPTY = "print('nothing')\n"

DEFAULT_ARTIFACTS = [
    {"path": "dist/app.svg", "publish": True, "media_type": "image/svg+xml", "publish_as": "app.svg"},
    {"path": "dist/report.md", "publish": True, "media_type": "text/markdown", "publish_as": "report.md"},
]


def contract_data(
    session_id: str,
    *,
    command: list[str] | None = None,
    cwd: str = ".",
    capabilities: list[str] | None = None,
    build: dict | None = None,
    artifacts: list[dict] | None = None,
) -> dict:
    data = {
        "schema": "sa.app/1",
        "app_id": session_id,
        "entry": {"kind": "python", "command": command or ["python", "main.py"], "cwd": cwd},
        "write_scope": "cache-only",
    }
    if capabilities:
        data["capabilities"] = capabilities
    if build is not None:
        data["build"] = build
    if artifacts is not None:
        data["artifacts"] = artifacts
    return data


class AppSession:
    """一个临时 app session：`<tmp>/project/<session_id>/`。"""

    def __init__(
        self,
        session_id: str = FIXED_SESSION_ID,
        *,
        main_py: str = OBSERVER_MAIN,
        command: list[str] | None = None,
        cwd: str = ".",
        features: list[str] | None = None,
    ):
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Path(self._tmp.name) / "project"
        self.session_id = session_id
        self.root = self.project / session_id
        (self.root / "__files__").mkdir(parents=True)
        card = {
            "schema": "arca.session/1",
            "session_id": session_id,
            "features": ["app"] if features is None else features,
        }
        (self.root / "__files__" / "session.json").write_text(
            json.dumps(card, ensure_ascii=False), encoding="utf-8"
        )
        self.src = self.root / "__src__"
        self.src.mkdir()
        self.write_src("main.py", main_py)
        self.write_src("helper.py", HELPER_PY)
        self.write_contract(command=command, cwd=cwd)
        self.cache = self.root / "__cache__" / session_id

    # -- 契约 / 源码 --------------------------------------------------------

    @property
    def contract_path(self) -> Path:
        return self.src / "app.json"

    def write_contract(self, **kwargs) -> None:
        command = kwargs.pop("command", None)
        if command is None:
            import sys

            command = [sys.executable, "main.py"]
        data = contract_data(self.session_id, command=command, **kwargs)
        self.contract_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def write_src(self, relative: str, text: str) -> Path:
        target = self.src / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        return target

    # -- 观测 ---------------------------------------------------------------

    def report(self) -> dict:
        return json.loads((self.cache / "report.json").read_text(encoding="utf-8"))

    def runtime_path(self) -> Path:
        return self.cache / "runtime.json"

    def cleanup(self) -> None:
        self._tmp.cleanup()
