"""legacy alias 注册表（P4.2 M2）：v0 ID → 新体系引用的唯一落点。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.8「ID 映射规则」——
跨域同名 ID 以「域 + 原 id」二元组映射；全部旧 ID/path 登记为 alias，
**解析只走新 ID**；旧 ID 不塞进实体卡（卡白名单硬拒未知字段）。

落点与形状
----------

- 文件：项目根页的受管 File ``files/legacy-aliases.json``（项目级语义；
  理由：alias 是「本项目内 v0 身份」的映射，随项目迁移/归档，不进 arca 全局）。
- schema：``sa.legacy-alias/1``::

      {
        "schema": "sa.legacy-alias/1",
        "project_id": "p-...",
        "updated_at": "ISO8601+00:00",
        "aliases": [
          {"domain": "cycle", "legacy_id": "q-mvp-coverage",
           "new_ref": "ses-20261026-cycle-question-q-mvp-coverage",
           "kind": "session", "original_id": "q-mvp-coverage",
           "registered_at": "ISO8601+00:00"}
        ]

``original_id``（P3-6，0.x 演进）记录 v0 原始 id；记录本身没有 id 时（合成 id
``search-query-<hash>`` / ``work-model-…``）为 ``null``。老表缺该字段按 ``null``
读入，不视为损坏。
      }

- **只写不改（追加式）**：同一 ``(domain, legacy_id)`` 只能登记一次；
  重复登记同 ``new_ref`` 是幂等 no-op，登记不同 ``new_ref`` 即冲突报错。
  不提供更新/删除 API——历史映射不可改写。

  1.0.2 的唯一例外是**状态标注**而非映射改写：preserved 条目可带
  ``folded/folded_at/storage/archive/sha256/source_dir/fixture_project`` 元数据
  （由 ``sa migrate fold`` 写入），表示「该 file_id 的字节已外置到 fixtures」。
  ``domain/legacy_id/new_ref/kind`` 四个映射字段仍然不可变。

为什么 ``domain`` 是 v0 **语义域**而不是 ID 前缀
-----------------------------------------------

v0 盘点（``research/v0-inventory.md`` §2.3）实锤：``s-0001`` 同时是来源与
synthesis review、``c-####`` 同时是 claim 与 correction、``a-####`` 同时是
answer 与 cycle artifact。**同前缀也可能跨域同名**，因此键必须是语义域
（scanner 的 ``domain`` 字段：``sources`` / ``cycle`` / ``ledger`` / ...），
不能只看前缀。P4.1 的 ``records[].domain`` 直接复用为这里的 ``domain``。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable

from .. import refs
from ..entity import _substrate

SCHEMA = "sa.legacy-alias/1"
FILENAME = "legacy-aliases.json"
MEDIA_TYPE = "application/json"

#: 规范域清单（P4.1 scanner 的 domain + 迁移器内部 group 锚点）。
#: 只做提示，不硬拒——未来域允许先落表再登记；空字符串/非字符串一律拒。
KNOWN_DOMAINS = frozenset(
    {
        "project",
        "cycle",
        "ledger",
        "sources",
        "search-queries",
        "findings",
        "provided-inputs",
        "brief-inbox",
        "work-orders",
        "work-model",
        "outputs",
        "outputs-legacy",
        "dialect",
        "references",
        "parse",
        # 迁移器内部锚点（非 v0 记录域）：聚合 session / 材料库 / preserved 包
        "group",
        "preserved",
    }
)


class AliasError(ValueError):
    """alias 表的结构错误或冲突。"""


class AliasConflict(AliasError):
    """同一 ``(domain, legacy_id)`` 已映射到不同 ``new_ref``。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AliasError(f"alias.{field} 必须是非空字符串：{value!r}")
    return value.strip()


def _root_page_id(project: refs.ProjectRef) -> str:
    record = refs.read_project_record(project.root)
    page_id = record.get("root_page_id")
    if not isinstance(page_id, str) or not page_id:
        raise AliasError(f"项目记录缺少 root_page_id：{project.root / 'record.json'}")
    return page_id


