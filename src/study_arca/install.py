"""安装期命令的后端（P5.2）：``sa agent init`` / ``sa doctor`` / ``sa docs export`` / ``sa skill inject``。

三条纪律（对上位定义「安装体验」）：

* **只桥接不复制**：skill 注入 / content_sha256 / 漂移校验一律交给 ``arca_forge`` 的
  ``af skill list|inject|verify`` 原语（P3.3 W2 已打通 ``--from <package>``），产品侧只读
  它的单行 JSON 回执、不复制落盘与哈希实现。选**子进程**而非 import：业务层禁止
  ``import arca_forge``（P2.1 分层铁律，``tests/test_architecture.py`` 守卫），形态层只能
  经它对外的 CLI 协议面被触达。
* **缺依赖不 traceback**：第三方库缺失 → 一行安装提示（``pip install "study-arca[<extra>]"``），
  CLI 统一转成退出码 2（见 :func:`study_arca.cli.main` 的异常收敛）。
* **幂等**：目标 skill 已注入且 content_sha256 与包内源一致 → 跳过并提示，不写盘。

可选依赖分组（``pyproject.toml`` 的 ``[project.optional-dependencies]``）与此处
:data:`EXTRAS` 必须同源演进：分组名 → 实际 import 的第三方库。

| 分组 | 实际 import | 触发点 |
|---|---|---|
| ``docx`` | ``docx``（python-docx）、``PIL``（图片宽高比） | ``docx_render.render_docx`` |
| ``pptx`` | ``pptx``（python-pptx）、``PIL``（图片定位） | ``deck.build_pptx`` |
| ``preview`` | 上面两组 + ``win32com``（pywin32，仅 Windows） | ``preview.render_powerpoint`` |
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, distribution, version as dist_version
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, Iterable, Sequence

from .resources_io import resources_root

#: 随包 agent skill（注入到 ``<工作区>/.agents/skills/``）
AGENT_SKILLS = ("presentation-design", "research-cycle", "workspace-system")
#: skill 默认源包（``--from`` 缺省值）
SKILL_PACKAGE = "study_arca"
#: forge CLI 的模块入口（``af`` 不在 PATH 时的回退：``python -m arca_forge.cli``）
AF_MODULE = "arca_forge.cli"
#: agent skill 目标子目录（相对工作区根）
AGENT_SKILLS_SUBDIR = (".agents", "skills")
#: 资源完整性基线（P5.1 包数据化后的三区文件数；P8.1 增 vtl-view 后合计 144）
RESOURCE_BASELINE = {"templates": 78, "docs": 47, "skills": 19}
#: 安装期产物 schema
SKILL_INJECT_SCHEMA = "sa.skill-inject/1"
DOCTOR_SCHEMA = "sa.doctor/1"
DOCS_EXPORT_SCHEMA = "sa.docs-export/1"


class InstallDependencyError(RuntimeError):
    """安装期命令缺少（硬/可选）依赖；CLI 转成一行提示 + 退出码 2。"""


class DocsExportConflict(RuntimeError):
    """``sa docs export`` 目标已存在同名文件且未给 ``--force``。"""

    def __init__(self, destination: Path, conflicts: Sequence[str]) -> None:
        self.destination = destination
        self.conflicts = list(conflicts)
        shown = ", ".join(self.conflicts[:5])
        more = "" if len(self.conflicts) <= 5 else f" 等 {len(self.conflicts)} 个"
        super().__init__(
            f"目标目录已有同名文件（默认不覆盖）：{destination} :: {shown}{more}；"
            "确认覆盖请加 --force"
        )


# ---------------------------------------------------------------------------
# 可选依赖分组
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtraSpec:
    """一个可选依赖分组：extras 名 + 实际 import 的（模块名, 发行名）列表。"""

    name: str
    modules: tuple[tuple[str, str], ...]

    def windows_only(self) -> bool:
        return self.name == "preview"


#: 与 ``pyproject.toml`` 的 ``[project.optional-dependencies]`` 一一对应。
EXTRAS: tuple[ExtraSpec, ...] = (
    ExtraSpec("docx", (("docx", "python-docx"), ("PIL", "pillow"))),
    ExtraSpec("pptx", (("pptx", "python-pptx"), ("PIL", "pillow"))),
    ExtraSpec(
        "preview",
        (("pptx", "python-pptx"), ("PIL", "pillow"), ("win32com", "pywin32")),
    ),
)


def pip_hint(extra: str) -> str:
    """一个分组的安装命令（提示文案的统一出口）。"""

    return f'python -m pip install "study-arca[{extra}]"'


def _module_available(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def missing_modules(spec: ExtraSpec) -> list[str]:
    """返回该分组在本机缺失的发行名（非 Windows 不要求 pywin32）。"""

    missing: list[str] = []
    for module_name, dist_name in spec.modules:
        if dist_name == "pywin32" and os.name != "nt":
            continue
        if not _module_available(module_name):
            missing.append(dist_name)
    return missing


def extra_spec(name: str) -> ExtraSpec:
    for spec in EXTRAS:
        if spec.name == name:
            return spec
    raise KeyError(name)


# ---------------------------------------------------------------------------
# 包内资源遍历
# ---------------------------------------------------------------------------


def _walk_entries(node: Traversable, prefix: str = "") -> list[tuple[str, bytes]]:
    """递归枚举 Traversable → ``(posix_relpath, bytes)``（字符序稳定）。"""

    items: list[tuple[str, bytes]] = []
    for child in sorted(node.iterdir(), key=lambda item: item.name):
        rel = f"{prefix}/{child.name}" if prefix else child.name
        if child.is_dir():
            items.extend(_walk_entries(child, rel))
        else:
            items.append((rel, child.read_bytes()))
    return items


def count_files(node: Traversable) -> int:
    """递归统计文件数（目录不存在返回 0）。"""

    if not node.is_dir():
        return 0
    total = 0
    for child in node.iterdir():
        total += count_files(child) if child.is_dir() else 1
    return total


# ---------------------------------------------------------------------------
# skill 注入（forge 原语桥接）
# ---------------------------------------------------------------------------


def _af_command() -> list[str]:
    """forge CLI 的调用命令：优先 PATH 上的 ``af``，否则用当前解释器跑模块入口。

    为什么走子进程而不是 ``import arca_forge``：业务层**禁止 import arca_forge**
    （P2.1 分层铁律，``tests/test_architecture.py`` 守卫），形态层只经 ``af`` 的
    协议回执面（单行 JSON）被触达。forge 的 CLI 回执是它对外承诺的稳定面。
    """

    executable = shutil.which("af")
    if executable:
        return [executable]
    return [sys.executable, "-m", AF_MODULE]


def af_available() -> bool:
    """forge CLI 是否可用（不 import，只看可执行文件或模块是否可定位）。"""

    if shutil.which("af"):
        return True
    try:
        return importlib.util.find_spec(AF_MODULE) is not None
    except (ImportError, ValueError):
        return False


def _af_env() -> dict[str, str]:
    """子进程环境：保证本包（``study_arca``）对 forge 子进程可导入。

    开发态常以 ``PYTHONPATH=src`` 运行；若当前工作目录被切走，相对条目会失效，
    ``af --from study_arca`` 将读不到源包。这里把本包所在目录（``src`` / site-packages）
    绝对化前置，注入/校验因此与调用者的 cwd 无关。
    """

    env = dict(os.environ)
    package_parent = str(Path(__file__).resolve().parent.parent)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        package_parent + (os.pathsep + existing if existing else "")
    )
    return env


def _af_call(*args: str) -> dict[str, Any]:
    """调 ``af`` 并解析最后一行的 JSON 回执（forge 协议：stdout 只有一行回执）。"""

    command = [*_af_command(), *args]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_af_env(),
        )
    except OSError as exc:
        raise InstallDependencyError(
            f"无法调用 forge CLI（{_af_command()[0]}）：{exc}；"
            f"重装产品包以拉齐硬依赖：python -m pip install --force-reinstall study-arca"
        ) from exc

    lines = [line for line in (completed.stdout or "").splitlines() if line.strip()]
    if not lines:
        raise InstallDependencyError(
            f"forge CLI 未产出回执（exit {completed.returncode}）："
            f"{(completed.stderr or '').strip()[-300:]}"
        )
    try:
        receipt = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise InstallDependencyError(
            f"forge CLI 回执不是 JSON（exit {completed.returncode}）：{lines[-1][:200]}"
        ) from exc
    if not isinstance(receipt, dict):
        raise InstallDependencyError(f"forge CLI 回执格式异常：{lines[-1][:200]}")
    receipt["exit_code"] = completed.returncode
    return receipt


def skill_index(package: str = SKILL_PACKAGE) -> dict[str, dict[str, Any]]:
    """``af skill list --from <package>`` → ``{name: {files, content_sha256}}``。"""

    receipt = _af_call("skill", "list", "--from", package)
    if receipt.get("status") != "ok":
        error = receipt.get("error") or {}
        raise InstallDependencyError(
            f"无法列举包内 skill（{package}）：{error.get('message') or receipt.get('status')}"
        )
    items = (receipt.get("result") or {}).get("skills") or []
    return {item["name"]: item for item in items}


def skills_dir_of(target: Path | str) -> Path:
    """工作区根 → ``<target>/.agents/skills``。"""

    return Path(target).expanduser().resolve().joinpath(*AGENT_SKILLS_SUBDIR)


def _inject_one(
    name: str,
    skills_dir: Path,
    *,
    package: str,
    force: bool,
    index: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """单个 skill 注入一条目标：injected / skipped / drift / rejected。

    判定与落盘全部交给 forge 原语（``skill verify`` / ``skill inject``）；产品侧只读回执。
    """

    dest = skills_dir / name
    if name not in index:
        return {
            "skill": name,
            "target": str(dest),
            "status": "rejected",
            "content_sha256": None,
            "detail": f"包内不存在 skill：{name}（{package}）",
        }
    source_digest = index[name]["content_sha256"]

    if dest.is_dir():
        receipt = _af_call(
            "skill", "verify", name, "--target", str(skills_dir), "--from", package
        )
        result = receipt.get("result") or {}
        recorded = result.get("content_sha256")
        if receipt.get("status") == "ok" and recorded == source_digest:
            return {
                "skill": name,
                "target": str(dest),
                "status": "skipped",
                "content_sha256": source_digest,
                "detail": "已注入且 content_sha256 一致（幂等跳过）",
            }
        if receipt.get("status") == "ok":
            # P6.2a：目标自身完好（verify 通过），但源 skill 已变化——必须能看到并重注入。
            detail = (
                f"源 skill 已变化：注入副本 {str(recorded)[:12]}… ≠ 当前源 "
                f"{source_digest[:12]}…"
            )
        else:
            error = receipt.get("error") or {}
            detail = error.get("message") or f"verify 状态 {receipt.get('status')}"
        if not force:
            return {
                "skill": name,
                "target": str(dest),
                "status": "drift",
                "content_sha256": source_digest,
                "detail": f"{detail}（未覆盖，确认覆盖请加 --force）",
            }
    elif dest.exists():
        return {
            "skill": name,
            "target": str(dest),
            "status": "rejected",
            "content_sha256": source_digest,
            "detail": "同名路径已存在且不是目录",
        }

    args = ["skill", "inject", name, "--target", str(skills_dir), "--from", package]
    if force:
        args.append("--force")
    receipt = _af_call(*args)

    if receipt.get("status") != "committed":
        error = receipt.get("error") or {}
        return {
            "skill": name,
            "target": str(dest),
            "status": "rejected",
            "content_sha256": source_digest,
            "detail": error.get("message") or f"inject 状态 {receipt.get('status')}",
        }

    result = receipt.get("result") or {}
    return {
        "skill": name,
        "target": result.get("target", str(dest)),
        "status": "injected",
        "files": result.get("files"),
        "content_sha256": result.get("content_sha256", source_digest),
        "overwritten": bool(result.get("overwritten")),
        "detail": "已写入 .forge-skill.json（content_sha256 记录在案）",
    }


def inject_skills(
    names: Iterable[str],
    targets: Iterable[Path | str],
    *,
    package: str = SKILL_PACKAGE,
    force: bool = False,
) -> dict[str, Any]:
    """把包内 skill 注入多个工作区的 ``.agents/skills/``。

    ``targets`` 是**工作区根**（自动落到 ``<root>/.agents/skills``）；幂等跳过与
    漂移拒绝语义见 :func:`_inject_one`。
    """

    forge_index = skill_index(package)
    name_list = list(names)
    target_roots = [Path(target).expanduser().resolve() for target in targets]
    records: list[dict[str, Any]] = []
    for root in target_roots:
        skills_dir = root.joinpath(*AGENT_SKILLS_SUBDIR)
        for name in name_list:
            records.append(
                _inject_one(
                    name, skills_dir, package=package, force=force, index=forge_index
                )
            )

    def _count(status: str) -> int:
        return sum(1 for record in records if record["status"] == status)

    drift = [record["skill"] for record in records if record["status"] == "drift"]
    rejected = [record["skill"] for record in records if record["status"] == "rejected"]
    payload = {
        "schema": SKILL_INJECT_SCHEMA,
        "package": package,
        "targets": [str(root) for root in target_roots],
        "skills": records,
        "injected": _count("injected"),
        "skipped": _count("skipped"),
        "drift": drift,
        "rejected": rejected,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    payload["ok"] = not drift and not rejected
    return payload


def agent_init(
    target: Path | str,
    *,
    names: Sequence[str] = AGENT_SKILLS,
    force: bool = False,
    package: str = SKILL_PACKAGE,
) -> dict[str, Any]:
    """``sa agent init``：把 3 个 agent skill 注入 ``<target>/.agents/skills/``。"""

    payload = inject_skills(names, [target], package=package, force=force)
    payload["command"] = "agent init"
    payload["workspace"] = str(Path(target).expanduser().resolve())
    return payload


# ---------------------------------------------------------------------------
# 工作区发现（--all-workspaces）
# ---------------------------------------------------------------------------


def program_workspaces(program: Path | str | None = None) -> list[Path]:
    """列出 Program 下的工作区目录（``<program>/nodes/*`` 且含 ``project.json``）。

    Program 根解析沿用产品既有顺序（``--program`` → ``SA_PROGRAM_ROOT`` → 最近祖先
    ``program.json``）；找不到根时抛 ``ProjectError``（由 CLI 转成退出码 2）。
    """

    from .project import resolve_workspace_root

    selection = resolve_workspace_root(program=program) if program else resolve_workspace_root()
    nodes = selection.path
    if not nodes.is_dir():
        return []
    return [
        path
        for path in sorted(nodes.iterdir())
        if path.is_dir() and (path / "project.json").is_file()
    ]


# ---------------------------------------------------------------------------
# 文档导出
# ---------------------------------------------------------------------------


def export_docs(
    destination: Path | str,
    *,
    lang: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """把包内 ``resources/docs/`` 导出到用户目录（保留中文名与子结构）。

    ``lang="en"`` 只导出 ``docs/en/`` 子树并**剥掉 en 前缀**（导出一个英文文档集）；
    ``lang=None/"all"`` 导出全部（含 ``en/``、``legacy/``、``presentation/``）。
    默认拒绝覆盖：任一目标文件已存在即整体报错，``--force`` 才写。
    """

    docs_root = resources_root().joinpath("docs")
    effective = "all"
    if lang in (None, "", "all"):
        source_root = docs_root
    elif lang == "en":
        source_root = docs_root.joinpath("en")
        effective = "en"
    else:
        raise ValueError(f"不支持的 --lang：{lang}（可选 all/en）")

    if not source_root.is_dir():
        raise InstallDependencyError(f"包内文档目录缺失：{source_root}")

    entries = _walk_entries(source_root)
    dest = Path(destination).expanduser()
    conflicts = [rel for rel, _ in entries if (dest / rel).exists()]
    if conflicts and not force:
        raise DocsExportConflict(dest.resolve(), conflicts)

    total_bytes = 0
    for rel, data in entries:
        target = dest.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        total_bytes += len(data)

    return {
        "schema": DOCS_EXPORT_SCHEMA,
        "destination": str(dest.resolve()),
        "lang": effective,
        "files": len(entries),
        "bytes": total_bytes,
        "overwritten": bool(conflicts),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


@dataclass
class Check:
    """一条体检项。``status`` ∈ PASS/WARN/FAIL。"""

    name: str
    status: str
    detail: str = ""
    hint: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "hint": self.hint,
        }


def _check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info >= (3, 11):
        return Check("Python 版本 ≥ 3.11", PASS, f"{version}（{sys.executable}）")
    return Check(
        "Python 版本 ≥ 3.11",
        FAIL,
        f"{version} 过低",
        "安装 Python 3.11+ 后重装：python -m pip install study-arca",
    )


def _check_forge() -> Check:
    """forge 可定位性 + 版本 + CLI 入口（不 import：业务层禁 import arca_forge）。"""

    label = "arca_forge 可导入"
    try:
        spec = importlib.util.find_spec("arca_forge")
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        return Check(
            label,
            FAIL,
            "arca_forge 不可定位（study-arca 的硬依赖缺失）",
            "重装产品包以拉齐硬依赖：python -m pip install --force-reinstall study-arca",
        )
    try:
        package_version = dist_version("study-arca-forge")
    except PackageNotFoundError:
        package_version = "?"
    cli = shutil.which("af") or f"{sys.executable} -m {AF_MODULE}"
    origin = Path(spec.origin).parent if spec.origin else "?"
    return Check(
        label,
        PASS,
        f"发行版 study-arca-forge {package_version}（{origin}）；CLI {cli}",
    )


def _check_library(label: str, module_name: str) -> Check:
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - 导入故障即 FAIL，不抛
        return Check(
            label,
            FAIL,
            f"{module_name} 不可导入：{type(exc).__name__}: {exc}",
            "重装产品包以拉齐硬依赖：python -m pip install --force-reinstall study-arca",
        )
    version = getattr(module, "__version__", "?")
    return Check(label, PASS, f"{module_name} {version}（{Path(module.__file__).parent}）")


def _check_console() -> Check:
    names = ("sa", "study-arca")
    try:
        dist = distribution("study-arca")
    except PackageNotFoundError:
        found = [name for name in names if shutil.which(name)]
        if found:
            return Check(
                "console 入口 sa / study-arca",
                PASS,
                f"PATH 上可用：{', '.join(found)}（非发行版安装形态）",
            )
        return Check(
            "console 入口 sa / study-arca",
            WARN,
            "未以发行版安装且 sa/study-arca 不在 PATH（源码态可先运行 python -m study_arca）",
            "安装后可用 console 入口：python -m pip install study-arca（开发态 -e .）",
        )
    installed = {entry.name: entry.value for entry in dist.entry_points}
    missing = [name for name in names if name not in installed]
    if missing:
        return Check(
            "console 入口 sa / study-arca",
            FAIL,
            f"发行版 study-arca {dist.version} 缺入口：{', '.join(missing)}",
            "重装产品包：python -m pip install --force-reinstall study-arca",
        )
    values = sorted({installed[name] for name in names})
    return Check(
        "console 入口 sa / study-arca",
        PASS,
        f"发行版 {dist.version} 入口 → {' / '.join(values)}",
    )


def _check_resources(baseline: dict[str, int]) -> Check:
    root = resources_root()
    actual = {area: count_files(root.joinpath(area)) for area in baseline}
    expected_total = sum(baseline.values())
    actual_total = sum(actual.values())
    diffs = [
        f"{area} {actual[area]}/{baseline[area]}"
        for area in baseline
        if actual[area] != baseline[area]
    ]
    if not diffs:
        detail = "、".join(f"{area} {actual[area]}" for area in baseline)
        return Check("包内资源完整性", PASS, f"{detail}（合计 {actual_total}）")
    return Check(
        "包内资源完整性",
        FAIL,
        f"文件数不符：{'；'.join(diffs)}（合计 {actual_total}/{expected_total}）",
        "重装产品包：python -m pip install --force-reinstall study-arca",
    )


def _check_extra(spec: ExtraSpec) -> Check:
    missing = missing_modules(spec)
    label = f"可选依赖 [{spec.name}]"
    wanted = "、".join(dist for _, dist in spec.modules)
    if not missing:
        return Check(label, PASS, f"已安装（{wanted}）")
    note = "（仅 Windows 需要 pywin32）" if spec.windows_only() and os.name != "nt" else ""
    return Check(
        label,
        WARN,
        f"缺 {'、'.join(missing)}{note}；对应功能不可用，其它命令不受影响",
        pip_hint(spec.name),
    )


def _check_skill_drift(target: Path | str | None) -> Check:
    """已注入 skill（含 ``.forge-skill.json``）的漂移抽检，经 ``af skill verify``。"""

    root = skills_dir_of(target or Path.cwd())
    existing = [
        name
        for name in AGENT_SKILLS
        if (root / name / ".forge-skill.json").is_file()
    ]
    if not existing:
        return Check("agent skill 漂移抽检", PASS, f"无已注入 skill（{root}），跳过")
    if not af_available():
        return Check("agent skill 漂移抽检", WARN, "forge CLI 不可用，跳过")
    drifted: list[str] = []
    for name in existing:
        try:
            receipt = _af_call(
                "skill", "verify", name, "--target", str(root), "--from", SKILL_PACKAGE
            )
        except InstallDependencyError as exc:
            return Check("agent skill 漂移抽检", WARN, f"verify 调用失败，跳过：{exc}")
        if receipt.get("status") != "ok":
            error = receipt.get("error") or {}
            drifted.append(f"{name}:{error.get('code') or receipt.get('status')}")
    if drifted:
        return Check(
            "agent skill 漂移抽检",
            WARN,
            f"{len(drifted)}/{len(existing)} 个漂移：{'、'.join(drifted)}",
            "确认覆盖用户改动后重注入：sa agent init --force",
        )
    return Check("agent skill 漂移抽检", PASS, f"{len(existing)} 个 skill content_sha256 一致")


def doctor(
    target: Path | str | None = None,
    *,
    baseline: dict[str, int] | None = None,
    extras: Sequence[ExtraSpec] = EXTRAS,
) -> list[Check]:
    """跑完体检单：Python / 硬依赖 / console 入口 / 资源 / 可选依赖 / skill 漂移。"""

    checks = [
        _check_python(),
        _check_forge(),
        _check_library("arca_wiki 可导入", "arca_wiki"),
        _check_console(),
        _check_resources(dict(baseline or RESOURCE_BASELINE)),
    ]
    checks.extend(_check_extra(spec) for spec in extras)
    checks.append(_check_skill_drift(target))
    return checks


def doctor_payload(checks: Sequence[Check]) -> dict[str, Any]:
    """体检单 → 机器可读回执（``--json``）。"""

    summary = {
        "pass": sum(1 for check in checks if check.status == PASS),
        "warn": sum(1 for check in checks if check.status == WARN),
        "fail": sum(1 for check in checks if check.status == FAIL),
    }
    return {
        "schema": DOCTOR_SCHEMA,
        "checks": [check.to_dict() for check in checks],
        "summary": summary,
        "ok": summary["fail"] == 0,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
