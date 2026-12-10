"""blob 分发模式开关 + `local ⇄ lfs-swap` 迁移（blob-transport B2）。

**模式**（`__record__.json` 的顶层字段 `blob_transport`，项目级）：

============= ==========================================================================
`local`       现状：对象区 gitignored；分发靠带外拷贝（robocopy/rsync/S3）
`lfs-swap`    只把 git-lfs 当兼容 GitHub 的**传输**工具：对象路径在 git 里是 LFS 指针，
              工作树仍是每页一份**真实字节**（零去重语义不变、`st_nlink` 守卫继续生效）
`lfs-dedup`   LFS 去重（**仅 macOS / Linux 生效；Windows 不支持**）：工作树对象与 `.git/lfs`
              **共享字节**（现代 git-lfs 为 CoW 克隆，成功时 `st_nlink==1`；旧式/手工形态是
              硬链接 `st_nlink>1`）。**nlink 守卫显式关闭**由上层（arca）按页传
              `allow_hardlinks`；机制不可用的平台（含 Windows）默认拒绝切换
              （`--allow-unsupported` 可覆盖，仅用于放行既有字节共享数据）
============= ==========================================================================

读取/写入只碰项目侧车 `__record__.json`（不进 Space 语义投影）：

- :func:`read_mode`：字段缺失 → `local`（存量项目口径）；记录不可读/未知值 **fail-closed**；
- :func:`write_mode`：校验合法值后原子写回（保留其它字段与顺序）。

迁移（:func:`switch_mode`）只改工作树/索引/两个受管 dotfile 与 record，**不 commit**：

- `local → lfs-*`：`.gitattributes` 加 LFS 规则 → `.gitignore` 移除对象区忽略 →
  `git add` 对象路径（生成指针，真实字节同时进 `.git/lfs` 缓存）→ 写 record；
  切 `lfs-dedup` 前额外做 **dedup 机制实测**（同卷临时仓库 `git lfs dedup`；仅 macOS/Linux
  可用，Windows 直接拒并提示 `lfs-swap`，`--allow-unsupported` 可覆盖）；
- `lfs-swap ⇄ lfs-dedup`：属性/忽略/指针已就位，切换只改 record（`git lfs dedup` 需用户显式执行，
  回执给出提示）；
- `lfs-* → local`：`git rm --cached` 对象路径（工作树文件保留）→ `.gitattributes`
  移除 LFS 规则 → `.gitignore` 恢复对象区忽略 → 写 record。

两个方向都**幂等**：重复执行不再改动任何字节，回执 `changed=false`。指针生成后配
`git lfs prune` 回收 `.git/lfs` 缓存属于 LFS 自身运维，工具不代做。

迁移是**事务**（B2 初审 P2-1）：开始前快照三个 dotfile、索引里的对象区/dotfile 条目
与本机排除文件，任一步失败即全部还原后抛错（不会留下「record=local 但对象已按 LFS
属性入库」的半套状态）。

实现备注：git-lfs 首次把对象写进索引时，会在 `core.hooksPath`（本项目 = `.arca/hooks/`）
装自己的转发 hook；那些路径写进 `.git/info/exclude`（本机、不入库），所以版本化的
`.gitignore` 规则集合不变，`local ⇄ lfs-swap` 往返字节能对齐。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import refs, version_control

#: 合法模式（顺序即 CLI 提示顺序）
TRANSPORT_LOCAL = "local"
TRANSPORT_LFS_SWAP = "lfs-swap"
TRANSPORT_LFS_DEDUP = "lfs-dedup"
MODES: tuple[str, ...] = (TRANSPORT_LOCAL, TRANSPORT_LFS_SWAP, TRANSPORT_LFS_DEDUP)
#: 走 LFS 的模式（对象指针进 git）
LFS_MODES: tuple[str, ...] = (TRANSPORT_LFS_SWAP, TRANSPORT_LFS_DEDUP)
DEFAULT_MODE = TRANSPORT_LOCAL
#: `__record__.json` 里的字段名
FIELD = "blob_transport"

SWITCH_SCHEMA = "sa.blob-switch/1"
DEDUP_SCHEMA = "sa.blob-dedup/1"
PRUNE_SCHEMA = "sa.blob-prune/1"
#: `lfs-dedup` 的平台前提（帮助/回执/错误文案统一口径）
DEDUP_PLATFORMS = "macOS / Linux"


def _platform_label() -> str:
    """当前平台人读名（dedup 错误/帮助文案要点名平台）。"""

    if sys.platform.startswith("win"):
        return "Windows"
    if sys.platform == "darwin":
        return "macOS"
    return "Linux"
#: 一次 `git add` / `git rm` 批量传参的路径上限（Windows 命令行长度有限）
_BATCH = 200


class BlobTransportError(RuntimeError):
    """`blob_transport` 不可判定，或迁移失败（fail-closed）。"""


def _root(project: Any) -> Path:
    # 注意：`Path("C:/x").root` 是盘符根 `\`——先判路径类型，别让 getattr 命中原生属性
    if isinstance(project, (str, os.PathLike)):
        return Path(project)
    return Path(project.root)


def _record(root: Path) -> dict[str, Any]:
    try:
        return refs.read_project_record(root)
    except refs.RefError as exc:
        raise BlobTransportError(f"无法读取项目记录：{exc}") from exc


def _mode_of(record: dict[str, Any], root: Path) -> str:
    value = record.get(FIELD, DEFAULT_MODE)
    if not isinstance(value, str) or value not in MODES:
        raise BlobTransportError(
            f"{root / refs.PROJECT_RECORD_NAME} 的 {FIELD} 非法：{value!r}"
            f"（允许：{' / '.join(MODES)}）"
        )
    return value


def _read_record_text(root: Path) -> str:
    """按原字节读 `__record__.json`（`newline=""` 不做换行翻译，保真交给调用方）。

    `utf-8-sig`：**接受** BOM（手工/外部工具写过的记录仍可读），读取时把 BOM 去掉；
    写回侧 `_atomic_write_text` 固定 `utf-8`（**永不写 BOM**）——所以重写一次即去掉 BOM，
    其余字节（缩进/行尾/键序）原样保留。
    """

    with (root / refs.PROJECT_RECORD_NAME).open(
        "r", encoding="utf-8-sig", newline=""
    ) as handle:
        return handle.read()


_JSON_WS = " \t\r\n"


def _skip_ws(text: str, index: int) -> int:
    while index < len(text) and text[index] in _JSON_WS:
        index += 1
    return index


def _string_end(text: str, index: int) -> int:
    """`index` 指向开引号；返回闭引号之后的位置（未闭合 → -1）。"""

    index += 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            return index + 1
        index += 1
    return -1


def _value_end(text: str, index: int) -> int:
    """`index` 指向值首字符；返回该值 token 之后的位置（无法判定 → -1）。"""

    char = text[index]
    if char == '"':
        return _string_end(text, index)
    if char in "{[":
        depth = 0
        while index < len(text):
            char = text[index]
            if char == '"':
                index = _string_end(text, index)
                if index < 0:
                    return -1
                continue
            if char in "{[":
                depth += 1
            elif char in "}]":
                depth -= 1
                if depth == 0:
                    return index + 1
            index += 1
        return -1
    # number / true / false / null：读到分隔符为止
    while index < len(text) and text[index] not in ",}]" and text[index] not in _JSON_WS:
        index += 1
    return index


def _top_level_field_span(text: str, field: str) -> tuple[int, int] | None:
    """根对象里 `field` 的**值 token 区间** `(start, end)`。

    重复键取最后一个（与 `json.loads` 口径一致）；不是根对象/解析不了 → `None`。
    """

    index = _skip_ws(text, 0)
    if index >= len(text) or text[index] != "{":
        return None
    index += 1
    found: tuple[int, int] | None = None
    while True:
        index = _skip_ws(text, index)
        if index >= len(text) or text[index] in "},":
            break
        if text[index] != '"':
            return found
        key_end = _string_end(text, index)
        if key_end < 0:
            return found
        raw_key = text[index:key_end]
        index = _skip_ws(text, key_end)
        if index >= len(text) or text[index] != ":":
            return found
        index = _skip_ws(text, index + 1)
        if index >= len(text):
            return found
        value_end = _value_end(text, index)
        if value_end < 0:
            return found
        try:
            decoded_key = json.loads(raw_key)
        except ValueError:
            decoded_key = None
        if decoded_key == field:
            found = (index, value_end)
        index = _skip_ws(text, value_end)
        if index < len(text) and text[index] == ",":
            index += 1
            continue
        break
    return found


def _root_object_close(text: str) -> int | None:
    """根对象闭合 `}` 的下标（不是单个根对象 / 闭合后还有非空白 / 扫描不出来 → `None`）。

    **与 :func:`_top_level_field_span` 同源扫描**：跳过字符串（`_string_end`）与嵌套
    （`_value_end` 对 `{`/`[` 做配平），所以字符串值里的 `}`、嵌套对象的 `}` 都不会被
    误认成根闭合。比 `text.rfind("}")` 更严：后者只在「最后一个是根闭合」这一合法 JSON
    的巧合下成立，对尾部垃圾/多对象文本会静默定位错。

    **严格闭合（SF-18）**：闭合之后**只允许 JSON 空白**（空格 / tab / CR / LF）。出现
    任何非空白字符（`{"a":1}x`、`{"a":1}{"b":2}` 等）即返回 `None`——调用方按「无法定位」
    处理（:func:`_insert_record_field` 返回 `None`，上层回退重序列化）。此前对「合法对象 +
    尾部垃圾」直接返回首个 `}` 是隐性前提（调用点都在 `json.loads` 之后）；现在把这条前提
    变成显式判定，文本级改写永远不会在「整份文本不是单个根对象」时落地。
    """

    index = _skip_ws(text, 0)
    if index >= len(text) or text[index] != "{":
        return None
    end = _value_end(text, index)
    if end < 0:
        return None
    if _skip_ws(text, end) != len(text):
        return None
    return end - 1


def _replace_record_value(text: str, field: str, value: str) -> str | None:
    """把根对象里 `field` 的**值文本**就地替换（其余字节不动；找不到 → `None`）。"""

    span = _top_level_field_span(text, field)
    if span is None:
        return None
    start, end = span
    return text[:start] + json.dumps(value, ensure_ascii=False) + text[end:]


def _reserialize_record(
    record: dict[str, Any], original: str, field: str, value: str
) -> str:
    """极端形态兜底：重新序列化（缩进/行尾按原文，结尾换行原样）。"""

    payload = dict(record)
    payload[field] = value
    eol = _eol_for(original)
    text = json.dumps(payload, ensure_ascii=False, indent=_detect_indent(original))
    if eol != "\n":
        text = text.replace("\n", eol)
    if original.endswith("\n") or original.endswith("\r"):
        text += eol
    return text


def _write_mode_text(
    root: Path, mode: str, record: dict[str, Any] | None = None
) -> bool:
    """文本级写 `blob_transport`（已有值就地替换，缺字段插入）；返回是否改写。

    格式保真口径与 :func:`ensure_mode_field` 相同：只动目标字段这一个 token，
    缩进、行尾、键序、转义与结尾换行全部按原文保留。幂等（同值 → `False`）。
    """

    if record is None:
        record = _record(root)
    if record.get(FIELD) == mode:
        return False
    path = root / refs.PROJECT_RECORD_NAME
    original = _read_record_text(root)
    if FIELD in record:
        payload = _replace_record_value(original, FIELD, mode)
    else:
        payload = _insert_record_field(original, FIELD, mode)
    if payload is None:
        payload = _reserialize_record(record, original, FIELD, mode)
    _atomic_write_text(path, payload)
    return True


def read_mode(project: Any) -> str:
    """读项目 `blob_transport`（字段缺失 → `local`；记录不可读/未知值 fail-closed）。"""

    root = _root(project)
    return _mode_of(_record(root), root)


def write_mode(project: Any, mode: str) -> bool:
    """写项目 `blob_transport`；返回是否真的改写（幂等）。未知模式 fail-closed。"""

    root = _root(project)
    if not isinstance(mode, str) or mode not in MODES:
        raise BlobTransportError(
            f"未知 blob_transport 模式：{mode!r}（允许：{' / '.join(MODES)}）"
        )
    return _write_mode_text(root, mode)


def _detect_indent(text: str) -> str:
    """从现有多行 JSON 的一级键行反推缩进单位（tab / N 空格；无则两空格）。"""

    best: str | None = None
    for line in text.splitlines():
        stripped = line.lstrip(" \t")
        if stripped == line or not stripped.startswith('"'):
            continue
        indent = line[: len(line) - len(stripped)]
        if best is None or len(indent) < len(best):
            best = indent
    return best if best is not None else "  "


def _eol_for(text: str) -> str:
    """按原文判定行尾：含 `\\r` 即 CRLF，否则 LF（混合行尾按 CRLF，见 docstring）。"""

    return "\r\n" if "\r" in text else "\n"


def _insert_record_field(text: str, field: str, value: str) -> str | None:
    """在 JSON 对象文本的根 `}` 前插入一个字段（**文本级插入**，不动既有字节）。

    **前提**：`text` 是单个根 JSON 对象（`json.loads` 能解析）——根闭合由
    :func:`_root_object_close` 同源扫描定位（跳过字符串/嵌套，不靠 `rfind`）。
    SF-18 起该定位是**严格**的：根 `}` 之后出现任何非空白（尾部垃圾/第二个值）都会让
    :func:`_root_object_close` 返回 `None`，本函数随之返回 `None`，由上层回退重序列化。

    只改「新增字段」这一处：已有键值/转义（`\\uXXXX`）、键序、结尾换行与行尾全部原样
    保留，新字段插在闭合 `}` 前的空白之前。两种排版按**根闭合之前的前缀**判定：

    - **紧凑单行**（`prefix` 里没有换行，即正文是一行）→ 保持单行，插入 `,"k":"v"`
      （冒号后不加空格，跟紧凑原文字面风格一致）；`{…}\\n` / `{…}  \\n` / `{…}\\r\\n`
      这类「单行 + 尾随空白」同样走这条路：尾随字节原样留在闭合 `}` 之后；
    - **多行**（`prefix` 含换行）→ 插入 `,\\n<闭合缩进><缩进单位>"k": "v"`（缩进单位按
      原文反推）。

    返回新文本；定位不到根对象闭合时返回 `None`（由调用方回退到重序列化）。
    """

    close = _root_object_close(text)
    if close is None:
        return None
    prefix, suffix = text[:close], text[close:]
    body = prefix.rstrip(" \t\r\n")
    gap = prefix[len(body) :]
    separator = "" if body.endswith("{") else ","
    if "\n" not in prefix and "\r" not in prefix:
        # 紧凑单行（正文一行）：冒号后不留空格，插在闭合前的空白之前（纯插入，其余字节不动）
        key = f'{json.dumps(field, ensure_ascii=False)}:{json.dumps(value, ensure_ascii=False)}'
        return body + separator + key + gap + suffix
    eol = _eol_for(text)
    newline_at = prefix.rfind("\n")
    tail = prefix[newline_at + 1 :] if newline_at >= 0 else prefix
    closing_indent = tail if not tail.strip() else ""
    unit = _detect_indent(text)
    key = f'{json.dumps(field, ensure_ascii=False)}: {json.dumps(value, ensure_ascii=False)}'
    return body + separator + eol + closing_indent + unit + key + gap + suffix


def _atomic_write_text(path: Path, payload: str) -> None:
    """同目录 tmp + `os.replace` 原子写；`newline=""` 禁止文本层把 LF 翻成 CRLF。"""

    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def ensure_mode_field(project: Any, *, mode: str = DEFAULT_MODE) -> bool:
    """确保 `__record__.json` 含 `blob_transport` 字段。

    **只补缺**：已有该字段则完全不动（包括 `lfs-*` 等非默认值）；缺失时把
    `mode`（缺省 `local`）插到根对象末尾。

    格式保真口径（文本级插入，不整份重序列化）：

    - 既有键值、转义（含 `\\uXXXX`）与键序原样保留；**紧凑单行 JSON 保持单行**
      （插入 `,"k":"v"`，含「单行 + 尾随换行/空白」的形态：尾随字节原样留在 `}` 之后），
      只有多行记录才在新字段处另起一行；
    - 缩进：一级键行的 tab 或 2/4 空格单位保持；
    - 行尾：原文含 `\\r` 即按 CRLF、否则按 LF（混合行尾统一按 CRLF）；
    - 结尾换行：原样保留；
    - 原子写（同目录 tmp + `os.replace`，`newline=""` 不做换行翻译）。

    返回是否真的改写（幂等）。
    """

    if not isinstance(mode, str) or mode not in MODES:
        raise BlobTransportError(
            f"未知 blob_transport 模式：{mode!r}（允许：{' / '.join(MODES)}）"
        )
    root = _root(project)
    record = _record(root)
    if FIELD in record:
        return False
    path = root / refs.PROJECT_RECORD_NAME
    original = _read_record_text(root)
    payload = _insert_record_field(original, FIELD, mode)
    if payload is None:  # 极端形态兜底：重新序列化（缩进/行尾仍按原文）
        payload = _reserialize_record(record, original, FIELD, mode)
    _atomic_write_text(path, payload)
    return True


# ---------------------------------------------------------------------------
# git 侧（只在项目仓库内做 add / rm --cached，不 commit）
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git_or_raise(root: Path, *args: str) -> subprocess.CompletedProcess:
    result = _git(root, *args)
    if result.returncode != 0:
        raise BlobTransportError(
            result.stderr.strip()
            or result.stdout.strip()
            or f"git 命令失败：{' '.join(args)}"
        )
    return result


def _tracked(root: Path) -> list[str]:
    raw = _git_or_raise(root, "ls-files", "-z").stdout
    return [path for path in raw.split("\0") if path]


def _candidate_object_paths(root: Path) -> list[str]:
    """工作树里**未被忽略**的对象路径（`git ls-files -c -o --exclude-standard`）。"""

    raw = _git_or_raise(
        root, "ls-files", "-c", "-o", "--exclude-standard", "-z"
    ).stdout
    paths = [path for path in raw.split("\0") if path]
    return sorted(
        {path.replace("\\", "/") for path in paths if version_control.is_objects_path(path)}
    )


def _batches(items: list[str]) -> list[list[str]]:
    return [items[index : index + _BATCH] for index in range(0, len(items), _BATCH)]


def _require_git_lfs() -> None:
    """LFS 模式必须能真的生成指针：缺 git-lfs 直接拒（不做「静默存真实字节」）。"""

    result = subprocess.run(
        ["git", "lfs", "version"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    combined = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0 or "git-lfs" not in combined:
        raise BlobTransportError(
            "lfs-swap / lfs-dedup 需要 git-lfs：未找到可用的 `git lfs`（"
            f"{combined.strip() or result.returncode}）。先安装 git-lfs 并执行 `git lfs install`"
        )


def _git_lfs_available() -> bool:
    """`git lfs version` 是否可用（`sa blob dedup|prune` 的「不可用」回执用）。"""

    try:
        result = subprocess.run(
            ["git", "lfs", "version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return False
    combined = (result.stdout or "") + (result.stderr or "")
    return result.returncode == 0 and "git-lfs" in combined


#: dedup 机制探测的临时目录前缀（探测后必须清干净）
DEDUP_PROBE_PREFIX = ".sa-dedup-probe"
#: 机制探测的整体超时（秒）：init/add/commit/dedup 每一步各自受此上限
DEDUP_PROBE_TIMEOUT = 120


def _probe_run(
    args: list[str], cwd: Path, timeout: int
) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _remove_tree_force(path: Path) -> None:
    """删目录树；Windows 上 git 对象是只读 → 清只读位后重试，失败也尽力再试一次。"""

    def _onerror(func, target, _exc):  # type: ignore[no-untyped-def]
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        try:
            func(target)
        except OSError:
            pass

    for _attempt in range(2):
        shutil.rmtree(path, onerror=_onerror)
        if not path.exists():
            return


def probe_dedup_support(
    root: Path | str, *, timeout: int = DEDUP_PROBE_TIMEOUT
) -> dict[str, Any]:
    """同卷临时仓库实测 `git lfs dedup` 机制是否可用（不猜平台/文件系统名）。

    现代 git-lfs 的 dedup 是 **copy-on-write 克隆（reflink）**（成功时 `st_nlink == 1`），
    部分平台直接不支持（本机 Windows + NTFS：`This system does not support de-duplication.`）。
    旧式实现可能是硬链接，两种形态都算「字节共享」。唯一可靠判据是真跑一次：

    1. 在项目根下建临时目录（同卷）；`git init` + `git lfs install --local`；
    2. 放一个 `*.bin` 对象、`.gitattributes` 打 LFS 规则，`git add` + commit
       （`-c core.hooksPath=` + `--no-verify`：用户全局/模板 hook 不得让探测误报 error，
       否则 macOS/Linux 上会把可用的 dedup 误拒）；
    3. 运行 `git lfs dedup`，看退出码/输出。

    返回 `{"status": "ok"|"unsupported"|"unavailable"|"error", "returncode", "output", "elapsed_ms"}`。
    `finally` 删除整个临时目录（与硬链接探测同一「清干净」口径）。
    """

    started = time.monotonic()
    receipt: dict[str, Any] = {
        "status": "unavailable",
        "returncode": None,
        "output": [],
        "elapsed_ms": 0,
    }
    if not _git_lfs_available():
        receipt["output"] = ["未找到可用的 git / git-lfs"]
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        return receipt
    import tempfile

    try:
        probe_dir = Path(tempfile.mkdtemp(prefix=DEDUP_PROBE_PREFIX + "-", dir=str(root)))
    except OSError as exc:
        receipt.update(status="error", output=[f"无法创建探测目录：{exc}"])
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        return receipt
    steps: list[str] = []
    try:
        (probe_dir / "probe.bin").write_bytes(b"sa dedup probe\n")
        (probe_dir / ".gitattributes").write_text(
            "*.bin filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8"
        )
        plan = [
            ("init", ["git", "init", "-q"]),
            ("lfs-install", ["git", "lfs", "install", "--local"]),
            ("add", ["git", "add", "-A"]),
            (
                "commit",
                [
                    "git",
                    "-c",
                    "core.hooksPath=",
                    "-c",
                    "user.name=sa-dedup-probe",
                    "-c",
                    "user.email=sa-dedup-probe@localhost",
                    "commit",
                    "--no-verify",
                    "-q",
                    "-m",
                    "probe",
                ],
            ),
            ("dedup", ["git", "lfs", "dedup"]),
        ]
        for name, args in plan:
            result = _probe_run(args, probe_dir, timeout)
            if result is None:
                receipt.update(status="error", output=[f"{name}: 超时或无法执行"])
                return receipt
            combined = "\n".join(
                part for part in (result.stdout, result.stderr) if part
            ).strip()
            if result.returncode != 0:
                lowered = combined.lower()
                if name == "dedup" and (
                    "support de-duplication" in lowered
                    or "not supported" in lowered
                    or "not support" in lowered
                ):
                    status = "unsupported"
                else:
                    status = "error"
                receipt.update(
                    status=status,
                    returncode=result.returncode,
                    output=(steps + [f"{name}: {combined}"])[-12:],
                )
                return receipt
            steps.append(f"{name}: ok")
        receipt.update(status="ok", returncode=0, output=steps[-12:])
        return receipt
    except OSError as exc:
        receipt.update(status="error", output=[f"探测失败：{exc}"])
        return receipt
    finally:
        _remove_tree_force(probe_dir)
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)


# ---------------------------------------------------------------------------
# 按项目/按页的「允许字节共享（nlink>1）」判据（arca 侧唯一事实源 = record.json）
# ---------------------------------------------------------------------------

#: `__record__.json` 模式缓存：`{record 路径: (mtime_ns, size, mode)}`（P3-1：大 Space save 少读 JSON）
_RECORD_MODE_CACHE: dict[str, tuple[int, int, str]] = {}


def _cached_mode(project_root: Path) -> str:
    """读项目模式（带 stat 失效缓存）；记录缺失/不可读 → `local`（保守）。"""

    path = project_root / refs.PROJECT_RECORD_NAME
    try:
        info = path.stat()
    except OSError:
        return DEFAULT_MODE
    key = str(path.resolve())
    stamp = (int(getattr(info, "st_mtime_ns", 0)), int(info.st_size))
    cached = _RECORD_MODE_CACHE.get(key)
    if cached is not None and (cached[0], cached[1]) == stamp:
        return cached[2]
    try:
        mode = read_mode(project_root)
    except BlobTransportError:
        mode = DEFAULT_MODE
    _RECORD_MODE_CACHE[key] = (stamp[0], stamp[1], mode)
    return mode


def project_allows_hardlinks(project: Any) -> bool:
    """项目是否处于 `lfs-dedup`（工作树对象允许与缓存共享字节）。"""

    return _cached_mode(_root(project)) == TRANSPORT_LFS_DEDUP


#: Space 根 → 解析后路径（`Path.resolve()` 每页只做一次）
_RESOLVED_SPACE_ROOT: dict[str, Path] = {}
#: 规范目录路径 → 所属项目根（**只缓存命中**：晚建的项目不会被旧的 None 挡住）
_PAGE_PROJECT_CACHE: dict[str, Path] = {}


def _resolved_space_root(space_root: Path) -> Path:
    key = str(space_root)
    cached = _RESOLVED_SPACE_ROOT.get(key)
    if cached is not None:
        return cached
    try:
        resolved = space_root.resolve()
    except OSError:
        resolved = space_root
    _RESOLVED_SPACE_ROOT[key] = resolved
    return resolved


def _project_root_for_page(space_root: Path, page_rel: str) -> Path | None:
    """某页所在的项目根（向上找最近的有 `__record__.json` 的目录；找不到 → None）。

    **按目录 memo**（P3）：大 Space 上逐页 `Path.resolve()` 是 O(pages) 次。`page_rel`
    来自 layout 扫描（页面目录不会是重解析点），所以 `root / page_rel` 已是规范路径，
    不必逐页再解析；命中缓存的项目根直接返回（`O(1)`/页，首次逐层向上）。
    """

    root_resolved = _resolved_space_root(space_root)
    current = root_resolved / page_rel if page_rel else root_resolved
    cached = _PAGE_PROJECT_CACHE.get(str(current))
    if cached is not None:
        return cached
    while True:
        if current != root_resolved and (current / refs.PROJECT_RECORD_NAME).is_file():
            _PAGE_PROJECT_CACHE[str(current)] = current
            return current
        if current == root_resolved or current.parent == current:
            break
        current = current.parent
    if (root_resolved / refs.PROJECT_RECORD_NAME).is_file():
        _PAGE_PROJECT_CACHE[str(root_resolved)] = root_resolved
        return root_resolved
    return None


def page_allows_hardlinks(space: Any, page_rel: str) -> bool:
    """某页所属项目是否处于 `lfs-dedup`（读不到 → False，保守）。"""

    project_root = _project_root_for_page(_root(space), page_rel)
    return project_root is not None and project_allows_hardlinks(project_root)


def hardlinks_criterion(space: Any) -> Callable[[str], bool]:
    """按页判据回调（传给 wiki 的 `allow_hardlinks`）：`page_rel -> bool`。"""

    space_root = _root(space)

    def _criterion(page_rel: str) -> bool:
        project_root = _project_root_for_page(space_root, page_rel)
        return project_root is not None and project_allows_hardlinks(project_root)

    return _criterion


def _index_state(root: Path) -> dict[str, tuple[str, str]]:
    """索引里 stage=0 的 `path → (mode, blob sha)`。"""

    raw = _git_or_raise(root, "ls-files", "--stage", "-z").stdout
    state: dict[str, tuple[str, str]] = {}
    for record in raw.split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        fields = meta.split(" ")
        if len(fields) != 3 or fields[2] != "0":
            continue
        state[path] = (fields[0], fields[1])
    return state


def _index_entries(root: Path) -> dict[str, str]:
    """索引里 stage=0 的 `path → blob sha`（不遍历工作树）。"""

    return {path: state[1] for path, state in _index_state(root).items()}


def _blob_contents(root: Path, shas: list[str]) -> dict[str, bytes]:
    """一次 `git cat-file --batch` 读多条 blob（对象多时避免逐条起进程）。"""

    if not shas:
        return {}
    result = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch"],
        input=("\n".join(shas) + "\n").encode("ascii"),
        capture_output=True,
        text=False,
    )
    data = result.stdout or b""
    contents: dict[str, bytes] = {}
    pos = 0
    while pos < len(data):
        newline = data.find(b"\n", pos)
        if newline < 0:
            break
        header = data[pos:newline].decode("ascii", "replace").split()
        pos = newline + 1
        if len(header) < 3:
            continue  # "<obj> missing"
        sha, size = header[0], int(header[2])
        contents[sha] = data[pos : pos + size]
        pos += size + 1  # 内容后跟一个换行
    return contents


def _stage_paths(root: Path, paths: list[str]) -> int:
    for batch in _batches(paths):
        _git_or_raise(root, "add", "--", *batch)
    return len(paths)


def _stage_objects(root: Path) -> dict[str, int]:
    """把工作树对象路径加入索引（生成 LFS 指针）。

    返回 `{"tracked": 索引里的对象路径总数, "new": 本次新进索引的条数}`。
    指针内容回读校验：过滤器没生效（真实字节进索引）即**抛错**——回滚由
    :func:`switch_mode` 的事务统一做（全有或全无，B2 初审 P2-1）。
    """

    before = {path for path in _tracked(root) if version_control.is_objects_path(path)}
    _stage_paths(root, _candidate_object_paths(root))
    entries = _index_entries(root)
    tracked = sorted(path for path in entries if version_control.is_objects_path(path))

    from arca_wiki.adapters.filesystem.objects import is_lfs_pointer

    contents = _blob_contents(root, [entries[path] for path in tracked])
    offenders = [
        path for path in tracked if not is_lfs_pointer(contents.get(entries[path]) or b"")
    ]
    if offenders:
        raise BlobTransportError(
            "git-lfs 过滤器未生效：对象路径被以真实字节写入索引（"
            f"{len(offenders)} 个，如 {offenders[0]}）。执行 `git lfs install` 后重试"
        )
    return {"tracked": len(tracked), "new": len(set(tracked) - before)}


def _unstage_objects(root: Path) -> int:
    """把对象路径从索引移除（`git rm --cached`，工作树文件保留）。返回移除条数。"""

    tracked = [path for path in _tracked(root) if version_control.is_objects_path(path)]
    for batch in _batches(tracked):
        _git_or_raise(root, "rm", "--cached", "--quiet", "--ignore-unmatch", "--", *batch)
    return len(tracked)


def _object_files_on_disk(root: Path) -> int:
    """工作树里对象区文件总数（忽略 `.git`/`.wiki`/`.arca`；用于发现「被别的忽略规则挡掉」）。"""

    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in (".git", ".wiki", ".arca")
        ]
        if filenames and version_control.is_objects_path(Path(dirpath)):
            total += len(filenames)
    return total


def _stage_config(root: Path, changed: dict[str, bool]) -> list[str]:
    """把本次迁移改写的配置/记录文件一并 staged（让一次 `git commit` 状态一致）。

    只 stage 确实改动过、且确实存在的文件；不改动 → 空清单。
    """

    paths = [path for path, touched in changed.items() if touched and (root / path).is_file()]
    if paths:
        _stage_paths(root, paths)
    return paths


# ---------------------------------------------------------------------------
# 迁移事务（全有或全无，B2 初审 P2-1）
# ---------------------------------------------------------------------------

_DOTFILES: tuple[str, ...] = (
    version_control.GITATTRIBUTES_NAME,
    version_control.GITIGNORE_NAME,
    refs.PROJECT_RECORD_NAME,
)


def _snapshot(root: Path) -> dict[str, Any]:
    """迁移前快照：三个 dotfile 字节 + 相关索引条目 + 本机排除/机器 hook 文件字节。"""

    files: dict[str, bytes | None] = {}
    for name in _DOTFILES:
        path = root / name
        files[name] = path.read_bytes() if path.is_file() else None
    exclude = version_control.local_exclude_path(root)
    files["exclude"] = exclude.read_bytes() if exclude.is_file() else None
    # git-lfs 首次写入索引时会在 core.hooksPath 装自己的转发 hook：失败回滚时按快照清掉
    hooks: dict[str, bytes | None] = {}
    for relative in version_control.LFS_HOOK_EXCLUDES:
        path = root / relative
        hooks[relative] = path.read_bytes() if path.is_file() else None
    index = {
        path: state
        for path, state in _index_state(root).items()
        if version_control.is_objects_path(path) or path in _DOTFILES
    }
    return {"files": files, "index": index, "exclude": exclude, "hooks": hooks}


def _restore_index(root: Path, snapshot: dict[str, tuple[str, str]]) -> None:
    """把对象区 + dotfile 的索引条目恢复到快照（不多不少）。"""

    current_all = _index_state(root)
    scope = set(snapshot) | {path for path in current_all if version_control.is_objects_path(path)}
    current = {path: state for path, state in current_all.items() if path in scope}
    remove = sorted(set(current) - set(snapshot))
    for batch in _batches(remove):
        _git(root, "rm", "--cached", "--quiet", "--ignore-unmatch", "--", *batch)
    restore = [
        f"{mode} {sha} 0\t{path}"
        for path, (mode, sha) in snapshot.items()
        if current.get(path) != (mode, sha)
    ]
    if not restore:
        return
    for batch in _batches(restore):
        # `--index-info` 按**字节**读 stdin：统一 bytes 进 bytes 出，避免 locale 编码坑
        result = subprocess.run(
            ["git", "-C", str(root), "update-index", "--index-info"],
            input=("\n".join(batch) + "\n").encode("utf-8"),
            capture_output=True,
            text=False,
        )
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode("utf-8", "replace").strip()
            raise BlobTransportError(stderr or "git update-index --index-info 失败")


def _rollback(root: Path, snapshot: dict[str, Any]) -> None:
    """还原索引与文件字节（迁移失败路径）。"""

    _restore_index(root, snapshot["index"])
    for name in _DOTFILES:
        data = snapshot["files"][name]
        path = root / name
        if data is None:
            if path.exists():
                path.unlink()
        else:
            path.write_bytes(data)
    exclude: Path = snapshot["exclude"]
    exclude_data = snapshot["files"]["exclude"]
    if exclude_data is None:
        if exclude.exists():
            exclude.unlink()
    else:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_bytes(exclude_data)
    for relative, data in (snapshot.get("hooks") or {}).items():
        path = root / relative
        if data is None:
            if path.exists():
                path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


# ---------------------------------------------------------------------------
# 迁移
# ---------------------------------------------------------------------------


def switch_mode(project: Any, mode: str, *, allow_unsupported: bool = False) -> dict[str, Any]:
    """把项目切到 `mode`（`local` / `lfs-swap` / `lfs-dedup`）；返回 `sa.blob-switch/1` 回执。

    平台前提：`lfs-dedup` **仅 macOS / Linux 生效**（依赖 CoW/reflink 字节共享）；Windows 上
    git-lfs 不支持 dedup。

    `lfs-dedup` 的目标态：与 `lfs-swap` 共用「对象指针进 git、工作树真实字节」的落地；
    切过去前**实测 dedup 机制**（同卷临时仓库跑 `git lfs dedup`）。机制不可用（含 Windows）
    时**默认拒绝**（dedup 只会关闭 nlink 守卫而拿不到空间收益），仅 `allow_unsupported=True`
    （CLI `--allow-unsupported`）可覆盖——那是「确有既有字节共享数据、只想放行校验」的例外，
    回执会带 warning。`git lfs dedup` 执行本身是**显式动作**：切换只写 record 与配置，不自动去重。

    **事务性**：迁移前快照三个 dotfile、索引里的对象区/dotfile 条目与本机排除文件；
    任一步失败 → 全部还原后抛错（避免「record=local 但对象已按 LFS 属性入库」的静默
    不一致，B2 初审 P2-1）。机制探测在事务启动前完成，失败时不触碰任何文件。
    """

    root = _root(project)
    if not isinstance(mode, str) or mode not in MODES:
        raise BlobTransportError(
            f"未知 blob_transport 模式：{mode!r}（允许：{' / '.join(MODES)}）"
        )
    record = _record(root)
    current = _mode_of(record, root)
    try:
        version_control.require_git()
    except version_control.VersionControlError as exc:
        raise BlobTransportError(str(exc)) from exc
    if not version_control.is_git_repository(root):
        raise BlobTransportError(f"项目不是 git 仓库（git rev-parse --git-dir 失败）：{root}")

    if mode in LFS_MODES:
        _require_git_lfs()
    dedup_probe: dict[str, Any] | None = None
    if mode == TRANSPORT_LFS_DEDUP and current != TRANSPORT_LFS_DEDUP:
        # 切到 dedup 前实测机制（CoW/reflink；硬链接是手工/遗留形态）。不可用即拒。
        dedup_probe = probe_dedup_support(root)
        if dedup_probe["status"] != "ok" and not allow_unsupported:
            detail = "；".join(dedup_probe.get("output") or []) or "无输出"
            platform = _platform_label()
            reason = (
                "Windows 上 git-lfs 不支持 dedup（无 CoW/reflink）"
                if platform == "Windows"
                else f"{platform} 上 git-lfs dedup 机制不可用（文件系统不支持 CoW/reflink）"
            )
            raise BlobTransportError(
                f"lfs-dedup 仅支持 {DEDUP_PLATFORMS}（依赖 CoW/reflink 字节共享）；"
                f"{reason}（实测 {dedup_probe['status']}：{detail}）。"
                "请改用 `sa blob switch <project> lfs-swap`（双缓存，零去重语义不变）；"
                "如确有既有字节共享数据、只想放行校验，可加 `--allow-unsupported`"
            )

    snapshot = _snapshot(root)
    attributes_changed = False
    gitignore_changed = False
    exclude_changed = False
    staged_new = 0
    tracked_total = 0
    unstaged = 0
    record_changed = False
    staged_config: list[str] = []
    try:
        if mode in LFS_MODES:
            attributes_changed = version_control.ensure_gitattributes_rule(
                root, version_control.GITATTRIBUTES_LFS_RULE
            )
            gitignore_changed = version_control.remove_gitignore_rule(
                root, version_control.GITIGNORE_OBJECTS_RULE
            )
            # git-lfs 会把自身转发 hook 装进 core.hooksPath（本项目 = .arca/hooks/）：
            # 那是 LFS 机器产物、不是项目内容，写进本机 `.git/info/exclude`
            # （不改版本化的 `.gitignore`，也不影响往返字节）
            exclude_changed = version_control.ensure_local_excludes(
                root, version_control.LFS_HOOK_EXCLUDES
            )
            staged = _stage_objects(root)
            staged_new = staged["new"]
            tracked_total = staged["tracked"]
        else:
            unstaged = _unstage_objects(root)
            attributes_changed = version_control.remove_gitattributes_rule(
                root, version_control.GITATTRIBUTES_LFS_RULE
            )
            gitignore_changed = version_control.restore_gitignore_rule(
                root, version_control.GITIGNORE_OBJECTS_RULE
            )

        if record.get(FIELD) != mode:
            record_changed = _write_mode_text(root, mode, record)
            record[FIELD] = mode
        staged_config = _stage_config(
            root,
            {
                version_control.GITATTRIBUTES_NAME: attributes_changed,
                version_control.GITIGNORE_NAME: gitignore_changed,
                refs.PROJECT_RECORD_NAME: record_changed,
            },
        )
    except Exception as exc:  # noqa: BLE001 - 迁移要么整体成功，要么整体还原
        try:
            _rollback(root, snapshot)
        except Exception as rollback_exc:  # noqa: BLE001 - 如实报告双重失败
            raise BlobTransportError(
                f"迁移失败（{exc}），且回滚失败（{rollback_exc}）；"
                "请检查 dotfile 与 `git status`，必要时手工还原"
            ) from exc
        raise BlobTransportError(f"迁移失败，已回滚到迁移前状态：{exc}") from exc

    on_disk = _object_files_on_disk(root)
    changed = bool(
        attributes_changed
        or gitignore_changed
        or exclude_changed
        or record_changed
        or staged_new
        or unstaged
    )
    receipt: dict[str, Any] = {
        "schema": SWITCH_SCHEMA,
        "command": "blob switch",
        "project_id": record.get("project_id"),
        "project_root": str(root),
        "previous_mode": current,
        "mode": mode,
        "changed": changed,
        "gitattributes": {
            "rule": (
                version_control.GITATTRIBUTES_LFS_RULE
                if mode in LFS_MODES
                else None
            ),
            "changed": attributes_changed,
        },
        "gitignore": {
            "rule": version_control.GITIGNORE_OBJECTS_RULE,
            "changed": gitignore_changed,
        },
        "local_exclude": {
            "rules": list(version_control.LFS_HOOK_EXCLUDES),
            "changed": exclude_changed,
        },
        "index": {
            "objects_tracked": tracked_total,
            "objects_staged_new": staged_new,
            "objects_unstaged": unstaged,
            "objects_on_disk": on_disk,
            "config_staged": staged_config,
        },
        "record": str(root / refs.PROJECT_RECORD_NAME),
        "next": _next_step(mode),
    }
    if dedup_probe is not None:
        receipt["dedup_probe"] = dedup_probe
    warnings: list[str] = []
    if dedup_probe is not None and dedup_probe["status"] != "ok":
        warnings.append(
            f"本平台 dedup 机制不可用（实测 {dedup_probe['status']}）：本模式只放行字节共享校验，"
            "无空间收益；建议 `lfs-swap`"
        )
    if mode in LFS_MODES and on_disk > tracked_total:
        warnings.append(
            f"工作树有 {on_disk} 个对象文件、索引里只有 {tracked_total} 个："
            "部分路径可能被其它 .gitignore 规则挡掉（未被 LFS 接管），请检查忽略规则"
        )
    if current == TRANSPORT_LFS_DEDUP and mode == TRANSPORT_LFS_SWAP:
        # 唯一一处拆链指引：`next` 不再重复同一句（P3-6）。
        warnings.append(
            "对象仍与 `.git/lfs` 缓存共享字节（CoW 克隆或硬链接），而 lfs-swap 要求工作树"
            "为独立副本：如需拆开，执行 `git lfs pull --force` 或 `git checkout -- <paths>`"
        )
    if warnings:
        receipt["warning"] = "；".join(warnings)
    return receipt


def _next_step(mode: str) -> str:
    """迁移回执的下一步提示（按目标模式；dedup→swap 的拆链指引只在 `warning` 里给一次）。"""

    if mode == TRANSPORT_LFS_DEDUP:
        return (
            "对象已生成 LFS 指针，配置/记录已一并 staged；`git lfs dedup` 是显式动作，"
            "本工具不自动执行——确认后自行运行 `git lfs dedup` 再 `git commit`"
            "（工具不自动提交）。工作树对象将与 `.git/lfs` 共享字节（CoW 克隆或硬链接）；"
            "宿主必须支持 LFS，缓存可用 `git lfs prune` 回收"
        )
    if mode == TRANSPORT_LFS_SWAP:
        return (
            "对象已生成 LFS 指针，配置/记录已一并 staged；确认后自行 `git commit`"
            "（工具不自动提交）。宿主必须支持 LFS；缓存可用 `git lfs prune` 回收"
        )
    return (
        "指针已从索引移除，对象区恢复忽略；工作树字节未动。"
        "如需清理 LFS 缓存：`git lfs prune`"
    )


def report_lines(receipt: dict[str, Any]) -> list[str]:
    """人读摘要（`sa.blob-switch/1`）。"""

    index = receipt.get("index") or {}
    lines = [
        f"== blob switch · {receipt['previous_mode']} → {receipt['mode']} · "
        f"{receipt['project_id']} ==",
        f"  .gitattributes {'改动' if receipt['gitattributes']['changed'] else '未变'}"
        f"；.gitignore {'改动' if receipt['gitignore']['changed'] else '未变'}"
        f"；index 指针 {index.get('objects_tracked', 0)}"
        f"（本次新增 {index.get('objects_staged_new', 0)}）"
        f" / 移除 {index.get('objects_unstaged', 0)}"
        f" / 工作树 {index.get('objects_on_disk', 0)}",
    ]
    if receipt.get("warning"):
        lines.append(f"  WARN {receipt['warning']}")
    if not receipt.get("changed"):
        lines.append("  · 已是目标状态，未做改动（幂等）")
    lines.append(f"  {receipt['next']}")
    return lines


# ---------------------------------------------------------------------------
# 显式 LFS 运维动作（`git lfs dedup` / `git lfs prune`；工具不自动 commit）
# ---------------------------------------------------------------------------


def _run_lfs(
    root: Path, *args: str, timeout: int = 600
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), "lfs", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _action_output(result: subprocess.CompletedProcess, limit: int = 12) -> list[str]:
    text = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if not text:
        return []
    return text.splitlines()[-limit:]


def run_dedup(project: Any) -> dict[str, Any]:
    """在项目根执行 `git lfs dedup`（**仅** `lfs-dedup` 模式；仅 macOS / Linux 机制可用）。

    `status`：`ok`（命令成功）/ `failed`（命令非 0；Windows 上必然如此）/ `unavailable`
    （缺 `git lfs`）。仅 `lfs-dedup` 可用——`lfs-swap` 有意保持零去重、`local` 没有 LFS；
    其它模式直接抛错并给指引，不静默降级。
    """

    root = _root(project)
    record = _record(root)
    mode = _mode_of(record, root)
    if mode != TRANSPORT_LFS_DEDUP:
        raise BlobTransportError(
            f"`sa blob dedup` 只在 lfs-dedup 模式可用：当前 mode={mode}。"
            "先 `sa blob switch <project> lfs-dedup`（lfs-swap 有意保持零去重，不运行 dedup）"
        )
    receipt: dict[str, Any] = {
        "schema": DEDUP_SCHEMA,
        "command": "blob dedup",
        "project_id": record.get("project_id"),
        "project_root": str(root),
        "mode": mode,
    }
    if not _git_lfs_available():
        receipt.update(
            status="unavailable",
            status_detail="未找到可用的 `git lfs`",
            hint="先安装 git-lfs 并执行 `git lfs install`，再重跑本命令",
        )
        return receipt
    try:
        result = _run_lfs(root, "dedup")
    except subprocess.TimeoutExpired:
        receipt.update(
            status="failed",
            status_detail="超时",
            output=["`git lfs dedup` 超时（>600s）"],
            hint="dedup 超时；可在工作区手动执行 `git lfs dedup` 排查后重试",
        )
        return receipt
    ok = result.returncode == 0
    output = _action_output(result)
    combined = "\n".join(output).lower()
    receipt.update(
        status="ok" if ok else "failed",
        returncode=result.returncode,
        output=output,
    )
    if ok:
        receipt["hint"] = (
            "工作树对象现与 `.git/lfs` 共享字节（现代 git-lfs 为 CoW 克隆，`st_nlink` 仍为 1；"
            "旧式/手工形态是硬链接，`st_nlink>1`）。工具不自动 commit"
        )
    elif _platform_label() == "Windows":
        receipt["hint"] = (
            f"lfs-dedup 仅支持 {DEDUP_PLATFORMS}（依赖 CoW/reflink）；"
            "Windows 上 git-lfs 不支持 dedup，请改用 `sa blob switch <project> lfs-swap`"
        )
    elif "support de-duplication" in combined or "not supported" in combined:
        receipt["hint"] = (
            f"lfs-dedup 仅支持 {DEDUP_PLATFORMS}（依赖 CoW/reflink）；"
            "当前文件系统/平台不支持 dedup，请改用 `sa blob switch <project> lfs-swap`"
        )
    else:
        receipt["hint"] = (
            "`git lfs dedup` 失败：若工作树字节曾被原位改写（与 manifest sha 不符），"
            "先 `git lfs pull --force` 重拉真实字节，再重跑 `git lfs dedup`"
        )
    return receipt


def run_prune(project: Any) -> dict[str, Any]:
    """在项目根执行 `git lfs prune`（两种 LFS 模式均可）；`local` 模式明确拒绝。"""

    root = _root(project)
    record = _record(root)
    mode = _mode_of(record, root)
    if mode not in LFS_MODES:
        raise BlobTransportError(
            f"`sa blob prune` 需要 LFS 模式：当前 mode={mode}（local 没有 LFS 缓存可回收）。"
            "先 `sa blob switch <project> lfs-swap` 或 `lfs-dedup`"
        )
    receipt: dict[str, Any] = {
        "schema": PRUNE_SCHEMA,
        "command": "blob prune",
        "project_id": record.get("project_id"),
        "project_root": str(root),
        "mode": mode,
    }
    if not _git_lfs_available():
        receipt.update(
            status="unavailable",
            status_detail="未找到可用的 `git lfs`",
            hint="先安装 git-lfs 并执行 `git lfs install`，再重跑本命令",
        )
        return receipt
    try:
        result = _run_lfs(root, "prune")
    except subprocess.TimeoutExpired:
        receipt.update(
            status="failed",
            status_detail="超时",
            output=["`git lfs prune` 超时（>600s）"],
            hint="prune 超时；可在工作区手动执行 `git lfs prune` 排查后重试",
        )
        return receipt
    ok = result.returncode == 0
    receipt.update(
        status="ok" if ok else "failed",
        returncode=result.returncode,
        output=_action_output(result),
    )
    if mode == TRANSPORT_LFS_DEDUP:
        receipt["hint"] = (
            "dedup 模式下 prune 会回收缓存副本：CoW 形态工作树是独立副本、不受影响；"
            "硬链接形态会解除缓存链接但工作树仍持有数据（nlink 降低），下次拉取重建"
        )
    return receipt


def action_report_lines(receipt: dict[str, Any]) -> list[str]:
    """`sa blob dedup|prune` 的人读摘要。"""

    lines = [
        f"== blob {receipt['command'].split()[-1]} · {receipt['status']} · "
        f"{receipt.get('project_id')}（mode {receipt.get('mode')}） ==",
    ]
    for line in receipt.get("output") or []:
        lines.append(f"  {line}")
    if receipt.get("hint"):
        lines.append(f"  {receipt['hint']}")
    return lines


__all__ = [
    "DEFAULT_MODE",
    "DEDUP_PROBE_PREFIX",
    "DEDUP_PROBE_TIMEOUT",
    "DEDUP_SCHEMA",
    "FIELD",
    "LFS_MODES",
    "MODES",
    "PRUNE_SCHEMA",
    "SWITCH_SCHEMA",
    "TRANSPORT_LFS_DEDUP",
    "TRANSPORT_LFS_SWAP",
    "TRANSPORT_LOCAL",
    "BlobTransportError",
    "action_report_lines",
    "ensure_mode_field",
    "hardlinks_criterion",
    "page_allows_hardlinks",
    "probe_dedup_support",
    "project_allows_hardlinks",
    "read_mode",
    "report_lines",
    "run_dedup",
    "run_prune",
    "switch_mode",
    "write_mode",
]
