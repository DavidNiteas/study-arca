"""按 **commit** 读取项目文本/blob 的能力（version-chain M3-B）。

引用单位从「归档切片」改为「项目 git 的 commit」。本模块只读 git 对象库（
`git ls-tree` / `git cat-file` / `git show`），**不 checkout、不改工作树**，
供 cite / fork / report 共用，避免各处各写一套。

关键概念
--------
- `text_tree_hash(commit)`：commit 下**受跟踪文本文件**（排除 `**/__files__/objects/`、
  报告派生目录、`**/__cache__/`、`**/__temp__/`、`.arca/logs/`）按 `path` 排序后：
  `sha256("\n".join(f"{path}\\0{blob_sha}"))`。
- `blobs_at(commit)`：读 commit 下所有 `**/__files__/manifest.json` 的 `storage=objects`
  条目，逐项查**本地**对象区 → `present | folded | missing`；`folded` 只认当前
  `folds.json` 的**可信 drop**（`keep` 不算折叠）。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from . import refs
from .tempdirs import is_cache_or_temp_path
from .version_control import is_objects_path
from arca_wiki.adapters.filesystem.layout import FILES_DIR, OBJECTS_DIR_NAME


class CommitReaderError(RuntimeError):
    """commit 不可达 / 不是 git 仓库 / git 调用失败。"""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=False,
    )


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def is_git_repo(root: str | Path) -> bool:
    path = Path(root)
    return (path / ".git").exists() or (path / ".git").is_file()


def head_commit(root: str | Path) -> str | None:
    result = _git(Path(root), "rev-parse", "--verify", "HEAD^{commit}")
    if result.returncode != 0:
        return None
    return _decode(result.stdout).strip() or None


def resolve_commit(root: str | Path, rev: str) -> str | None:
    if not isinstance(rev, str) or not rev.strip():
        return None
    result = _git(Path(root), "rev-parse", "--verify", f"{rev.strip()}^{{commit}}")
    if result.returncode != 0:
        return None
    return _decode(result.stdout).strip() or None


def _tree(root: Path, commit: str) -> list[tuple[str, str, str]]:
    """`[(path, blob_sha, mode)]`（只含 blob，不含 tree）。"""

    result = _git(root, "ls-tree", "-r", "-z", "--full-tree", commit)
    if result.returncode != 0:
        raise CommitReaderError(
            f"无法读取 commit {commit}：{_decode(result.stderr).strip()}"
        )
    entries: list[tuple[str, str, str]] = []
    for record in result.stdout.split(b"\0"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        fields = meta.split(b" ")
        if len(fields) != 3:
            continue
        mode, kind, sha = fields
        if kind != b"blob":
            continue
        entries.append((_decode(path), sha.decode("ascii"), mode.decode("ascii")))
    return entries


def _is_report_derived(path: str) -> bool:
    parts = [part.casefold() for part in PurePosixPath(path.replace("\\", "/")).parts]
    for index, part in enumerate(parts):
        # `report/<id>/(plans|previews|artifacts)`：这一段同时覆盖
        # 新布局 `__files__/report/<id>/…` 与旧顶层 `report/<id>/…`（旧布局 commit 已
        # 由 is_legacy_layout 标 unreadable，但 text_tree_hash 仍可能被调用，保留此口径
        # 可避免哈希漂移）。此前另有一条 `__files__` 前缀分支与之完全等价，已删。
        if part == "report":
            if index + 2 < len(parts) and parts[index + 2] in {
                "plans",
                "previews",
                "artifacts",
            }:
                return True
    return False


def _is_excluded_text(path: str) -> bool:
    normalized = path.replace("\\", "/")
    folded = normalized.casefold()
    if is_objects_path(normalized):
        return True
    if is_cache_or_temp_path(normalized):
        return True
    if folded.startswith(".arca/logs/") or "/.arca/logs/" in folded:
        return True
    return _is_report_derived(normalized)


def _index(root: Path, commit: str) -> dict[str, str]:
    return {path: sha for path, sha, _mode in _tree(root, commit)}


def read_blob(root: str | Path, commit: str, path: str) -> bytes | None:
    root_path = Path(root)
    index = _index(root_path, commit)
    sha = index.get(path)
    if sha is None:
        return None
    result = _git(root_path, "cat-file", "blob", sha)
    if result.returncode != 0:
        return None
    return result.stdout


def read_path(root: str | Path, commit: str, path: str) -> bytes | None:
    """按 commit 读取一个文本/任意 blob 的字节（不 checkout）。"""

    return read_blob(root, commit, path)


def text_entries(root: str | Path, commit: str) -> list[tuple[str, str]]:
    entries = [
        (path, sha)
        for path, sha, mode in _tree(Path(root), commit)
        if mode != "160000" and not _is_excluded_text(path)
    ]
    entries.sort(key=lambda item: item[0])
    return entries


def text_tree_hash(root: str | Path, commit: str) -> str:
    payload = "\n".join(
        f"{path}\0{sha}" for path, sha in text_entries(root, commit)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def is_legacy_layout(root: str | Path, commit: str) -> bool:
    """commit 是否使用 1.4.0 之前的旧页面布局（无 `__xxx__`）。

    判据**正判据优先，且只认页根/项目根位置**：只有当 `__page__.json` 或
    `X/__files__/manifest.json` 出现在「页根 / 项目根」时才判新布局——页根以该目录
    含正文权威（`__index__.md` / `__content__.json`）识别，项目根即空路径。

    这样既不会被新布局里正常的 `<page>/__files__/index.md`（材料索引）误判成旧
    `index.md`，也不会被旧树里恰好命名为 `__page__.json` 的材料文件（位于任意深度）
    反向抬成「新布局」——那是任意深度 basename 匹配的假阴性。

    正判据缺位时，才检查**页根深度**的旧名：根页文件（路径不含 `/`）或父目录带
    `page.json` 的 `page.json`/`index.md`/`record.json`，以及页根下 `files/manifest.json`
    / `files/network.json`。命中即视为「历史不可读」。
    """

    paths = [
        path.replace("\\", "/")
        for path, _sha, mode in _tree(Path(root), commit)
        if mode != "160000"
    ]
    path_set = set(paths)

    # 页根 / 项目根：含正文权威的目录 + 空路径（项目根）
    page_roots = {""}
    for path in paths:
        parts = path.split("/")
        if parts[-1] in {"__index__.md", "__content__.json"}:
            page_roots.add("/".join(parts[:-1]))

    for path in paths:
        parts = path.split("/")
        if parts[-1] == "__page__.json" and "/".join(parts[:-1]) in page_roots:
            return False
        if (
            len(parts) >= 2
            and parts[-2] == FILES_DIR
            and parts[-1] == "manifest.json"
            and "/".join(parts[:-2]) in page_roots
        ):
            return False

    for path in paths:
        parts = path.split("/")
        name = parts[-1]
        parent = "/".join(parts[:-1])
        is_page_root = not parent or f"{parent}/page.json" in path_set
        if name == "page.json":
            return True
        if name in {"index.md", "record.json"} and is_page_root:
            return True
        if (
            name in {"manifest.json", "network.json"}
            and len(parts) >= 2
            and parts[-2] == "files"
        ):
            page_dir = "/".join(parts[:-2])
            if not page_dir or f"{page_dir}/page.json" in path_set:
                return True
    return False


def _page_rel_for(path: str, filename: str) -> str | None:
    """`.../<page>/__files__/<filename>` → `<page>`（根页 `__files__/<filename>` → `""`）。"""

    parts = PurePosixPath(path).parts
    if len(parts) >= 2 and parts[-2] == FILES_DIR and parts[-1] == filename:
        return "/".join(parts[:-2])
    return None


def iter_manifests(root: str | Path, commit: str) -> Iterator[tuple[str, dict]]:
    """遍历 commit 内所有 `**/__files__/manifest.json`，产出 `(page_rel, manifest_dict)`。

    根页的 `__files__/manifest.json` 没有前导目录，`page_rel=""`（不能靠 `"/__files__/..."` 后缀）。
    """

    import json

    for path, sha, mode in _tree(Path(root), commit):
        if mode == "160000":
            continue
        page_rel = _page_rel_for(path, "manifest.json")
        if page_rel is None:
            continue
        data = _git(Path(root), "cat-file", "blob", sha)
        if data.returncode != 0:
            continue
        try:
            manifest = json.loads(data.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(manifest, dict):
            yield page_rel, manifest


def iter_network_files(root: str | Path, commit: str) -> Iterator[tuple[str, dict]]:
    """遍历 commit 内所有 `**/__files__/network.json`，产出 `(page_rel, network_dict)`。

    根页 `__files__/network.json` → `page_rel=""`。
    """

    import json

    for path, sha, mode in _tree(Path(root), commit):
        if mode == "160000":
            continue
        page_rel = _page_rel_for(path, "network.json")
        if page_rel is None:
            continue
        data = _git(Path(root), "cat-file", "blob", sha)
        if data.returncode != 0:
            continue
        try:
            network = json.loads(data.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(network, dict):
            yield page_rel, network


def object_entries(
    root: str | Path, commit: str
) -> list[dict[str, Any]]:
    """commit 内所有 `storage=objects` 条目（含所属 Page 与 manifest 字段）。"""

    entries: list[dict[str, Any]] = []
    for page_rel, manifest in iter_manifests(root, commit):
        files = manifest.get("files")
        if not isinstance(files, list):
            continue
        for item in files:
            if not isinstance(item, dict) or item.get("storage") != "objects":
                continue
            sha256 = str(item.get("sha256") or "")
            if not sha256:
                continue
            entries.append(
                {
                    "page": page_rel,
                    "path": str(item.get("path") or ""),
                    "sha256": sha256,
                    "size": item.get("size"),
                    "media_type": item.get("media_type"),
                    "file_id": item.get("file_id"),
                }
            )
    return entries


def _folded_drops(root: Path, page_rel: str) -> set[str]:
    try:
        from arca_wiki.adapters.filesystem import folds as wiki_folds

        return set(wiki_folds.read_folds(str(root), page_rel).trusted_drops())
    except Exception:  # noqa: BLE001 - folds 不可读时按「无折叠」处理（保守判 missing）
        return set()


def _object_present(root: Path, page_rel: str, sha256: str) -> bool:
    if not sha256 or len(sha256) < 4:
        return False
    candidate = (
        root
        / page_rel
        / FILES_DIR
        / OBJECTS_DIR_NAME
        / sha256[:2]
        / sha256[2:4]
        / sha256
    )
    return candidate.is_file()


def blob_states(root: str | Path, commit: str) -> list[dict[str, str]]:
    """每个对象条目的状态，按 sha 去重（同一 sha 取最差状态：missing > folded > present）。"""

    root_path = Path(root)
    order = {"present": 0, "folded": 1, "missing": 2}
    worst: dict[str, str] = {}
    for entry in object_entries(root_path, commit):
        page_rel = str(entry["page"])
        sha = str(entry["sha256"])
        if _object_present(root_path, page_rel, sha):
            state = "present"
        elif sha in _folded_drops(root_path, page_rel):
            state = "folded"
        else:
            state = "missing"
        current = worst.get(sha)
        if current is None or order[state] > order[current]:
            worst[sha] = state
    return [
        {"sha256": sha, "state": worst[sha]} for sha in sorted(worst)
    ]


#: 兼容 §8.1 的命名
def blobs_at(root: str | Path, commit: str) -> list[dict[str, str]]:
    return blob_states(root, commit)


def upstream_ahead(root: str | Path, commit: str) -> bool | None:
    """上游 HEAD 是否已前进（`rev-list --count <commit>..HEAD` > 0）。"""

    result = _git(Path(root), "rev-list", "--count", f"{commit}..HEAD")
    if result.returncode != 0:
        return None
    try:
        return int(_decode(result.stdout).strip() or 0) > 0
    except ValueError:
        return None


def split_ref(spec: str) -> tuple[str, str]:
    """`<project>@<commit>` → `(project, commit)`；没有 `@` 或空段即拒。"""

    if not isinstance(spec, str) or "@" not in spec:
        raise CommitReaderError(
            f"来源必须是 `<project>@<commit>`：{spec!r}"
        )
    project, _, commit = spec.rpartition("@")
    if not project.strip() or not commit.strip():
        raise CommitReaderError(
            f"来源必须是 `<project>@<commit>`（两段都非空）：{spec!r}"
        )
    return project.strip(), commit.strip()


def resolve_project(
    project_spec: str, *, space: refs.SpaceRef | None = None
) -> refs.ProjectRef:
    space_arg = space.root if isinstance(space, refs.SpaceRef) else space
    try:
        return refs.resolve_project(project_spec, space=space_arg)
    except refs.RefError as exc:
        raise CommitReaderError(f"无法解析来源项目 {project_spec!r}：{exc}") from exc


__all__ = [
    "CommitReaderError",
    "blob_states",
    "blobs_at",
    "head_commit",
    "is_git_repo",
    "is_legacy_layout",
    "iter_manifests",
    "iter_network_files",
    "object_entries",
    "read_blob",
    "read_path",
    "resolve_commit",
    "resolve_project",
    "split_ref",
    "text_entries",
    "text_tree_hash",
    "upstream_ahead",
]
