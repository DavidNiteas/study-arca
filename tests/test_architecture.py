"""架构约束测试（P2.1 任务⑤）：包边界与改名残留。

断言：

1. `study_arca` 全模块**禁 import `arca_forge`**（分层铁律：业务层不直连形态层）；
2. 允许 `study_arca → arca_wiki`（本批引入的承载层依赖）；
3. 全仓无 `from sa` / `import sa` 残留（`src/sa` → `src/study_arca` 改名验收）。
"""

import ast
import re
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1]
SRC = PRODUCT / "src"
PACKAGE = SRC / "study_arca"
IGNORE_PARTS = {"__pycache__", ".venv", ".pytest_cache", "build", "dist"}

#: 旧 import 名残留模式（`from sa` / `import sa`；不匹配 `sa.xxx/1` 这类 schema 字面量）
LEGACY_IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+sa\b")


def _python_files(root: Path):
    for path in root.rglob("*.py"):
        if any(part in IGNORE_PARTS for part in path.parts):
            continue
        yield path


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def _touched_module(module: str) -> str:
    """归一化到顶层包名：`arca_forge.protocol` → `arca_forge`。"""

    return module.split(".", 1)[0]


class PackageBoundaryTests(unittest.TestCase):
    def test_study_arca_never_imports_arca_forge(self):
        offenders = []
        for path in _python_files(PACKAGE):
            for module in _imported_modules(path):
                if _touched_module(module) == "arca_forge":
                    offenders.append(f"{path.relative_to(PRODUCT).as_posix()} imports {module}")
        self.assertEqual(offenders, [], "业务层禁止 import arca_forge（分层铁律 §2）")

    def test_study_arca_may_import_arca_wiki(self):
        # 反向守卫：确认本批确实接通了承载层（防止「测试永远绿」的空断言）
        modules = set()
        for path in _python_files(PACKAGE):
            modules.update(_touched_module(module) for module in _imported_modules(path))
        self.assertIn("arca_wiki", modules, "承载层依赖应经 arca_wiki 公开 API 接入")

    def test_arca_module_does_not_spawn_subprocesses(self):
        # 任务③：Python API 直调 arca_wiki，禁子进程调 aw CLI
        arca_module = PACKAGE / "arca.py"
        self.assertTrue(arca_module.is_file())
        tree = ast.parse(arca_module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertNotIn("subprocess", {alias.name for alias in node.names})
            if isinstance(node, ast.ImportFrom) and node.module == "subprocess":
                self.fail("arca.py 不得 import subprocess（禁子进程调 aw CLI）")

    def test_session_package_does_not_spawn_subprocesses(self):
        # P2.2：session 包同样只经 arca_wiki 公开 API 触达底座
        offenders = []
        for path in _python_files(PACKAGE / "session"):
            for module in _imported_modules(path):
                if _touched_module(module) == "subprocess":
                    offenders.append(path.name)
        self.assertEqual(offenders, [], "session 包不得使用子进程")

    def test_network_package_touches_wiki_only_through_substrate(self):
        # P2.3：network 包触 arca_wiki 只经单一入口模块 _substrate.py
        package = PACKAGE / "network"
        self.assertTrue(package.is_dir())
        offenders = []
        for path in _python_files(package):
            if path.name == "_substrate.py":
                continue
            for module in _imported_modules(path):
                top = _touched_module(module)
                if top in {"arca_wiki", "arca_forge"}:
                    offenders.append(f"{path.name} imports {module}")
        self.assertEqual(
            offenders, [], "network 包除 _substrate.py 外不得直接 import arca_wiki（分层铁律）"
        )
        # 反向守卫：_substrate.py 确实接通了承载层（防止空断言）
        substrate = _imported_modules(package / "_substrate.py")
        self.assertIn("arca_wiki", {_touched_module(module) for module in substrate})

    def test_network_package_does_not_spawn_subprocesses(self):
        offenders = []
        for path in _python_files(PACKAGE / "network"):
            for module in _imported_modules(path):
                if _touched_module(module) == "subprocess":
                    offenders.append(path.name)
        self.assertEqual(offenders, [], "network 包不得使用子进程")


class RenameResidueTests(unittest.TestCase):
    def test_no_legacy_sa_import_residue(self):
        offenders = []
        for root in (SRC, PRODUCT / "scripts", PRODUCT / "tests", PRODUCT):
            if not root.is_dir():
                continue
            candidates = [root / "conftest.py"] if root == PRODUCT else []
            candidates.extend(_python_files(root))
            for path in candidates:
                if not path.is_file():
                    continue
                for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if LEGACY_IMPORT_RE.match(line):
                        offenders.append(
                            f"{path.relative_to(PRODUCT).as_posix()}:{lineno}: {line.strip()}"
                        )
        self.assertEqual(offenders, [], "改名为 study_arca 后不得残留旧 import `sa`")

    def test_old_package_directory_is_gone(self):
        self.assertFalse((SRC / "sa").exists(), "src/sa 应已改名为 src/study_arca")
        self.assertTrue((SRC / "study_arca" / "__init__.py").is_file())


if __name__ == "__main__":
    unittest.main()