class AliasTable:
    """一个项目的 alias 表（读/追加/落盘）。

    ``load`` 在文件不存在时返回空表（首迁移）；文件存在但损坏即报错，
    不与「空表」混淆（防止一次读写事故把既有映射静默清零）。
    """

    def __init__(self, project: refs.ProjectRef, entries: Iterable[dict] | None = None):
        if not isinstance(project, refs.ProjectRef):
            raise AliasError(f"project 必须是 ProjectRef：{project!r}")
        self.project = project
        self._entries: list[dict[str, Any]] = []
        self._index: dict[tuple[str, str, str], dict[str, Any]] = {}
        for entry in entries or ():
            self._append_entry(entry, registered_at=entry.get("registered_at"))

    # -- 读 ---------------------------------------------------------------

    @classmethod
    def path_for(cls, project: refs.ProjectRef) -> Any:
        return project.root / "files" / FILENAME

    @classmethod
    def load(cls, project: refs.ProjectRef) -> "AliasTable":
        path = cls.path_for(project)
        if not path.is_file():
            return cls(project)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AliasError(f"alias 表不可读（{path}）：{exc}") from exc
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise AliasError(f"alias 表 schema 不是 {SCHEMA}：{path}")
        aliases = data.get("aliases")
        if not isinstance(aliases, list):
            raise AliasError(f"alias 表缺少 aliases 数组：{path}")
        return cls(project, aliases)

    # -- 查 ---------------------------------------------------------------

    def get(
        self, domain: str, legacy_id: str, *, kind: str | None = None
    ) -> dict[str, Any] | None:
        """查 alias；``kind`` 缺省时返回该 (domain, id) 的**第一条**（兼容旧调用）。

        P3-15：键含 kind——同域同 id 的不同落点形态（session/file/preserved）不会互相碰撞；
        需要精确匹配时显式传 ``kind``。
        """

        if kind is not None:
            return self._index.get((domain, legacy_id, kind))
        for entry in self._entries:
            if entry["domain"] == domain and entry["legacy_id"] == legacy_id:
                return entry
        return None

    def resolve(
        self, domain: str, legacy_id: str, *, kind: str | None = None
    ) -> str | None:
        entry = self.get(domain, legacy_id, kind=kind)
        return entry["new_ref"] if entry is not None else None

    @property
    def entries(self) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self._entries]

    def __len__(self) -> int:
        return len(self._entries)

    # -- 写（追加） -------------------------------------------------------

    def _append_entry(self, entry: dict, *, registered_at: str | None = None) -> dict[str, Any]:
        domain = _require_text(entry.get("domain"), "domain")
        legacy_id = _require_text(entry.get("legacy_id"), "legacy_id")
        new_ref = _require_text(entry.get("new_ref"), "new_ref")
        kind = _require_text(entry.get("kind"), "kind")
        original_id = entry.get("original_id")
        if original_id is not None and (not isinstance(original_id, str) or not original_id.strip()):
            raise AliasError(f"alias.original_id 必须是非空字符串或 null：{original_id!r}")
        key = (domain, legacy_id, kind)
        existing = self._index.get(key)
        if existing is not None:
            if existing["new_ref"] != new_ref:
                raise AliasConflict(
                    f"alias 已登记且不可改写：({domain}, {legacy_id}, kind={kind}) 已映射到 "
                    f"{existing['new_ref']!r}，拒绝改为 {new_ref!r}"
                )
            return existing
        record = {
            "domain": domain,
            "legacy_id": legacy_id,
            "new_ref": new_ref,
            "kind": kind,
            "original_id": original_id.strip() if isinstance(original_id, str) else None,
            "registered_at": registered_at or _now(),
        }
        # 1.0.2：preserved 条目的折叠状态标注（映射字段不可变，状态可带）。
        for meta_key in (
            "folded",
            "folded_at",
            "storage",
            "archive",
            "sha256",
            "source_dir",
            "fixture_project",
        ):
            if meta_key in entry and entry[meta_key] is not None:
                record[meta_key] = entry[meta_key]
        self._entries.append(record)
        self._index[key] = record
        return record

    def add(
        self,
        domain: str,
        legacy_id: str,
        new_ref: str,
        *,
        kind: str,
        original_id: str | None = None,
    ) -> dict[str, Any]:
        """追加一条映射；同键同值幂等返回既有条目，同键异值抛 :class:`AliasConflict`。"""
        return self._append_entry(
            {
                "domain": domain,
                "legacy_id": legacy_id,
                "new_ref": new_ref,
                "kind": kind,
                "original_id": original_id,
            }
        )

    # -- 落盘 -------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "project_id": self.project.project_id,
            "updated_at": _now(),
            "aliases": [dict(entry) for entry in self._entries],
        }

    def save(self) -> dict[str, Any]:
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2).encode("utf-8")
        page_id = _root_page_id(self.project)
        result = _substrate.put_file(
            self.project.space_ref,
            page_id=page_id,
            filename=FILENAME,
            payload=payload,
            media_type=MEDIA_TYPE,
        )
        return {**result, "path": str(self.path_for(self.project)), "count": len(self._entries)}


def register_alias(
    project_ref: refs.ProjectRef,
    domain: str,
    legacy_id: str,
    new_ref: str,
    *,
    kind: str,
    original_id: str | None = None,
) -> dict[str, Any]:
    """登记一条 v0 ID → 新引用的映射（追加式；同键异值即冲突）。"""

    table = AliasTable.load(project_ref)
    entry = table.add(domain, legacy_id, new_ref, kind=kind, original_id=original_id)
    saved = table.save()
    return {**entry, "saved": saved}


def resolve_legacy(
    project_ref: refs.ProjectRef,
    domain: str,
    legacy_id: str,
    *,
    kind: str | None = None,
) -> str | None:
    """解析 v0 ID → 新引用；未登记返回 ``None``（不猜测、不回退旧 ID）。"""

    entry = AliasTable.load(project_ref).get(domain, legacy_id, kind=kind)
    return entry["new_ref"] if entry is not None else None


def resolve_entry(
    project_ref: refs.ProjectRef,
    domain: str,
    legacy_id: str,
    *,
    kind: str | None = None,
) -> dict[str, Any] | None:
    """返回完整 alias 条目（含 kind），未登记返回 ``None``。"""

    entry = AliasTable.load(project_ref).get(domain, legacy_id, kind=kind)
    return dict(entry) if entry is not None else None


__all__ = [
    "AliasConflict",
    "AliasError",
    "AliasTable",
    "FILENAME",
    "KNOWN_DOMAINS",
    "SCHEMA",
    "register_alias",
    "resolve_entry",
    "resolve_legacy",
]
