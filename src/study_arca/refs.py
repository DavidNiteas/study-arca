"""ACL：arca 业务层引用对象（refs）与发现链。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.2（五层词汇 / arca 四规则 /
发现链 / 身份双轨）。本模块只做**引用对象的值语义 + 解析**，不做文件系统写入；
写入动作在 :mod:`study_arca.arca`（arca/space/project 业务操作 = wiki 操作的组合）。

三级发现链（§2.2）：

1. **显式参数**：调用方直接给出目录路径；
2. **arca 短名**：Space 短名 → 本机缓存 `~/.config/study-arca/spaces.json`（可重建，
   非权威）或祖先 arca 的 `arca.json` members；
3. **祖先标记**：自起始目录向上先找 `.wiki/space.json`（Space 根），后找 `arca.json`
   （arca 根）。两者都没有即解析失败。

身份双轨（§2.2）：`space_id` / PageId 归 wiki 底层管，本层只读不造；`project_id`
（`p-YYYYMMDD-slug`）与 `arca_id`（`arca_<name>`）归 arca 业务层管。

**Session 定稿（P2.2）**：`session_id` 收窄为 `<谱系前缀>-YYYYMMDD-<slug>`（话题 `ses-`/
任务 `task-`/视图 `view-`；与 `project_id` `p-YYYYMMDD-slug` 同一可读前缀风格，见 01 §2.2
身份双轨），`SessionRef` 具备落点
（显式目录或 `project_ref` + id）并能经发现链解析。**Network 定稿（P2.3）**：
`network_id` 收窄为 `net-YYYYMMDD-<slug>`，每个 session 至多一个网络（单文件
`files/network.json`，01 §2.9.2），故 id 由所属 session_id 一一派生
（:func:`network_id_for_session`），`NetworkRef` 的落点也由 `SessionRef` 推出。
**Archive 定稿（P2.4）**：归档切片是 `files/archive/vN.json`（不可变版本链），引用坐标是
:class:`ArchiveRef`（`{session_ref, version}`）——引用的是**具体版本**，不是「最新版本」
（发布者/引用者解耦，01 §2.9.1）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "ARCA_ID_RE",
    "ARCA_META_NAME",
    "ARCA_SCHEMA",
    "ARCHIVE_DIR_REL",
    "ARCHIVE_SCHEMA",
    "ARCHIVE_VERSION_RE",
    "ENTITY_CARD_FILES",
    "ENTITY_CARD_SCHEMAS",
    "ENTITY_ID_PREFIXES",
    "ENTITY_ID_RE",
    "ENTITY_KINDS",
    "NARRATIVE_KINDS",
    "NETWORK_ID_RE",
    "NETWORK_REL",
    "NETWORK_SCHEMA",
    "PROJECT_ID_RE",
    "PROJECT_RECORD_NAME",
    "PROJECT_SCHEMA",
    "SESSION_CARD_REL",
    "SESSION_CARD_SCHEMA",
    "SESSION_ID_PREFIXES",
    "SESSION_ID_RE",
    "SIDECAR_ENTRIES",
    "SPACES_CACHE_SCHEMA",
    "SHORT_NAME_RE",
    "SPACE_META_REL",
    "TEMPLATE_ID_RE",
    "ArchiveRef",
    "ArcaRef",
    "EntityRef",
    "NetworkRef",
    "ProjectRef",
    "RefError",
    "SessionRef",
    "SpaceMember",
    "SpaceRef",
    "archive_version_number",
    "default_spaces_cache_path",
    "entity_id_re",
    "entity_kind_for_id",
    "find_ancestor_arca",
    "find_ancestor_project",
    "find_ancestor_session",
    "find_ancestor_space",
    "is_entity_ref",
    "iter_entity_dirs",
    "iter_session_dirs",
    "load_spaces_cache",
    "normalize_short_name",
    "parse_arca_id",
    "parse_project_id",
    "read_arca_meta",
    "read_entity_card",
    "read_project_record",
    "read_session_card",
    "network_id_for_entity",
    "network_id_for_session",
    "register_space_in_cache",
    "resolve_arca",
    "resolve_entity",
    "resolve_project",
    "resolve_session",
    "resolve_space",
    "save_spaces_cache",
    "space_id_at",
    "slugify",
]

#: arca 容器标记文件名（§2.2：显式创建，无隐式根）
ARCA_META_NAME = "arca.json"
#: arca.json 的 schema
ARCA_SCHEMA = "sa.arca/1"
#: Space 标记目录与文件名（wiki 契约 `wiki-space/v2`）
SPACE_META_REL = Path(".wiki") / "space.json"
#: 项目记录文件名与 schema（§2.2：Project = Page 子树 + record.json）
PROJECT_RECORD_NAME = "record.json"
PROJECT_SCHEMA = "sa.project/1"
#: Session 卡文件名与 schema（P2.2 定稿：卡落 `files/session.json`，File 权威，01 §2.9.3）
SESSION_CARD_REL = Path("files") / "session.json"
SESSION_CARD_SCHEMA = "arca.session/1"
#: 推理网络单文件与 schema（P2.3 定稿：`files/network.json` 在 session 根页内，File 权威）
NETWORK_REL = Path("files") / "network.json"
NETWORK_SCHEMA = "arca.network/1"
#: 归档切片目录与 schema（P2.4 定稿）：`files/archive/vN.json`——切片是**冻结副本**且不可变
#: （版本链 v1→v2），故落在 `files/` 下而不是在 Page 目录里再开一个 `archive/` 子目录：
#: 承载层把每个可见子目录都当 Page 扫，`archive/` 会被判 `missing_page_meta` 而整棵
#: Space 不可用；`files/` 下的子目录被扫描显式跳过（施工报告 §1 偏离登记）。
ARCHIVE_DIR_REL = Path("files") / "archive"
ARCHIVE_SCHEMA = "arca.archive/1"
#: 项目 Page 目录里**允许**的非 Page 侧车条目（P2.4 承接 P2.1 初审 D4）。
#: 白名单口径：承载层仍会为它们报 `page_dir_unexpected_entry`（观察级 notice，不阻断），
#: 业务层知道这是预期噪音，并且在检测到**预期外**条目时如实告警。
SIDECAR_ENTRIES = frozenset({PROJECT_RECORD_NAME, ".templates"})
#: 本机短名缓存（可重建，非权威，§2.2 arca 规则 3）
SPACES_CACHE_SCHEMA = "sa.spaces-cache/1"

#: `arca_id` 形态：`arca_` + 小写 slug（学 wiki P1.6 的 space_id 前缀手法）
ARCA_ID_RE = re.compile(r"^arca_[a-z0-9][a-z0-9-]{0,63}$")
#: `project_id` 形态（§2.2 身份双轨：业务 ID，arca 管）
PROJECT_ID_RE = re.compile(r"^p-\d{8}-[a-z0-9][a-z0-9-]{0,63}$")
#: Space 短名形态（arca.json members 的键；文件系统友好的小写 slug）
SHORT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
#: `space_id` 形态（wiki 契约：`space_` + 安全后缀；本层只校验不自造）
_SPACE_ID_RE = re.compile(r"^space_[A-Za-z0-9_-]+$")
#: `session_id` 形态（P3.1R 三谱系）：`ses-`（话题）/ `task-`（任务）/ `view-`（视图）
#: + 日期 + slug。三种前缀都是 session 元类的实例；谱系由模板标签声明表达（01 §2.10.2）。
SESSION_ID_RE = re.compile(r"^(?:ses|task|view)-\d{8}-[a-z0-9][a-z0-9-]{0,63}$")

# ---------------------------------------------------------------------------
# 四级实体（P2.5 叙事元类：session/section/chapter/book 同构）
# ---------------------------------------------------------------------------
#: 四级实体种类（01 §2.9.3 四级同构裁定；顺序 = 由下到上）
ENTITY_KINDS = ("session", "section", "chapter", "book")
#: 叙事级（section/chapter/book）——session 之外的三个同构种类
NARRATIVE_KINDS = ("section", "chapter", "book")
#: 实体 id 前缀（对称 `ses-`；`ch-` 是两个字符，故不能按固定长度切前缀）
ENTITY_ID_PREFIXES = {
    "session": "ses",
    "section": "sec",
    "chapter": "ch",
    "book": "bk",
}
#: session 的谱系前缀（P3.1R；1.1.0 增视图）：话题 `ses-` / 任务 `task-` / 视图 `view-`
#: （同一元类，id 即身份速辨）
SESSION_ID_PREFIXES = ("ses", "task", "view")
#: 每级的卡 schema（卡是语义权威，File 承载；结构对齐 `arca.session/1`）
ENTITY_CARD_SCHEMAS = {
    "session": "arca.session/1",
    "section": "arca.section/1",
    "chapter": "arca.chapter/1",
    "book": "arca.book/1",
}
#: 每级的卡文件名（落在各自根页的 `files/` 下）
ENTITY_CARD_FILES = {
    "session": "session.json",
    "section": "section.json",
    "chapter": "chapter.json",
    "book": "book.json",
}
#: 每级实体 id 的形态（`<前缀>-YYYYMMDD-<小写 slug>`；session 双谱系前缀）
ENTITY_ID_RES = {
    kind: re.compile(
        rf"^(?:{'|'.join(SESSION_ID_PREFIXES) if kind == 'session' else prefix})"
        rf"-\d{{8}}-[a-z0-9][a-z0-9-]{{0,63}}$"
    )
    for kind, prefix in ENTITY_ID_PREFIXES.items()
}
#: 任一实体 id（网络/切片的宿主字段沿用 `session_id` 名，值域放宽到四级）
ENTITY_ID_RE = re.compile(
    r"^(?:ses|task|view|sec|ch|bk)-\d{8}-[a-z0-9][a-z0-9-]{0,63}$"
)

#: session-like 模板 id 形态（P3.1R 前缀表；1.1.0 增 `vtl-` 视图入口）：
#: - `stp-` 话题入口 / `vtl-` 视图入口 / `tst-` 任务特征 / `ftl-` 特征 / `cmp-` 组件
#:   （均为 session 级）；
#: - `stl-` 旧 session 族（保留形态以便存证解析，旧模板已退役）/ `ntl-` 叙事族。
TEMPLATE_ID_RE = re.compile(r"^(?:stl|ntl|stp|vtl|tst|ftl|cmp)-[a-z0-9][a-z0-9-]{0,63}$")
#: `network_id` 形态（P2.3 定稿）：`net-YYYYMMDD-<slug>`，与所属 `session_id` 一一对应
#: （`ses-` ↔ `net-` 只换前缀；单文件一网络，01 §2.9.2）。
NETWORK_ID_RE = re.compile(r"^net-\d{8}-[a-z0-9][a-z0-9-]{0,63}$")
#: 归档切片版本标签形态（P2.4）：`v1`、`v2`…；不可变链，只增不改
ARCHIVE_VERSION_RE = re.compile(r"^v[1-9][0-9]*$")

#: 非 ASCII 名字转 slug 失败时的稳定短哈希兜底长度（与 wiki `_space_id_for` 同法）
_FALLBACK_HASH_CHARS = 8


class RefError(ValueError):
    """引用对象非法或发现链解析失败（值层错误，不表示文件系统故障）。"""


# ---------------------------------------------------------------------------
# 值对象
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpaceMember:
    """arca.json members 的一条登记：短名 + 相对 arca 根的路径（§2.2 arca 规则 3/4）。"""

    name: str
    path: str

    def __post_init__(self) -> None:
        _require_short_name(self.name)
        if not self.path:
            raise RefError("Space 成员 path 不能为空")
        candidate = Path(self.path)
        if (
            candidate.is_absolute()
            or candidate.drive
            or self.path.startswith(("/", "\\"))
        ):
            raise RefError(f"Space 成员 path 必须是相对 arca 根的路径：{self.path!r}")
        if ".." in candidate.parts:
            raise RefError(f"Space 成员 path 不得越出 arca 根：{self.path!r}")

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "path": self.path}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SpaceMember":
        if not isinstance(data, Mapping):
            raise RefError(f"Space 成员必须是对象：{data!r}")
        return cls(name=_text(data.get("name"), "name"), path=_text(data.get("path"), "path"))


@dataclass(frozen=True)
class ArcaRef:
    """arca 根容器（目录 + `arca.json`）。纯容器，不承载内容页（§2.2）。"""

    root: Path
    arca_id: str
    name: str
    members: tuple[SpaceMember, ...] = field(default=())
    created_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", _as_path(self.root, "arca root"))
        _require_arca_id(self.arca_id)
        if not str(self.name or "").strip():
            raise RefError("arca name 不能为空")
        seen: set[str] = set()
        for member in self.members:
            if not isinstance(member, SpaceMember):
                raise RefError(f"members 必须是 SpaceMember：{member!r}")
            if member.name in seen:
                raise RefError(f"arca 成员短名重复：{member.name!r}")
            seen.add(member.name)

    def member(self, name: str) -> SpaceMember | None:
        for member in self.members:
            if member.name == name:
                return member
        return None

    def member_path(self, name: str) -> Path:
        member = self.member(name)
        if member is None:
            known = ", ".join(member.name for member in self.members) or "（无）"
            raise RefError(f"arca 没有名为 {name!r} 的 Space；已登记：{known}")
        return self.root / member.path

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": ARCA_SCHEMA,
            "arca_id": self.arca_id,
            "name": self.name,
            "members": [member.to_dict() for member in self.members],
        }


@dataclass(frozen=True)
class SpaceRef:
    """Space 引用：根目录（挂载点）+ 可选 `space_id`（只读自 `.wiki/space.json`）。"""

    root: Path
    space_id: str | None = None
    short_name: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", _as_path(self.root, "space root"))
        if self.space_id is not None and not _SPACE_ID_RE.match(self.space_id):
            raise RefError(f"space_id 形态非法：{self.space_id!r}（应为 space_<后缀>）")
        if self.short_name is not None:
            _require_short_name(self.short_name)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"space_ref": str(self.root)}
        if self.space_id is not None:
            payload["space_id"] = self.space_id
        if self.short_name is not None:
            payload["short_name"] = self.short_name
        return payload


@dataclass(frozen=True)
class ProjectRef:
    """Project 引用：所属 Space + 业务 ID（`p-YYYYMMDD-slug`，§2.2 身份双轨）。"""

    space_ref: SpaceRef
    project_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.space_ref, SpaceRef):
            raise RefError(f"space_ref 必须是 SpaceRef：{self.space_ref!r}")
        _require_project_id(self.project_id)

    @property
    def root(self) -> Path:
        """项目目录的约定位置：`<space>/<project_id>/`（record.json 在其中）。"""

        return self.space_ref.root / self.project_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "space": self.space_ref.to_dict(),
            "root": str(self.root),
        }


@dataclass(frozen=True)
class SessionRef:
    """Session 引用：`session_id`（`ses-/task-/view-YYYYMMDD-slug`）+ 所属项目 + 可选显式落点。

    落点规则（P2.2）：直接持有的 session 住在项目根页子树内，故「项目 + id」不足以
    推出物理目录——嵌套子 session 的目录在父 session 目录之内。因此 `root_dir` 可显式
    给出；未给出时按顶层口径取 `<project>/<session_id>/`。
    """

    session_id: str
    project_ref: ProjectRef | None = None
    root_dir: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not SESSION_ID_RE.match(self.session_id):
            raise RefError(
                f"session_id 形态非法：{self.session_id!r}（应为 ses-/task-/view-YYYYMMDD-<小写 slug>）"
            )
        if self.project_ref is not None and not isinstance(self.project_ref, ProjectRef):
            raise RefError(f"project_ref 必须是 ProjectRef：{self.project_ref!r}")
        if self.root_dir is not None:
            object.__setattr__(self, "root_dir", _as_path(self.root_dir, "session root"))

    @property
    def root(self) -> Path:
        """session 根页目录（物理目录名 = `session_id`）。"""

        if self.root_dir is not None:
            return self.root_dir
        if self.project_ref is not None:
            return self.project_ref.root / self.session_id
        raise RefError(
            f"SessionRef 缺少落点：{self.session_id}（需 project_ref 或 root_dir）"
        )

    @property
    def kind(self) -> str:  # noqa: D401 - 与 EntityRef 同形（P2.5 四级统一）
        """实体种类：session 永远是 `"session"`。"""

        return "session"

    @property
    def entity_id(self) -> str:
        """实体 id 的统一访问名（P2.5；session 的 id 即 `session_id`）。"""

        return self.session_id

    @property
    def card_path(self) -> Path:
        """Session 卡的物理位置：`<session>/files/session.json`（File 权威）。"""

        return self.root / SESSION_CARD_REL

    @property
    def network_path(self) -> Path:
        """推理网络的物理位置：`<session>/files/network.json`（File 权威，01 §2.9.2）。"""

        return self.root / NETWORK_REL

    @property
    def archive_dir(self) -> Path:
        """归档切片目录：`<session>/files/archive/`（不可变切片链，01 §2.9.1）。"""

        return self.root / ARCHIVE_DIR_REL

    def archive_slice_path(self, version: str) -> Path:
        """某个归档版本的切片文件：`<session>/files/archive/vN.json`。"""

        if not isinstance(version, str) or not ARCHIVE_VERSION_RE.match(version):
            raise RefError(f"归档版本形态非法：{version!r}（应为 v1、v2…）")
        return self.archive_dir / f"{version}.json"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"session_id": self.session_id}
        if self.project_ref is not None:
            payload["project"] = self.project_ref.to_dict()
        if self.root_dir is not None:
            payload["root"] = str(self.root_dir)
        return payload


@dataclass(frozen=True)
class EntityRef:
    """叙事实体引用（P2.5）：`section` / `chapter` / `book` 的一等实体落点。

    与 :class:`SessionRef` 同形（四级同构，01 §2.9.3）：`kind` + `entity_id`
    （`sec-/ch-/bk-` + 日期 + slug，对称 `ses-`）+ 所属项目 + 可选显式落点。
    物理落点 = `<project>/<entity_id>/`（与 session 同层的一级实体，见施工报告 §2）。

    提供与 SessionRef 一致的访问面（`kind`/`entity_id`/`session_id` 别名/`root`/
    `card_path`/`network_path`/`archive_dir`/`archive_slice_path`），使 P2.3/P2.4 的
    网络与归档原语无需感知实体级别。
    """

    kind: str
    entity_id: str
    project_ref: ProjectRef | None = None
    root_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.kind not in ENTITY_KINDS:
            raise RefError(
                f"实体种类非法：{self.kind!r}（应为 {'/'.join(ENTITY_KINDS)}）"
            )
        pattern = ENTITY_ID_RES[self.kind]
        if not isinstance(self.entity_id, str) or not pattern.match(self.entity_id):
            raise RefError(
                f"{self.kind}_id 形态非法：{self.entity_id!r}"
                f"（应为 {ENTITY_ID_PREFIXES[self.kind]}-YYYYMMDD-<小写 slug>）"
            )
        if self.project_ref is not None and not isinstance(self.project_ref, ProjectRef):
            raise RefError(f"project_ref 必须是 ProjectRef：{self.project_ref!r}")
        if self.root_dir is not None:
            object.__setattr__(self, "root_dir", _as_path(self.root_dir, "entity root"))

    @property
    def session_id(self) -> str:
        """宿主字段名别名（网络/切片的宿主字段沿用 `session_id`，见施工报告 §3）。"""

        return self.entity_id

    @property
    def root(self) -> Path:
        """实体根页目录（物理目录名 = `entity_id`）。"""

        if self.root_dir is not None:
            return self.root_dir
        if self.project_ref is not None:
            return self.project_ref.root / self.entity_id
        raise RefError(
            f"EntityRef 缺少落点：{self.entity_id}（需 project_ref 或 root_dir）"
        )

    @property
    def card_path(self) -> Path:
        """实体卡的物理位置：`<entity>/files/<kind>.json`（File 权威）。"""

        return self.root / "files" / ENTITY_CARD_FILES[self.kind]

    @property
    def network_path(self) -> Path:
        """迷你网络的物理位置：`<entity>/files/network.json`（01 §2.9.2/§2.9.3）。"""

        return self.root / NETWORK_REL

    @property
    def archive_dir(self) -> Path:
        """归档切片目录：`<entity>/files/archive/`（与 session 同口径，P2.4）。"""

        return self.root / ARCHIVE_DIR_REL

    def archive_slice_path(self, version: str) -> Path:
        if not isinstance(version, str) or not ARCHIVE_VERSION_RE.match(version):
            raise RefError(f"归档版本形态非法：{version!r}（应为 v1、v2…）")
        return self.archive_dir / f"{version}.json"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind, "entity_id": self.entity_id}
        if self.project_ref is not None:
            payload["project"] = self.project_ref.to_dict()
        if self.root_dir is not None:
            payload["root"] = str(self.root_dir)
        return payload


def is_entity_ref(value: Any) -> bool:
    """是否四级实体引用（session 或叙事级）——网络/归档原语的统一入参判定。"""

    return isinstance(value, (SessionRef, EntityRef))


@dataclass(frozen=True)
class NetworkRef:
    """推理网络引用：`network_id`（`net-YYYYMMDD-slug`）+ 可选所属实体。

    Network 住在某个实体（session/section/chapter/book）的 Page 组内（01 §2.9.2：
    单文件 `files/network.json`），`network_id` 由宿主 `entity_id` 派生
    （:func:`network_id_for_entity`），落点同样由 :class:`SessionRef` /
    :class:`EntityRef` 推出；独立网络（无宿主）只做值校验，不解析落点。
    """

    network_id: str
    session_ref: SessionRef | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.network_id, str) or not NETWORK_ID_RE.match(self.network_id):
            raise RefError(
                f"network_id 形态非法：{self.network_id!r}（应为 net-YYYYMMDD-<小写 slug>）"
            )
        if self.session_ref is not None and not isinstance(self.session_ref, SessionRef):
            raise RefError(f"session_ref 必须是 SessionRef：{self.session_ref!r}")

    @property
    def network_path(self) -> Path:
        """网络的物理位置：`<session>/files/network.json`（File 权威）。"""

        if self.session_ref is None:
            raise RefError(
                f"NetworkRef 缺少所属 session，无法推出落点：{self.network_id}"
                "（network 属 session，01 §2.9.2）"
            )
        return self.session_ref.root / NETWORK_REL

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"network_id": self.network_id}
        if self.session_ref is not None:
            payload["session"] = self.session_ref.to_dict()
        return payload


@dataclass(frozen=True)
class ArchiveRef:
    """归档切片引用（P2.4）：`{session_ref, version}`——**引用的是具体版本**。

    设计权威 01 §2.9.1「发布者/引用者解耦」：引用者引用 `vN` 就拿到那一刻的冻结副本，
    源后续发布 `vN+1` 不影响它（如同 git push/pull 的自觉同步）。故本值类型
    不持有「最新版本」语义，只持**具体版本**；要最新版本由调用方自行读卡。

    P2.5：`session_ref` 放宽为任一实体引用（:class:`SessionRef` / :class:`EntityRef`），
    字段名保留（P2.4 公开面不破）。
    """

    session_ref: SessionRef | EntityRef
    version: str

    def __post_init__(self) -> None:
        if not is_entity_ref(self.session_ref):
            raise RefError(
                f"ArchiveRef.session_ref 必须是实体引用（SessionRef/EntityRef）："
                f"{self.session_ref!r}"
            )
        if not isinstance(self.version, str) or not ARCHIVE_VERSION_RE.match(self.version):
            raise RefError(f"ArchiveRef.version 形态非法：{self.version!r}（应为 v1、v2…）")

    @property
    def entity_ref(self) -> SessionRef | EntityRef:
        """统一访问名（P2.5）：切片所属的实体。"""

        return self.session_ref

    @property
    def slice_path(self) -> Path:
        """切片文件落点：`<entity>/files/archive/vN.json`。"""

        return self.session_ref.archive_slice_path(self.version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session": self.session_ref.to_dict(),
            "version": self.version,
            "slice_path": str(self.slice_path),
        }


# ---------------------------------------------------------------------------
# 校验与规范化
# ---------------------------------------------------------------------------


def _text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RefError(f"{field_name} 必须是非空字符串：{value!r}")
    return value.strip()


def _as_path(value: Any, field_name: str) -> Path:
    if isinstance(value, Path):
        return value
    if isinstance(value, str) and value.strip():
        return Path(value)
    raise RefError(f"{field_name} 必须是路径：{value!r}")


def _require_arca_id(value: str) -> str:
    if not isinstance(value, str) or not ARCA_ID_RE.match(value):
        raise RefError(f"arca_id 形态非法：{value!r}（应为 arca_<小写 slug>）")
    return value


def _require_project_id(value: str) -> str:
    if not isinstance(value, str) or not PROJECT_ID_RE.match(value):
        raise RefError(f"project_id 形态非法：{value!r}（应为 p-YYYYMMDD-<slug>）")
    return value


def _require_short_name(value: str) -> str:
    if not isinstance(value, str) or not SHORT_NAME_RE.match(value):
        raise RefError(f"Space 短名非法：{value!r}（应为小写 slug，[a-z0-9-]，≤64）")
    return value


def parse_arca_id(name: str) -> str:
    """名字 → `arca_id`：已带 `arca_` 前缀保留原样，否则补前缀后 slug 规范化。"""

    raw = _text(name, "name")
    if raw.startswith("arca_"):
        candidate = raw
    else:
        slug = slugify(raw)
        candidate = f"arca_{slug}"
    return _require_arca_id(candidate)


def parse_project_id(value: str) -> str:
    """校验并返回 `project_id`（调用方自己给全 ID 时用；生成走 arca.ProjectPlan）。"""

    return _require_project_id(_text(value, "project_id"))


def normalize_short_name(value: str) -> str:
    """Space 短名规范化：slug 化后过 `[a-z0-9-]` 校验。"""

    return _require_short_name(slugify(_text(value, "name")))


def entity_id_re(kind: str) -> re.Pattern[str]:
    """某级实体 id 的形态正则（`ses-/sec-/ch-/bk-` + 日期 + slug）。"""

    if kind not in ENTITY_ID_RES:
        raise RefError(f"实体种类非法：{kind!r}（应为 {'/'.join(ENTITY_KINDS)}）")
    return ENTITY_ID_RES[kind]


def entity_kind_for_id(value: str) -> str | None:
    """由 id 前缀反推实体种类；不匹配任一级返回 `None`。"""

    if not isinstance(value, str):
        return None
    for prefix in SESSION_ID_PREFIXES:
        if value.startswith(prefix + "-"):
            return "session"
    for kind, prefix in ENTITY_ID_PREFIXES.items():
        if kind == "session":
            continue
        if value.startswith(prefix + "-"):
            return kind
    return None


def network_id_for_entity(entity_id: str) -> str:
    """`entity_id` → 所属 `network_id`（四级对称：`<前缀>-` 换 `net-`，日期与 slug 原样）。

    每个实体至多一个网络（单文件 `files/network.json`，01 §2.9.2/§2.9.3），所以网络 id
    是宿主实体 id 的确定性派生而非独立命名。
    """

    eid = _text(entity_id, "entity_id")
    if not ENTITY_ID_RE.match(eid):
        kind = entity_kind_for_id(eid) or "?"
        raise RefError(
            f"实体 id 形态非法：{eid!r}（{kind} 应为 "
            f"{ENTITY_ID_PREFIXES.get(kind, '<前缀>')}-YYYYMMDD-<小写 slug>）"
        )
    return "net-" + eid.split("-", 1)[1]


def network_id_for_session(session_id: str) -> str:
    """`session_id` → 所属 `network_id`（P2.3 定稿；P2.5 起是 :func:`network_id_for_entity` 的窄化）。

    每个 session 至多一个网络（单文件 `files/network.json`，01 §2.9.2），所以网络 id
    是 session id 的确定性派生而非独立命名——同一 session 永远指向同一网络，网络也
    永远能反查到所属 session（`network.json` 的 `session_id` 字段）。
    """

    sid = _text(session_id, "session_id")
    if not SESSION_ID_RE.match(sid):
        raise RefError(
            f"session_id 形态非法：{sid!r}（应为 ses-/task-/view-YYYYMMDD-<小写 slug>）"
        )
    return network_id_for_entity(sid)



def archive_version_number(version: str) -> int:
    """`vN` → 整数 N（排序/取下一版用；形态非法即 :class:`RefError`）。"""

    if not isinstance(version, str) or not ARCHIVE_VERSION_RE.match(version):
        raise RefError(f"归档版本形态非法：{version!r}（应为 v1、v2…）")
    return int(version[1:])


def slugify(value: str) -> str:
    """ASCII slug；非 ASCII 名字退化为稳定短哈希（与 wiki P1.6 同法，避免随机名）。"""

    lowered = value.strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if cleaned:
        return cleaned
    import hashlib

    return "s" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:_FALLBACK_HASH_CHARS]


# ---------------------------------------------------------------------------
# 落盘标记的读写（只读，写入动作在 study_arca.arca）
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RefError(f"无法读取 JSON：{path}（{exc}）") from exc


def read_arca_meta(root: Path) -> ArcaRef:
    """读 `<root>/arca.json` 为 :class:`ArcaRef`（校验 schema 与成员登记）。"""

    root = _as_path(root, "arca root")
    meta_path = root / ARCA_META_NAME
    if not meta_path.is_file():
        raise RefError(f"不是 arca：缺少 {ARCA_META_NAME}（{root}）")
    data = _read_json(meta_path)
    if not isinstance(data, Mapping):
        raise RefError(f"{meta_path} 必须是 JSON 对象")
    if data.get("schema") != ARCA_SCHEMA:
        raise RefError(f"{meta_path} schema 必须是 {ARCA_SCHEMA}，实际 {data.get('schema')!r}")
    members = data.get("members")
    if not isinstance(members, list):
        raise RefError(f"{meta_path} members 必须是数组")
    return ArcaRef(
        root=root,
        arca_id=_text(data.get("arca_id"), "arca_id"),
        name=_text(data.get("name"), "name"),
        members=tuple(SpaceMember.from_dict(item) for item in members),
        created_at=data.get("created_at") if isinstance(data.get("created_at"), str) else None,
    )


def read_project_record(root: Path) -> dict[str, Any]:
    """读项目目录的 `record.json`（校验 schema；只读，不改写）。"""

    root = _as_path(root, "project root")
    record_path = root / PROJECT_RECORD_NAME
    if not record_path.is_file():
        raise RefError(f"不是项目：缺少 {PROJECT_RECORD_NAME}（{root}）")
    data = _read_json(record_path)
    if not isinstance(data, Mapping):
        raise RefError(f"{record_path} 必须是 JSON 对象")
    if data.get("schema") != PROJECT_SCHEMA:
        raise RefError(f"{record_path} schema 必须是 {PROJECT_SCHEMA}，实际 {data.get('schema')!r}")
    _require_project_id(_text(data.get("project_id"), "project_id"))
    return dict(data)


def space_id_at(root: Path) -> str | None:
    meta_path = root / SPACE_META_REL
    if not meta_path.is_file():
        return None
    try:
        data = _read_json(meta_path)
    except RefError:
        return None
    if not isinstance(data, Mapping):
        return None
    space_id = data.get("space_id")
    if isinstance(space_id, str) and _SPACE_ID_RE.match(space_id):
        return space_id
    return None


def _space_ref_at(root: Path, *, short_name: str | None = None) -> SpaceRef:
    if not (root / SPACE_META_REL).is_file():
        raise RefError(f"不是 Space：缺少 {SPACE_META_REL.as_posix()}（{root}）")
    return SpaceRef(root=root, space_id=space_id_at(root), short_name=short_name)


# ---------------------------------------------------------------------------
# 本机短名缓存（可重建缓存，非权威，§2.2 arca 规则 3）
# ---------------------------------------------------------------------------


def default_spaces_cache_path() -> Path:
    """`~/.config/study-arca/spaces.json`（可用环境变量覆盖以便测试）。"""

    import os

    override = os.environ.get("SA_SPACES_CACHE")
    if override:
        return Path(override)
    return Path.home() / ".config" / "study-arca" / "spaces.json"


def load_spaces_cache(path: Path | None = None) -> dict[str, str]:
    """读短名 → 绝对路径缓存；文件缺失/损坏都视为空缓存（可重建，不报错）。"""

    target = path or default_spaces_cache_path()
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, Mapping):
        return {}
    spaces = data.get("spaces")
    if not isinstance(spaces, Mapping):
        return {}
    return {
        str(name): str(value)
        for name, value in spaces.items()
        if isinstance(name, str) and isinstance(value, str)
    }


def save_spaces_cache(spaces: Mapping[str, str], path: Path | None = None) -> Path:
    """整文件重写短名缓存（缓存可重建，故不做原子写）。"""

    target = path or default_spaces_cache_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": SPACES_CACHE_SCHEMA,
        "spaces": dict(sorted(spaces.items())),
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def register_space_in_cache(
    short_name: str,
    root: Path,
    *,
    path: Path | None = None,
) -> Path:
    """登记（或刷新）一条短名 → 路径，返回缓存文件路径。"""

    name = _require_short_name(short_name)
    spaces = load_spaces_cache(path)
    spaces[name] = str(_as_path(root, "space root"))
    return save_spaces_cache(spaces, path)


# ---------------------------------------------------------------------------
# 发现链
# ---------------------------------------------------------------------------


def _ancestors(start: Path) -> list[Path]:
    current = start.resolve()
    chain = [current]
    chain.extend(current.parents)
    return chain


def find_ancestor_space(start: Path | None = None) -> SpaceRef | None:
    """自 start 向上找最近带 `.wiki/space.json` 的目录（发现链第 3 级前半）。"""

    start = _as_path(start or Path.cwd(), "start")
    for candidate in _ancestors(start):
        if (candidate / SPACE_META_REL).is_file():
            return SpaceRef(root=candidate, space_id=space_id_at(candidate))
    return None


def find_ancestor_arca(start: Path | None = None) -> ArcaRef | None:
    """自 start 向上找最近带 `arca.json` 的目录（发现链第 3 级后半）。"""

    start = _as_path(start or Path.cwd(), "start")
    for candidate in _ancestors(start):
        if (candidate / ARCA_META_NAME).is_file():
            return read_arca_meta(candidate)
    return None


def find_ancestor_project(start: Path | None = None) -> ProjectRef | None:
    """自 start 向上找最近带 `record.json` 的项目目录，再用祖先 Space 组引用。"""

    start = _as_path(start or Path.cwd(), "start")
    for candidate in _ancestors(start):
        if not (candidate / PROJECT_RECORD_NAME).is_file():
            continue
        record = read_project_record(candidate)
        project_id = _require_project_id(_text(record.get("project_id"), "project_id"))
        space = find_ancestor_space(candidate)
        if space is None:
            raise RefError(f"项目 {project_id} 不在任何 Space 内（{candidate}）")
        return ProjectRef(space_ref=space, project_id=project_id)
    return None


def resolve_arca(ref: str | Path | None = None, *, start: Path | None = None) -> ArcaRef:
    """arca 解析：显式路径 > 祖先 `arca.json`。"""

    if ref is not None:
        root = _as_path(ref, "arca ref")
        if not root.is_dir():
            raise RefError(f"arca 目录不存在：{root}")
        return read_arca_meta(root)
    found = find_ancestor_arca(start)
    if found is not None:
        return found
    raise RefError("找不到 arca：请显式给出 arca 目录，或在 arca 内执行（祖先 arca.json）")


def resolve_space(
    ref: str | Path | None = None,
    *,
    start: Path | None = None,
    cache_path: Path | None = None,
) -> SpaceRef:
    """Space 解析：显式路径/短名 > 祖先 arca members > 本机短名缓存 > 祖先标记。

    短名解析中**祖先 arca 的显式成员制优先于全局缓存**（缓存自述「可重建、非权威」，
    见 :func:`_space_from_short_name`）。
    """

    if ref is not None:
        text = str(ref)
        candidate = Path(text)
        if candidate.is_dir() or _looks_like_path(text):
            if not candidate.is_dir():
                raise RefError(f"Space 目录不存在：{candidate}")
            return _space_ref_at(candidate)
        return _space_from_short_name(text, start=start, cache_path=cache_path)

    found = find_ancestor_space(start)
    if found is not None:
        return found
    arca = find_ancestor_arca(start)
    if arca is not None:
        # arca 根不是 Space；退回 arca 的 home Space（§2.2：init 默认建 home）
        home = arca.member("home")
        if home is not None:
            return _space_ref_at(arca.root / home.path, short_name="home")
        known = ", ".join(member.name for member in arca.members) or "（无）"
        raise RefError(f"当前位于 arca（{arca.arca_id}）但不在任何 Space 内；已登记 Space：{known}")
    raise RefError("找不到 Space：请显式给出 Space 路径/短名，或在 Space 内执行")


def _looks_like_path(text: str) -> bool:
    return any(sep in text for sep in ("/", "\\")) or Path(text).is_absolute() or text in (".", "..")


def _space_from_short_name(
    name: str,
    *,
    start: Path | None,
    cache_path: Path | None,
) -> SpaceRef:
    """短名 → Space：**祖先 arca members 优先**，本机缓存兜底。

    为什么成员优先（P2-1 终修，选方案 a+护栏 c）：

    - arca 成员制是「显式登记」的权威归属（§2.2 arca 规则 3），本机短名缓存自述
      「可重建、非权威」——全局缓存用短名做键，两个 arca 各登记同名 `home` 时后写覆盖，
      缓存会压过「我在哪个 arca 里」这一上下文，把项目静默建到别人的 arca（初审实测）。
    - 因此在 arca 上下文内先查该 arca 的 members；成员未登记时才看缓存。
    - 缓存命中时再加一道护栏：若当前在 arca A 内、而缓存指向 A 之外，则**不静默跨 arca**
      ——报错并给出显式路径的绕行方式（显式参数永远优先）。
    - 不在任何 arca 上下文（如无关目录里从缓存用短名）时，缓存语义保持可用。
    """

    short_name = _require_short_name(name)
    arca = find_ancestor_arca(start)
    if arca is not None:
        member = arca.member(short_name)
        if member is not None:
            return _space_ref_at(arca.root / member.path, short_name=short_name)

    cached = load_spaces_cache(cache_path).get(short_name)
    if cached:
        root = Path(cached)
        if (root / SPACE_META_REL).is_file():
            if arca is not None and not _is_inside(arca.root, root):
                raise RefError(
                    f"短名 {short_name!r} 在 arca（{arca.arca_id}）内没有登记，"
                    f"而本机缓存指向 arca 外的 {root}；拒绝跨 arca 静默解析"
                    "（请显式给出 Space 路径，或先在当前 arca 登记该短名）"
                )
            return _space_ref_at(root, short_name=short_name)
    raise RefError(
        f"短名 {short_name!r} 无法解析为 Space：祖先 arca members 与本机缓存均无有效登记"
    )


def _is_inside(root: Path, candidate: Path) -> bool:
    """candidate 是否位于 root 之内（含相等）；解析失败按「不在」处理。"""

    try:
        base = root.resolve()
        target = candidate.resolve()
    except OSError:  # pragma: no cover - 极端路径错误
        return False
    return target == base or base in target.parents


def resolve_project(
    ref: str | Path | None = None,
    *,
    space: SpaceRef | str | Path | None = None,
    start: Path | None = None,
    cache_path: Path | None = None,
) -> ProjectRef:
    """Project 解析：显式项目目录/`project_id` > 祖先 `record.json`。

    给 `project_id` 时必须能确定所属 Space（显式 `space` 或祖先 Space）。
    """

    space_ref = (
        resolve_space(space, start=start, cache_path=cache_path)
        if space is not None
        else None
    )

    if ref is None:
        found = find_ancestor_project(start)
        if found is not None:
            return found
        raise RefError("找不到项目：请显式给出项目目录/ID，或在项目目录内执行")

    text = str(ref)
    candidate = Path(text)
    if candidate.is_dir() or _looks_like_path(text):
        if not candidate.is_dir():
            raise RefError(f"项目目录不存在：{candidate}")
        record = read_project_record(candidate)
        project_id = _require_project_id(_text(record.get("project_id"), "project_id"))
        enclosing = find_ancestor_space(candidate)
        if enclosing is None:
            raise RefError(f"项目 {project_id} 不在任何 Space 内（{candidate}）")
        return ProjectRef(space_ref=enclosing, project_id=project_id)

    project_id = parse_project_id(text)
    if space_ref is None:
        space_ref = find_ancestor_space(start)
    if space_ref is None:
        raise RefError(f"按 ID 解析项目需要所属 Space：{project_id}（显式给 space 或在 Space 内执行）")
    root = space_ref.root / project_id
    if not (root / PROJECT_RECORD_NAME).is_file():
        raise RefError(f"项目不存在：{root}")
    return ProjectRef(space_ref=space_ref, project_id=project_id)


# ---------------------------------------------------------------------------
# Session 发现链（P2.2）
# ---------------------------------------------------------------------------

#: 扫描实体根目录时跳过的子目录（附属文件区 / 底座标记 / 模板区）
_SESSION_SCAN_SKIP = frozenset({"files", ".wiki", "templates", "__pycache__", ".git"})


def read_session_card(root: Path) -> dict[str, Any]:
    """读 `<session>/files/session.json`（只读；完整字段校验在 `study_arca.session.card`）。"""

    card_path = root / SESSION_CARD_REL
    if not card_path.is_file():
        raise RefError(f"不是 session：缺少 {SESSION_CARD_REL.as_posix()}（{root}）")
    data = _read_json(card_path)
    if not isinstance(data, Mapping):
        raise RefError(f"{card_path} 必须是 JSON 对象")
    if data.get("schema") != SESSION_CARD_SCHEMA:
        raise RefError(
            f"{card_path} schema 必须是 {SESSION_CARD_SCHEMA}，实际 {data.get('schema')!r}"
        )
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        raise RefError(f"{card_path} 的 session_id 形态非法：{session_id!r}")
    return dict(data)


def read_entity_card(root: Path) -> dict[str, Any]:
    """读任一级实体的卡（按 `files/<kind>.json` 的 schema 反推种类）。

    只做「是不是某个实体、是哪一级」的最小判定；完整字段校验在
    `study_arca.entity.card`（值层不重复业务校验）。
    """

    for kind in ENTITY_KINDS:
        card_path = root / "files" / ENTITY_CARD_FILES[kind]
        if not card_path.is_file():
            continue
        data = _read_json(card_path)
        if not isinstance(data, Mapping):
            raise RefError(f"{card_path} 必须是 JSON 对象")
        if data.get("schema") != ENTITY_CARD_SCHEMAS[kind]:
            raise RefError(
                f"{card_path} schema 必须是 {ENTITY_CARD_SCHEMAS[kind]}，"
                f"实际 {data.get('schema')!r}"
            )
        id_field = "session_id" if kind == "session" else "entity_id"
        entity_id = data.get(id_field)
        if not isinstance(entity_id, str) or not ENTITY_ID_RES[kind].match(entity_id):
            raise RefError(f"{card_path} 的 {id_field} 形态非法：{entity_id!r}")
        return dict(data)
    raise RefError(
        "不是四级实体（缺 files/session.json|section.json|chapter.json|book.json）："
        f"{root}"
    )


def _entity_ref_at(root: Path) -> SessionRef | EntityRef:
    """由实体根目录构造引用（种类由卡 schema 决定）。"""

    card = read_entity_card(root)
    project_ref = find_ancestor_project(root)
    if card["schema"] == SESSION_CARD_SCHEMA:
        return SessionRef(
            session_id=card["session_id"], project_ref=project_ref, root_dir=root
        )
    kind = next(k for k in NARRATIVE_KINDS if ENTITY_CARD_SCHEMAS[k] == card["schema"])
    return EntityRef(
        kind=kind, entity_id=card["entity_id"], project_ref=project_ref, root_dir=root
    )


def _session_ref_at(root: Path) -> SessionRef:
    card = read_session_card(root)
    return SessionRef(
        session_id=card["session_id"],
        project_ref=find_ancestor_project(root),
        root_dir=root,
    )


def iter_entity_dirs(project_root: Path, kind: str) -> list[Path]:
    """递归列出项目根页子树下某一级实体的根目录（含对应 `files/<kind>.json`）。

    session 的直接持有子 session 住在父 session 目录内（01 §2.9.1 嵌套），故必须递归；
    叙事级实体是项目下的一级实体（与 session 同层），递归同样成立（不误伤：
    判定键是**本级**卡文件名）。附属文件区 `files/`、底座标记 `.wiki/`、模板区
    `templates/`、点目录都不进入。
    """

    if kind not in ENTITY_CARD_FILES:
        raise RefError(f"实体种类非法：{kind!r}（应为 {'/'.join(ENTITY_KINDS)}）")

    import os

    marker = Path("files") / ENTITY_CARD_FILES[kind]
    found: list[Path] = []
    if not Path(project_root).is_dir():
        return found
    for current, dirnames, _files in os.walk(project_root):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in _SESSION_SCAN_SKIP and not name.startswith(".")
        )
        here = Path(current)
        if (here / marker).is_file():
            found.append(here)
    return found


def iter_session_dirs(project_root: Path) -> list[Path]:
    """递归列出项目根页子树下的 session 根目录（含 `files/session.json` 的目录）。

    P2.5 起委托 :func:`iter_entity_dirs`（四级同一扫描口径，session 只是其中一级）。
    """

    return iter_entity_dirs(project_root, "session")


def find_ancestor_session(start: Path | None = None) -> SessionRef | None:
    """自 start 向上找最近带 `files/session.json` 的目录（session 根页）。"""

    start = _as_path(start or Path.cwd(), "start")
    for candidate in _ancestors(start):
        if (candidate / SESSION_CARD_REL).is_file():
            return _session_ref_at(candidate)
    return None


def resolve_entity(
    ref: str | Path | None = None,
    *,
    project: ProjectRef | str | Path | None = None,
    kind: str | None = None,
    start: Path | None = None,
) -> SessionRef | EntityRef:
    """四级实体解析：显式实体目录 / 实体 id（+ 所属项目）/ 祖先标记。

    `kind` 缺省时由 id 前缀或目录里的卡反推；给 `kind` 时校验一致（防「拿 chapter 目录
    当 section 用」）。
    """

    if kind is not None and kind not in ENTITY_KINDS:
        raise RefError(f"实体种类非法：{kind!r}（应为 {'/'.join(ENTITY_KINDS)}）")

    project_ref: ProjectRef | None = None
    if project is not None:
        project_ref = (
            project if isinstance(project, ProjectRef) else resolve_project(project, start=start)
        )

    if ref is None:
        start_dir = _as_path(start or Path.cwd(), "start")
        for candidate in _ancestors(start_dir):
            if any(
                (candidate / "files" / ENTITY_CARD_FILES[item]).is_file()
                for item in ENTITY_KINDS
            ):
                found = _entity_ref_at(candidate)
                if kind is not None and found.kind != kind:
                    raise RefError(
                        f"实体 {found.entity_id} 是 {found.kind}，不是 {kind}（{candidate}）"
                    )
                return found
        raise RefError(
            "找不到实体：请显式给出实体目录/ID，或在实体目录内执行"
            f"（{kind or 'session/section/chapter/book'}）"
        )

    text = str(ref)
    candidate = Path(text)
    if candidate.is_dir() or _looks_like_path(text):
        if not candidate.is_dir():
            raise RefError(f"实体目录不存在：{candidate}")
        found = _entity_ref_at(candidate)
        if kind is not None and found.kind != kind:
            raise RefError(
                f"实体 {found.entity_id} 是 {found.kind}，不是 {kind}（{candidate}）"
            )
        return found

    resolved_kind = kind or entity_kind_for_id(text)
    if resolved_kind is None or not ENTITY_ID_RES[resolved_kind].match(text):
        expected = (
            f"{ENTITY_ID_PREFIXES[resolved_kind]}-YYYYMMDD-<小写 slug>"
            if resolved_kind
            else "ses-/task-/view-/sec-/ch-/bk-YYYYMMDD-<小写 slug>"
        )
        raise RefError(
            f"实体 id 形态非法：{text!r}"
            f"（{resolved_kind or '实体'} 应为 {expected}）"
        )
    if project_ref is None:
        project_ref = find_ancestor_project(start)
    if project_ref is None:
        raise RefError(
            f"按 ID 解析实体需要所属项目：{text}（显式给项目或在项目内执行）"
        )
    direct = project_ref.root / text
    if (direct / "files" / ENTITY_CARD_FILES[resolved_kind]).is_file():
        return _entity_ref_at(direct)
    matches = [
        path
        for path in iter_entity_dirs(project_ref.root, resolved_kind)
        if path.name == text
    ]
    if not matches:
        raise RefError(
            f"{resolved_kind} 不存在：{text}（项目 {project_ref.project_id} 内未找到）"
        )
    if len(matches) > 1:
        listing = ", ".join(str(path) for path in matches)
        raise RefError(f"实体 id 在项目内重复，无法唯一解析：{text}（{listing}）")
    return _entity_ref_at(matches[0])



def resolve_session(
    ref: str | Path | None = None,
    *,
    project: ProjectRef | str | Path | None = None,
    start: Path | None = None,
) -> SessionRef:
    """Session 解析：显式 session 目录 / `session_id`（+ 所属项目）/ 祖先 `files/session.json`。

    按 id 解析时在其项目子树内递归查找（直接持有的子 session 不在项目根下），
    命中多个即报错（id 在项目内应唯一）。
    """

    project_ref: ProjectRef | None = None
    if project is not None:
        project_ref = (
            project if isinstance(project, ProjectRef) else resolve_project(project, start=start)
        )

    if ref is None:
        found = find_ancestor_session(start)
        if found is not None:
            return found
        raise RefError("找不到 session：请显式给出 session 目录/ID，或在 session 目录内执行")

    text = str(ref)
    candidate = Path(text)
    if candidate.is_dir() or _looks_like_path(text):
        if not candidate.is_dir():
            raise RefError(f"session 目录不存在：{candidate}")
        return _session_ref_at(candidate)

    if not SESSION_ID_RE.match(text):
        raise RefError(f"session_id 形态非法：{text!r}（应为 ses-/task-/view-YYYYMMDD-<小写 slug>）")
    if project_ref is None:
        project_ref = find_ancestor_project(start)
    if project_ref is None:
        raise RefError(f"按 ID 解析 session 需要所属项目：{text}（显式给项目或在项目内执行）")
    direct = project_ref.root / text
    if (direct / SESSION_CARD_REL).is_file():
        return _session_ref_at(direct)
    matches = [
        path
        for path in iter_session_dirs(project_ref.root)
        if path.name == text and (path / SESSION_CARD_REL).is_file()
    ]
    if not matches:
        raise RefError(f"session 不存在：{text}（项目 {project_ref.project_id} 内未找到）")
    if len(matches) > 1:
        listing = ", ".join(str(path) for path in matches)
        raise RefError(f"session_id 在项目内重复，无法唯一解析：{text}（{listing}）")
    return _session_ref_at(matches[0])
