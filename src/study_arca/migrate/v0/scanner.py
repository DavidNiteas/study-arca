"""v0 文件系统扫描器：``scan()`` 的唯一实现。

输出 ``study_arca.v0-snapshot/1``：

- ``projects[]``：项目身份（id/HEAD/dirty）、文件枚举（路径+sha256+字节+type）、
  记录级内容、容器摘要、类型计数。
- 只读：不写 fixture、不跑会写 ``.git`` 的 git 命令。
- 按**文件系统**枚举（不用 HEAD/tree）——MetaEngine dirty，HEAD ≠ 字节。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .records import extract_records
from .types import UNKNOWN, classify

SCHEMA = "sa.v0-snapshot/1"
SCANNER_NAME = "study_arca.migrate.v0"

_GIT_SKIP_DIR = ".git"
_CHUNK = 1 << 20


class ScanResult:
    """``sa.v0-snapshot/1`` 的轻量包装（dict 语义 + JSON 序列化）。"""

    def __init__(self, data: dict):
        self._data = data

    @property
    def schema(self) -> str:
        return self._data["schema"]

    def to_dict(self) -> dict:
        return self._data

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self._data, ensure_ascii=False, indent=indent)

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ScanResult schema={self.schema!r} projects={len(self._data.get('projects', []))}>"


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), size


def _walk_worktree(project_dir: Path) -> list[tuple[str, Path]]:
    """worktree 全量文件（排除任意层级 ``.git``），按 posix 相对路径排序。"""
    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(project_dir):
        dirnames[:] = sorted(d for d in dirnames if d != _GIT_SKIP_DIR)
        for filename in filenames:
            path = Path(dirpath) / filename
            rel = path.relative_to(project_dir).as_posix()
            found.append((rel, path))
    found.sort(key=lambda item: item[0])
    return found


def _read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _load_credential(fixture_root: Path) -> dict | None:
    credential_path = fixture_root / "fixtures.json"
    if not credential_path.is_file():
        return None
    data = _read_json(credential_path)
    return data if isinstance(data, dict) else None


def _credential_project(credential: dict | None, project_dir: Path) -> dict | None:
    if not credential:
        return None
    for entry in credential.get("projects", []):
        if not isinstance(entry, dict):
            continue
        entry_path = str(entry.get("path", "")).replace("\\", "/").rstrip("/")
        if entry.get("id") == project_dir.name or entry_path.split("/")[-1] == project_dir.name:
            return entry
    return None


def _read_git_head(git_dir: Path) -> tuple[str | None, str | None]:
    """只读解析 ``.git/HEAD``（不调用 git，不写任何东西）。"""
    head_file = git_dir / "HEAD"
    try:
        head = head_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None, None
    if not head.startswith("ref:"):
        return (head or None), None
    ref = head[4:].strip()
    branch = ref.split("/")[-1] if ref.startswith("refs/heads/") else None
    loose = git_dir / ref
    if loose.is_file():
        try:
            return loose.read_text(encoding="utf-8", errors="replace").strip() or None, branch
        except OSError:
            return None, branch
    packed = git_dir / "packed-refs"
    if packed.is_file():
        try:
            for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.split()
                if len(parts) == 2 and parts[1] == ref:
                    return parts[0], branch
        except OSError:
            return None, branch
    return None, branch


def _project_git(project_dir: Path, credential_project: dict | None) -> dict:
    declared = (credential_project or {}).get("git")
    if isinstance(declared, dict):
        return {
            "head": declared.get("head"),
            "branch": declared.get("branch"),
            "worktree_dirty": declared.get("worktree_dirty"),
            "status_entries": declared.get("status_entries"),
            "status_sha256": declared.get("status_sha256"),
            "source": "fixtures.json",
        }
    head, branch = _read_git_head(project_dir / ".git")
    return {
        "head": head,
        "branch": branch,
        "worktree_dirty": None,
        "status_entries": None,
        "status_sha256": None,
        "source": ".git/HEAD",
    }


def _profile(project_dir: Path, project_meta: Any) -> str:
    if isinstance(project_meta, dict) and project_meta.get("schema") == "sa.workspace/1":
        workspace_type = project_meta.get("workspace_type")
        if isinstance(workspace_type, str) and workspace_type:
            return f"modern-{workspace_type}"
        return "modern"
    if (project_dir / "research" / "cycle.json").is_file():
        return "legacy-research"
    return "legacy"


def _count(counter: dict[str, int]) -> dict[str, int]:
    return {key: counter[key] for key in sorted(counter)}


def _scan_project(project_dir: Path, relative_path: str, credential: dict | None) -> dict:
    credential_project = _credential_project(credential, project_dir)
    project_meta = _read_json(project_dir / "project.json")

    files: list[dict] = []
    for rel, path in _walk_worktree(project_dir):
        digest, size = _sha256_file(path)
        schema = project_meta.get("schema") if rel == "project.json" and isinstance(project_meta, dict) else None
        files.append(
            {
                "path": rel,
                "sha256": digest,
                "bytes": size,
                "type": classify(rel, schema=schema),
            }
        )

    records, documents = extract_records(project_dir, [item["path"] for item in files])

    type_counts: dict[str, int] = {}
    for item in files:
        type_counts[item["type"]] = type_counts.get(item["type"], 0) + 1
    record_counts: dict[str, int] = {}
    domain_counts: dict[str, int] = {}
    for item in records:
        record_counts[item["kind"]] = record_counts.get(item["kind"], 0) + 1
        domain_counts[item["domain"]] = domain_counts.get(item["domain"], 0) + 1

    return {
        "id": project_dir.name,
        "path": relative_path,
        "profile": _profile(project_dir, project_meta),
        "project_json_id": project_meta.get("id") if isinstance(project_meta, dict) else None,
        "git": _project_git(project_dir, credential_project),
        "file_count": len(files),
        "total_bytes": sum(item["bytes"] for item in files),
        "files": files,
        "type_counts": _count(type_counts),
        "records": records,
        "record_counts": _count(record_counts),
        "domain_counts": _count(domain_counts),
        "documents": documents,
        "unknown_files": [item["path"] for item in files if item["type"] == UNKNOWN],
    }


def _select_projects(fixture_root: Path, project_ids: Iterable[str] | str | None) -> list[Path]:
    candidates = sorted(
        (child for child in fixture_root.iterdir() if child.is_dir() and (child / "project.json").is_file()),
        key=lambda path: path.name,
    )
    if project_ids is None:
        return candidates
    wanted = [project_ids] if isinstance(project_ids, str) else list(project_ids)
    selected = []
    missing = []
    for project_id in wanted:
        matches = [path for path in candidates if path.name == project_id]
        if not matches:
            # 也允许按 project.json 的 id 选择
            matches = []
            for path in candidates:
                meta = _read_json(path / "project.json")
                if isinstance(meta, dict) and meta.get("id") == project_id:
                    matches.append(path)
        if matches:
            selected.extend(matches)
        else:
            missing.append(project_id)
    if missing:
        raise ValueError(f"fixture 中找不到项目: {', '.join(missing)}")
    # 保持稳定顺序并去重
    unique: dict[str, Path] = {}
    for path in selected:
        unique[str(path)] = path
    return [unique[key] for key in sorted(unique)]


def scan(fixture_root: Path | str, *, project_ids: Iterable[str] | str | None = None) -> ScanResult:
    """扫描 v0 fixture 根，返回 ``sa.v0-snapshot/1``。

    参数
    ----
    fixture_root:
        P4.0 冻结的 fixture 根（含 ``<project>/project.json`` 与可选
        ``fixtures.json``）。不是 workspace backup。
    project_ids:
        只扫指定项目（目录名或 ``project.json.id``）；``None`` 扫全部。
    """
    root = Path(fixture_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"fixture 根不存在: {root}")

    credential = _load_credential(root)
    project_dirs = _select_projects(root, project_ids)

    projects = []
    for project_dir in project_dirs:
        projects.append(_scan_project(project_dir, project_dir.name, credential))

    totals = {
        "projects": len(projects),
        "files": sum(item["file_count"] for item in projects),
        "bytes": sum(item["total_bytes"] for item in projects),
        "records": sum(len(item["records"]) for item in projects),
        "unknown_files": sum(len(item["unknown_files"]) for item in projects),
    }

    snapshot = {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scanner": {"name": SCANNER_NAME},
        "fixture_root": str(root),
        "projects": projects,
        "totals": totals,
    }
    return ScanResult(snapshot)
