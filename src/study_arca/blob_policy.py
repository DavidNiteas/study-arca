"""文本 / blob 分类器（version-chain 01 §2.7，M2-A）。

**单一实现**：附件保存路径（`entity.attach_file` → `_substrate.put_file`）与（M2-B 的）
git hook 都调用这里，判定口径不分叉。

三层判据，逐层收口（顺序不可换）：

1. **类型硬拒**：已知 blob 扩展名（文档 / 图片 / 压缩包 / 音视频 / 可执行 / 字体 /
   数据库等）→ `blob`（**与内容无关**；`.pdf` 即使内容是可读 ASCII 也按 blob 处理）；
2. **内容嗅探**：检出 NUL 字节或非法 UTF-8 → `blob`（**与扩展名无关**；`.md` 里塞
   二进制也逃不掉）；
3. **大小阈值**：文本超过阈值 → `large_text`（**不是 blob**；未在
   `.arca/large-text.json` 注册则拒绝提交，见 :mod:`study_arca.large_text`）。

空文件、无扩展名、短文本都判 `text`；`.md/.json/.py` 等正常文本不会被误判。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .refs import PROJECT_RECORD_NAME

#: 默认 large-text 阈值：1 MiB（项目级可配 `git.large_text_threshold_bytes`）
DEFAULT_LARGE_TEXT_THRESHOLD = 1 << 20

KIND_TEXT = "text"
KIND_BLOB = "blob"
KIND_LARGE_TEXT = "large_text"

#: 已知 blob 扩展名（小写，含点）。硬拒：命中即 blob，不看内容。
BLOB_EXTENSIONS: frozenset[str] = frozenset(
    {
        # 文档
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".odt", ".ods", ".odp", ".pages", ".numbers", ".key",
        # 图片
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp",
        ".heic", ".heif", ".ico", ".psd", ".ai", ".eps", ".svg", ".raw",
        ".cr2", ".nef",
        # 压缩包 / 镜像
        ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",
        ".zst", ".lz4", ".cab", ".iso", ".dmg",
        # 音视频
        ".mp3", ".wav", ".flac", ".aac", ".ogg", ".oga", ".m4a", ".wma",
        ".opus", ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv",
        ".m4v", ".mpg", ".mpeg", ".3gp",
        # 可执行 / 库 / 打包产物
        ".exe", ".dll", ".so", ".dylib", ".bin", ".msi", ".apk", ".ipa",
        ".jar", ".war", ".class", ".o", ".a", ".lib", ".pdb", ".app",
        ".deb", ".rpm", ".wasm",
        # 字体
        ".ttf", ".otf", ".woff", ".woff2", ".eot",
        # 数据库 / 二进制数据
        ".db", ".sqlite", ".sqlite3", ".mdb", ".accdb", ".parquet",
        ".feather", ".arrow", ".h5", ".hdf5", ".npy", ".npz", ".pkl",
        ".pickle", ".mat",
    }
)


@dataclass(frozen=True)
class Classification:
    """一次分类结果。"""

    kind: str
    reason: str
    detected_ext: str
    size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "reason": self.reason,
            "detected_ext": self.detected_ext,
            "size": self.size,
        }


def _extension(name: str | Path) -> str:
    return Path(str(name)).suffix.lower()


def classify(
    name: str | Path,
    data: bytes,
    *,
    threshold_bytes: int = DEFAULT_LARGE_TEXT_THRESHOLD,
) -> Classification:
    """按 §2.7 三层判据分类 `data`（`name` 只用于取扩展名，不读盘）。"""

    payload = bytes(data)
    ext = _extension(name)
    size = len(payload)

    if ext in BLOB_EXTENSIONS:
        return Classification(KIND_BLOB, "known_blob_extension", ext, size)
    if b"\x00" in payload:
        return Classification(KIND_BLOB, "nul_byte", ext, size)
    try:
        payload.decode("utf-8")
    except UnicodeDecodeError:
        return Classification(KIND_BLOB, "invalid_utf8", ext, size)
    if size > int(threshold_bytes):
        return Classification(KIND_LARGE_TEXT, "over_threshold", ext, size)
    return Classification(KIND_TEXT, "text", ext, size)


def classify_path(
    path: str | Path,
    *,
    threshold_bytes: int = DEFAULT_LARGE_TEXT_THRESHOLD,
) -> Classification:
    """读文件后分类（供 hook / CLI 使用；大文件会被整体读入）。"""

    source = Path(path)
    return classify(source, source.read_bytes(), threshold_bytes=threshold_bytes)


# ---------------------------------------------------------------------------
# 项目级配置
# ---------------------------------------------------------------------------


def _load_mapping(path: Path) -> Mapping[str, Any] | None:
    if not path.is_file():
        return None
    try:
        # `utf-8-sig`：带 BOM 的 `__record__.json` 同样读得出（SF-16 口径；无 BOM 时等价）
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, Mapping) else None


def git_settings(project_root: Path | str) -> dict[str, Any]:
    """读项目级 `git.*` 配置：`project.json` 优先，其次 `__record__.json`。"""

    root = Path(project_root)
    for name in ("project.json", PROJECT_RECORD_NAME):
        data = _load_mapping(root / name)
        if data is None:
            continue
        git = data.get("git")
        if isinstance(git, Mapping):
            return dict(git)
    return {}


def large_text_threshold(project_root: Path | str) -> int:
    """`git.large_text_threshold_bytes`；非法 / 缺省 → `DEFAULT_LARGE_TEXT_THRESHOLD`。"""

    value = git_settings(project_root).get("large_text_threshold_bytes")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return DEFAULT_LARGE_TEXT_THRESHOLD


__all__ = [
    "BLOB_EXTENSIONS",
    "Classification",
    "DEFAULT_LARGE_TEXT_THRESHOLD",
    "KIND_BLOB",
    "KIND_LARGE_TEXT",
    "KIND_TEXT",
    "classify",
    "classify_path",
    "git_settings",
    "large_text_threshold",
]
