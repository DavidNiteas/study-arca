"""`__src__/app.json`（`sa.app/1`）启动契约：读取与 fail-closed 校验。

app-session 把 session 当程序用：启动入口、能力声明（build / publish）与写权限边界
都钉在 `__src__/app.json` 里（01 §3.1）。本模块只做**值层校验**，不执行命令、不做
可执行性检测（那是 `sa app run/build/publish` 的事）。

校验口径（A2a 工单，蓝图 §2.1）：

- 未知键拒绝：顶层 / `entry` / `build` / 每个 `artifacts[]` 都有白名单；
- `schema` 必须精确等于 `sa.app/1`；
- `app_id` 形态 `^app-\\d{8}-[a-z0-9][a-z0-9-]{0,63}$`，且必须等于宿主 `session_id`；
- `capabilities ⊆ {build, publish}`；
- `entry` 必填，`command` 是非空 argv 数组，`cwd` 相对且不含 `..`；
- `build` 存在**当且仅当** `capabilities` 含 `build`；
- 声明 `publish` ⇒ 至少一个 `artifacts[].publish=true` 且带合法 `publish_as`；
- `artifacts[].path` 相对无逃逸；
- `publish_as` 扁平文件名、casefold 去重、命中保留名拒绝；
- `write_scope` 必须为 `cache-only`。

错误**聚合**：一次校验收集全部问题，再统一由 :class:`AppContractError` 抛出
（fail-closed，不猜、不跳过）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .. import refs

APP_SCHEMA = "sa.app/1"

#: 源码旁区（页面根，与 `__files__/` 并列；git 文本，不进 manifest）
SRC_DIR = "__src__"
APP_CONTRACT_NAME = "app.json"

#: 写权限契约：当前只有「仅专属缓存可写」
WRITE_SCOPE_CACHE_ONLY = "cache-only"

#: 受控能力词汇
CAPABILITIES: tuple[str, ...] = ("build", "publish")

#: `publish_as` 保留名（与 `__files__/` 下的机器文件同名会撞车）
RESERVED_PUBLISH_AS = frozenset(
    {"session.json", "network.json", "citations.json", "manifest.json"}
)

#: `app_id` 与 `app-` 谱系 id 同形
APP_ID_RE = re.compile(r"^app-\d{8}-[a-z0-9][a-z0-9-]{0,63}$")

_TOP_KEYS = frozenset(
    {"schema", "app_id", "capabilities", "entry", "build", "artifacts", "write_scope", "notes"}
)
_ENTRY_KEYS = frozenset({"kind", "command", "cwd"})
_BUILD_KEYS = frozenset({"command"})
_ARTIFACT_KEYS = frozenset({"path", "publish", "media_type", "publish_as"})


class AppContractError(ValueError):
    """`__src__/app.json` 缺失、不可读或校验不通过（聚合全部错误）。"""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        joined = "；".join(self.errors) if self.errors else "app 契约非法"
        super().__init__(joined)


@dataclass(frozen=True)
class EntrySpec:
    """`entry` 段：启动入口。"""

    kind: str | None
    command: tuple[str, ...]
    cwd: str


@dataclass(frozen=True)
class BuildSpec:
    """`build` 段：构建命令。"""

    command: tuple[str, ...]


@dataclass(frozen=True)
class ArtifactSpec:
    """`artifacts[]` 的一条产物声明。"""

    path: str
    publish: bool
    media_type: str | None
    publish_as: str | None


@dataclass(frozen=True)
class AppContract:
    """一份合法契约的只读视图。"""

    app_id: str
    capabilities: tuple[str, ...]
    entry: EntrySpec
    build: BuildSpec | None
    artifacts: tuple[ArtifactSpec, ...]
    write_scope: str
    notes: str | None = None

    @property
    def has_build(self) -> bool:
        return "build" in self.capabilities

    @property
    def has_publish(self) -> bool:
        return "publish" in self.capabilities


# ---------------------------------------------------------------------------
# 路径 / 宿主 id
# ---------------------------------------------------------------------------


def session_root(session: Any) -> Path:
    """把 `SessionRef` / 路径统一成 session 根目录。"""

    if refs.is_entity_ref(session):
        return Path(session.root)
    return Path(session)


def _session_id(root: Path) -> tuple[str | None, list[str]]:
    """宿主 `session_id`：读 `__files__/session.json`；**仅当卡不存在**才回退目录名。

    卡存在却不可解析 / 不是对象 / 缺有效 `session_id` → 返回错误（由调用方并入
    契约错误聚合），绝不静默回退——否则「坏卡 + 契约 app_id=目录名」会被误接受。
    """

    card = root / refs.SESSION_CARD_REL
    if not card.is_file():
        return root.name, []
    try:
        data = json.loads(card.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [f"宿主 session 卡不可读（{card}）：{exc}"]
    if not isinstance(data, Mapping):
        return None, [f"宿主 session 卡必须是 JSON 对象：{card}"]
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None, [f"宿主 session 卡缺有效 session_id（{card}）"]
    return session_id, []


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def _validate_argv_object(
    obj: Mapping[str, Any],
    allowed: frozenset[str],
    label: str,
    errors: list[str],
) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        errors.append(f"{label} 含未知键：{unknown}（白名单 {sorted(allowed)}）")
    kind = obj.get("kind")
    if kind is not None and not isinstance(kind, str):
        errors.append(f"{label}.kind 必须是字符串：{kind!r}")
    command = obj.get("command")
    if not isinstance(command, list) or not command:
        errors.append(f"{label}.command 必须是非空 argv 数组：{command!r}")
        return
    for index, argument in enumerate(command):
        if not isinstance(argument, str):
            errors.append(f"{label}.command[{index}] 必须是字符串：{argument!r}")


def _validate_relative_path(value: Any, label: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not value:
        errors.append(f"{label} 必须是非空相对路径：{value!r}")
        return
    candidate = Path(value)
    if candidate.is_absolute() or candidate.drive or value.startswith(("/", "\\")):
        errors.append(f"{label} 必须是相对路径：{value!r}")
    if ".." in value.replace("\\", "/").split("/"):
        errors.append(f"{label} 不得含 '..'：{value!r}")


def _validate_publish_as(value: str, label: str, errors: list[str]) -> None:
    if not value:
        errors.append(f"{label}.publish_as 不能为空")
        return
    if "/" in value or "\\" in value:
        errors.append(f"{label}.publish_as 必须是扁平文件名（不得含分隔符）：{value!r}")
    if value in (".", ".."):
        errors.append(f"{label}.publish_as 不能是 {value!r}")
    if value.casefold() in RESERVED_PUBLISH_AS:
        errors.append(
            f"{label}.publish_as 命中保留名：{value!r}"
            f"（保留 {sorted(RESERVED_PUBLISH_AS)}）"
        )


def validate_contract(data: Mapping[str, Any], *, session_id: str | None) -> list[str]:
    """校验一份已解析的契约对象，返回错误列表（空 = 合法）。

    `session_id=None` 表示宿主卡不可用（已由调用方另报错误）：此情形下仍校验
    `app_id` 形态，但不做等值比较，避免把「卡坏了」重复报成「app_id 不一致」。
    """

    errors: list[str] = []

    unknown = sorted(set(data) - _TOP_KEYS)
    if unknown:
        errors.append(f"未知顶层键：{unknown}（白名单 {sorted(_TOP_KEYS)}）")

    schema = data.get("schema")
    if schema != APP_SCHEMA:
        errors.append(f"schema 必须是 {APP_SCHEMA}，实际 {schema!r}")

    app_id = data.get("app_id")
    if not isinstance(app_id, str) or not APP_ID_RE.match(app_id):
        errors.append(f"app_id 形态非法：{app_id!r}（应为 app-YYYYMMDD-<小写 slug>）")
    elif session_id is not None and app_id != session_id:
        errors.append(f"app_id {app_id!r} 与宿主 session_id {session_id!r} 不一致")

    raw_capabilities = data.get("capabilities", [])
    capabilities: list[str] = []
    if not isinstance(raw_capabilities, list):
        errors.append(f"capabilities 必须是数组：{raw_capabilities!r}")
    else:
        for item in raw_capabilities:
            if not isinstance(item, str) or item not in CAPABILITIES:
                errors.append(
                    f"capabilities 含非法项：{item!r}（受控词汇 {'/'.join(CAPABILITIES)}）"
                )
            elif item not in capabilities:
                capabilities.append(item)
    has_build = "build" in capabilities
    has_publish = "publish" in capabilities

    # entry：必填
    entry = data.get("entry")
    if entry is None:
        errors.append("缺少 entry 段（启动入口必填）")
    elif not isinstance(entry, Mapping):
        errors.append(f"entry 必须是对象：{entry!r}")
    else:
        _validate_argv_object(entry, _ENTRY_KEYS, "entry", errors)
        if "cwd" in entry:
            _validate_relative_path(entry.get("cwd"), "entry.cwd", errors)

    # build：存在当且仅当 capabilities 含 build
    build = data.get("build")
    if has_build and build is None:
        errors.append("capabilities 含 build，但缺少 build 段")
    if not has_build and build is not None:
        errors.append(
            "capabilities 未声明 build，但出现了 build 段（build 存在当且仅当 capabilities 含 build）"
        )
    if build is not None:
        if not isinstance(build, Mapping):
            errors.append(f"build 必须是对象：{build!r}")
        else:
            _validate_argv_object(build, _BUILD_KEYS, "build", errors)

    # artifacts
    artifacts = data.get("artifacts", [])
    published = 0
    seen_publish_as: dict[str, str] = {}
    if not isinstance(artifacts, list):
        errors.append(f"artifacts 必须是数组：{artifacts!r}")
        artifacts = []
    for index, item in enumerate(artifacts):
        label = f"artifacts[{index}]"
        if not isinstance(item, Mapping):
            errors.append(f"{label} 必须是对象：{item!r}")
            continue
        unknown = sorted(set(item) - _ARTIFACT_KEYS)
        if unknown:
            errors.append(f"{label} 含未知键：{unknown}（白名单 {sorted(_ARTIFACT_KEYS)}）")
        _validate_relative_path(item.get("path"), f"{label}.path", errors)
        publish = item.get("publish", False)
        if not isinstance(publish, bool):
            errors.append(f"{label}.publish 必须是布尔值：{publish!r}")
            publish = False
        media_type = item.get("media_type")
        if media_type is not None and not isinstance(media_type, str):
            errors.append(f"{label}.media_type 必须是字符串：{media_type!r}")
        publish_as = item.get("publish_as")
        if publish_as is not None:
            if not isinstance(publish_as, str):
                errors.append(f"{label}.publish_as 必须是字符串：{publish_as!r}")
            else:
                _validate_publish_as(publish_as, label, errors)
                key = publish_as.casefold()
                if key in seen_publish_as:
                    errors.append(
                        f"publish_as 重名（casefold）：{publish_as!r} 与已出现的 "
                        f"{seen_publish_as[key]}"
                    )
                else:
                    seen_publish_as[key] = label
        if publish:
            published += 1
            if not isinstance(publish_as, str) or not publish_as:
                errors.append(f"{label} 声明 publish=true，但缺少合法 publish_as")

    if has_publish and published == 0:
        errors.append(
            "capabilities 含 publish，但没有任何 artifacts[].publish=true 的产物"
        )

    write_scope = data.get("write_scope")
    if write_scope != WRITE_SCOPE_CACHE_ONLY:
        errors.append(
            f"write_scope 必须是 {WRITE_SCOPE_CACHE_ONLY!r}，实际 {write_scope!r}"
        )

    notes = data.get("notes")
    if notes is not None and not isinstance(notes, str):
        errors.append(f"notes 必须是字符串：{notes!r}")

    return errors


def _build_contract(data: Mapping[str, Any]) -> AppContract:
    capabilities = tuple(sorted(set(data.get("capabilities") or [])))
    entry_raw = data["entry"]
    entry = EntrySpec(
        kind=entry_raw.get("kind") if isinstance(entry_raw.get("kind"), str) else None,
        command=tuple(str(argument) for argument in entry_raw["command"]),
        cwd=str(entry_raw.get("cwd") or "."),
    )
    raw_build = data.get("build")
    build = (
        BuildSpec(command=tuple(str(argument) for argument in raw_build["command"]))
        if raw_build is not None
        else None
    )
    artifacts = tuple(
        ArtifactSpec(
            path=str(item["path"]),
            publish=bool(item.get("publish", False)),
            media_type=(
                str(item["media_type"]) if item.get("media_type") is not None else None
            ),
            publish_as=(
                str(item["publish_as"]) if item.get("publish_as") is not None else None
            ),
        )
        for item in (data.get("artifacts") or [])
    )
    return AppContract(
        app_id=str(data["app_id"]),
        capabilities=capabilities,
        entry=entry,
        build=build,
        artifacts=artifacts,
        write_scope=str(data["write_scope"]),
        notes=data.get("notes"),
    )


def load_contract(session: Any) -> AppContract:
    """读 `<session>/__src__/app.json` 并校验；不合法抛 :class:`AppContractError`。

    `session` 可以是 :class:`study_arca.refs.SessionRef` 或 session 根目录。
    fail-closed：文件缺失、JSON 不可读、形状不对都按错误处理，不返回空契约。
    """

    root = session_root(session)
    path = root / SRC_DIR / APP_CONTRACT_NAME
    if not path.is_file():
        raise AppContractError(
            [f"缺少 {SRC_DIR}/{APP_CONTRACT_NAME}（{path}）：app session 必须有启动契约"]
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppContractError([f"无法读取 {SRC_DIR}/{APP_CONTRACT_NAME}：{exc}"]) from exc
    if not isinstance(data, Mapping):
        raise AppContractError([f"{SRC_DIR}/{APP_CONTRACT_NAME} 必须是 JSON 对象"])

    session_id, card_errors = _session_id(root)
    errors = card_errors + validate_contract(data, session_id=session_id)
    if errors:
        raise AppContractError(errors)
    return _build_contract(data)


__all__ = [
    "APP_CONTRACT_NAME",
    "APP_ID_RE",
    "APP_SCHEMA",
    "AppContract",
    "AppContractError",
    "ArtifactSpec",
    "BuildSpec",
    "CAPABILITIES",
    "EntrySpec",
    "RESERVED_PUBLISH_AS",
    "SRC_DIR",
    "WRITE_SCOPE_CACHE_ONLY",
    "load_contract",
    "session_root",
    "validate_contract",
]
