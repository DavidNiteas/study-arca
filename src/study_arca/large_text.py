"""large-text 注册表（version-chain 01 §2.7，M2-A）：`<project>/.arca/large-text.json`。

超阈值的**文本**（分类器判 `large_text`）默认拒绝进入版本库；显式登记后放行。注册表
本身是**文本域**，进 git（不忽略）。

条目形状（`sa.large-text/1`）：

```json
{"schema":"sa.large-text/1","entries":[
  {"path":"<项目内相对路径>","size":123,"sha256":"<64 hex>",
   "reason":"<人写说明>","registered_at":"<UTC ISO8601>"}
]}
```

校验 fail-closed：schema / 字段集 / 形状不对一律 `LargeTextError`（不静默）。同一 `path`
重新注册即 upsert（sha 变化必须重新注册，旧 sha 不再放行）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from arca_wiki import fsops

from . import blob_policy
from .project import ProjectError
from .refs import PROJECT_RECORD_NAME

REGISTRY_SCHEMA = "sa.large-text/1"
REGISTRY_REL = ".arca/large-text.json"
ENTRY_KEYS: tuple[str, ...] = ("path", "size", "sha256", "reason", "registered_at")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")

E_INVALID_LARGE_TEXT = "invalid_large_text_registry"


class LargeTextError(ProjectError):
    """注册表 / 注册动作的拒绝。`code` 是机器可判短名。"""

    def __init__(self, message: str, *, code: str = E_INVALID_LARGE_TEXT) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class LargeTextEntry:
    path: str
    size: int
    sha256: str
    reason: str
    registered_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
            "reason": self.reason,
            "registered_at": self.registered_at,
        }


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_rel_path(value: Any, index: int) -> str:
    if not isinstance(value, str) or not value:
        raise LargeTextError(f"entries[{index}] path 必须是非空字符串：{value!r}")
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise LargeTextError(f"entries[{index}] path 必须是项目内相对路径：{value!r}")
    if any(part in ("", ".", "..") for part in parts):
        raise LargeTextError(f"entries[{index}] path 含非法段：{value!r}")
    return normalized


def _parse_entry(raw: Any, index: int) -> LargeTextEntry:
    if not isinstance(raw, Mapping):
        raise LargeTextError(f"entries[{index}] 必须是对象：{type(raw).__name__}")
    missing = [key for key in ENTRY_KEYS if key not in raw]
    extra = sorted(set(raw) - set(ENTRY_KEYS))
    if missing or extra:
        raise LargeTextError(
            f"entries[{index}] 字段集不符（缺 {missing}，多 {extra}）：必须是 {list(ENTRY_KEYS)}"
        )
    path = _check_rel_path(raw["path"], index)
    size = raw["size"]
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise LargeTextError(f"entries[{index}] size 必须是非负整数：{size!r}")
    sha256 = raw["sha256"]
    if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
        raise LargeTextError(f"entries[{index}] sha256 必须是裸 64 位小写 hex：{sha256!r}")
    reason = raw["reason"]
    if not isinstance(reason, str) or not reason.strip():
        raise LargeTextError(f"entries[{index}] reason 必须是非空字符串：{reason!r}")
    registered_at = raw["registered_at"]
    if not isinstance(registered_at, str) or not registered_at:
        raise LargeTextError(f"entries[{index}] registered_at 必须是非空字符串")
    return LargeTextEntry(
        path=path, size=size, sha256=sha256, reason=reason, registered_at=registered_at
    )


def read_registry(project_root: str | Path) -> tuple[LargeTextEntry, ...]:
    """读注册表；文件不存在 → 空。非法 shape 抛 `LargeTextError`。"""

    root = str(project_root)
    try:
        data = fsops.read_guarded(root, REGISTRY_REL).data
    except fsops.PathGuardError as exc:
        if exc.code == fsops.E_PATH_MISSING:
            return ()
        raise LargeTextError(f"注册表不可读（{exc.code}）：{REGISTRY_REL}") from exc
    try:
        import json

        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise LargeTextError(f"注册表不是合法 JSON：{REGISTRY_REL}（{exc}）") from exc
    if not isinstance(payload, Mapping) or payload.get("schema") != REGISTRY_SCHEMA:
        raise LargeTextError(
            f"注册表 schema 必须是 {REGISTRY_SCHEMA}：{payload.get('schema') if isinstance(payload, Mapping) else payload!r}"
        )
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, list):
        raise LargeTextError("注册表 entries 必须是数组")
    entries = tuple(_parse_entry(item, index) for index, item in enumerate(raw_entries))
    seen: set[str] = set()
    for entry in entries:
        if entry.path in seen:
            raise LargeTextError(f"注册表 path 重复：{entry.path}")
        seen.add(entry.path)
    return entries


def write_registry(project_root: str | Path, entries: Iterable[LargeTextEntry]) -> None:
    """整表写回（受管写路径；按 path 排序，字节稳定）。"""

    ordered = sorted(entries, key=lambda item: item.path)
    payload = {
        "schema": REGISTRY_SCHEMA,
        "entries": [entry.to_dict() for entry in ordered],
    }
    # 复用 wiki 的受管写（同卷暂存 + 原子发布 + 路径防护）
    import json

    body = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fsops.write_guarded(str(project_root), REGISTRY_REL, body)


def find_project_root(start: str | Path) -> Path | None:
    """从 `start` 向上找最近的含 `__record__.json` 的项目根。"""

    current = Path(start).resolve()
    while True:
        if (current / PROJECT_RECORD_NAME).is_file():
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def _resolve_project(project: str | Path | None, candidate: Path) -> Path:
    if project is not None:
        root = Path(project).resolve()
        if not (root / PROJECT_RECORD_NAME).is_file():
            raise LargeTextError(f"不是项目根（缺 {PROJECT_RECORD_NAME}）：{root}")
        return root
    root = find_project_root(candidate.parent if candidate.suffix else candidate)
    if root is None:
        raise LargeTextError(f"无法从路径推断项目根（向上找不到 {PROJECT_RECORD_NAME}）：{candidate}")
    return root


def _relative_inside(root: Path, candidate: Path) -> str:
    resolved = candidate.resolve()
    try:
        relative = resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise LargeTextError(f"路径不在项目内：{candidate}（项目根 {root}）") from exc
    return relative.as_posix()


def register(
    path: str | Path,
    *,
    reason: str,
    project: str | Path | None = None,
    sha256: str | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    """登记一条 large-text（upsert）。

    - 文件在项目内且存在：按实际字节算 size/sha，并确认它不是 blob；
    - 文件尚不存在（例如 attach 被闸门拒绝后的预登记）：必须显式给 `sha256` + `size`。
    """

    if not isinstance(reason, str) or not reason.strip():
        raise LargeTextError("reason 不能为空（说明为什么允许这段超阈值文本进 git）")
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = (Path(project) if project is not None else Path.cwd()) / candidate
    root = _resolve_project(project, candidate)
    relative = _relative_inside(root, candidate)

    if candidate.is_file():
        payload = candidate.read_bytes()
        actual_sha = hashlib.sha256(payload).hexdigest()
        actual_size = len(payload)
        if sha256 is not None and sha256 != actual_sha:
            raise LargeTextError(f"--sha256 与文件实际摘要不符：{sha256} != {actual_sha}")
        if size is not None and int(size) != actual_size:
            raise LargeTextError(f"--size 与文件实际大小不符：{size} != {actual_size}")
        classification = blob_policy.classify(
            relative, payload, threshold_bytes=blob_policy.large_text_threshold(root)
        )
        if classification.kind == blob_policy.KIND_BLOB:
            raise LargeTextError(
                f"{relative} 被分类为 blob（{classification.reason}）：附件走 objects，无需 large-text 注册"
            )
        target_sha, target_size = actual_sha, actual_size
    else:
        if sha256 is None or size is None:
            raise LargeTextError(
                f"文件不存在，预登记必须同时给 --sha256 与 --size：{relative}"
            )
        if not _SHA256_RE.match(sha256):
            raise LargeTextError(f"--sha256 必须是裸 64 位小写 hex：{sha256!r}")
        target_size = int(size)
        if target_size < 0:
            raise LargeTextError(f"--size 必须是非负整数：{size!r}")
        target_sha = sha256

    entry = LargeTextEntry(
        path=relative,
        size=target_size,
        sha256=target_sha,
        reason=reason.strip(),
        registered_at=_now_utc(),
    )
    existing = {item.path: item for item in read_registry(root)}
    existing[relative] = entry
    write_registry(root, existing.values())
    return {
        "status": "committed",
        "command": "project large-text",
        "project_root": str(root),
        "entry": entry.to_dict(),
        "registry": REGISTRY_REL,
    }


def is_registered(project_root: str | Path, relative: str, sha256: str) -> bool:
    for entry in read_registry(project_root):
        if entry.path == relative and entry.sha256 == sha256:
            return True
    return False


def require_registered(
    project_root: str | Path,
    relative: str,
    sha256: str,
    *,
    size: int,
    threshold: int,
) -> None:
    """闸门：未注册的 large-text 直接拒绝，错误里给两条出路（含可直接执行的注册命令）。"""

    if is_registered(project_root, relative, sha256):
        return
    raise LargeTextError(
        f"超阈值文本未注册（large-text）：{relative}（{size} bytes > 阈值 {threshold}）。\n"
        "两条出路：\n"
        "  ① 若它其实是附件：改按 blob 类型提交（走 Page 自持 objects，不进 git）；\n"
        "  ② 显式登记为 large-text：\n"
        f"     sa project large-text {relative} --reason \"<为什么允许>\" "
        f"--sha256 {sha256} --size {size}",
        code="large_text_unregistered",
    )


__all__ = [
    "E_INVALID_LARGE_TEXT",
    "LargeTextEntry",
    "LargeTextError",
    "REGISTRY_REL",
    "REGISTRY_SCHEMA",
    "find_project_root",
    "is_registered",
    "read_registry",
    "register",
    "require_registered",
    "write_registry",
]
