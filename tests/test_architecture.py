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


def _imported_targets(path: Path) -> set[str]:
    """文件 import 的目标包（解析相对 import；study_arca 内部返回子包名）。

    例：`study_arca/templates/template.py` 里 `from ..session import x` → `session`；
    `from ..entity.kinds import y` → `entity`；绝对 import 返回顶层包名。
    """

    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    base_parts = ["study_arca", *path.relative_to(PACKAGE).parent.parts]
    targets: set[str] = set()

    def add(parts: list[str]) -> None:
        if not parts:
            return
        if parts[0] == "study_arca":
            if len(parts) > 1:
                targets.add(parts[1])
        else:
            targets.add(parts[0])

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module:
                    add(node.module.split("."))
                continue
            up = node.level - 1
            prefix = base_parts[: len(base_parts) - up] if up else list(base_parts)
            add(prefix + (node.module.split(".") if node.module else []))

    return targets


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


class AppPackageBoundaryTests(unittest.TestCase):
    """A2b：app 包只有 runner.py 可启动子进程（app 代码执行 + 只读查询的单一出口）。"""

    def test_only_runner_imports_subprocess(self):
        package = PACKAGE / "app"
        self.assertTrue(package.is_dir(), "A2a 起 app 包应存在")
        offenders = []
        for path in _python_files(package):
            if path.name == "runner.py":
                continue
            for module in _imported_modules(path):
                if _touched_module(module) == "subprocess":
                    offenders.append(path.name)
        self.assertEqual(
            offenders, [], "app 包只有 runner.py 可 import subprocess"
        )
        # 反向守卫：runner.py 确实接上了 subprocess（防止空断言）
        runner_modules = {
            _touched_module(module)
            for module in _imported_modules(package / "runner.py")
        }
        self.assertIn("subprocess", runner_modules, "runner.py 应是 app 执行的唯一出口")


class TemplateLayerBoundaryTests(unittest.TestCase):
    """P3.0：模板层独立成包后的依赖方向护栏。"""

    def test_templates_package_exists(self):
        self.assertTrue(
            (PACKAGE / "templates" / "template.py").is_file(),
            "P3.0 模板机器应上提为 study_arca/templates",
        )

    def test_templates_package_does_not_import_session_or_narrative(self):
        offenders = []
        for path in _python_files(PACKAGE / "templates"):
            bad = _imported_targets(path) & {"session", "narrative"}
            for target in sorted(bad):
                offenders.append(f"{path.relative_to(PRODUCT).as_posix()} imports {target}")
        self.assertEqual(
            offenders, [], "模板层是更底层：templates 不得 import session/narrative"
        )

    def test_entity_package_does_not_import_session(self):
        # P3.0 消解 P2.5 的 entity → session 反向依赖（entity.instantiate 改 import ..templates）
        offenders = []
        imported: set[str] = set()
        for path in _python_files(PACKAGE / "entity"):
            targets = _imported_targets(path)
            imported |= targets
            for target in sorted(targets & {"session", "narrative"}):
                offenders.append(f"{path.relative_to(PRODUCT).as_posix()} imports {target}")
        self.assertEqual(offenders, [], "entity 包不得 import session/narrative（反向依赖应归零）")
        # 反向守卫：确认 entity 确实改走 templates（防止空断言）
        self.assertIn("templates", imported, "entity 应经 ..templates 取模板机器")

    def test_entity_instantiate_uses_templates_not_session(self):
        source = (PACKAGE / "entity" / "instantiate.py").read_text(encoding="utf-8")
        self.assertIn("..templates", source)
        self.assertNotIn("from ..session", source)
        self.assertNotIn("from ..session.", source)


class SubprocessEncodingTests(unittest.TestCase):
    """SF-15：`src/` 的 `subprocess` 调用要么显式 `encoding`，要么显式二进制。

    文本模式（`text=True` / `universal_newlines=True`）不给 `encoding` 会按 locale
    （本机 cp936）解码：git 输出里的 UTF-8 路径会抛 `UnicodeDecodeError` 或产生 mojibake。
    二进制模式（`text=False` / 不给 text）由调用方自行解码，属有意为之（如 `git cat-file`
    读原始字节），不算违规。
    """

    _CALLS = {"run", "check_output", "Popen", "call", "check_call"}

    def _violations(self) -> list[str]:
        offenders: list[str] = []
        for path in _python_files(SRC):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
                if name not in self._CALLS:
                    continue
                keywords = {item.arg: item.value for item in node.keywords if item.arg}
                if "encoding" in keywords:
                    continue
                for flag in ("text", "universal_newlines"):
                    value = keywords.get(flag)
                    if isinstance(value, ast.Constant) and value.value:
                        offenders.append(
                            f"{path.relative_to(PRODUCT).as_posix()}:{node.lineno}: "
                            f"{name}({flag}=True) 缺 encoding"
                        )
        return offenders

    def test_text_mode_subprocess_calls_declare_encoding(self):
        self.assertEqual(
            self._violations(),
            [],
            "文本模式 subprocess 必须显式 encoding='utf-8'（要么改 text=False 走二进制）",
        )


class RenameResidueTests(unittest.TestCase):
    def test_no_legacy_sa_import_residue(self):
        offenders = []
        for root in (SRC, PRODUCT / "tests", PRODUCT):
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

    def test_no_src_sa_path_references_in_product_tree(self):
        """P6.1 护栏：docs/templates/脚本/README 不得再引用旧包路径（防回潮）。

        P2.1 移交的 20 处 `src/sa/` 残留已在 P6.1 清零；本测试守住这条线。
        只匹配旧包路径（`src/sa/` 或 Windows 反斜杠形态），不误伤 `src/study_arca/`。
        """

        pattern = re.compile(r"src[\\/]sa(?![A-Za-z0-9_])")
        self_path = Path(__file__).resolve()
        suffixes = {".md", ".json", ".py", ".toml", ".txt", ".ps1", ".sh"}
        offenders = []
        for path in PRODUCT.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            if path.resolve() == self_path:
                continue
            if any(part in IGNORE_PARTS for part in path.parts):
                continue
            if path.parent == PRODUCT and path.name in {"DEVIATIONS.md", "RELEASE.json"}:
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, 1):
                if pattern.search(line):
                    offenders.append(
                        f"{path.relative_to(PRODUCT).as_posix()}:{lineno}: {line.strip()}"
                    )
        self.assertEqual(offenders, [], "产品树不得残留旧包路径 src/sa（P6.1 清零）")


if __name__ == "__main__":
    unittest.main()
