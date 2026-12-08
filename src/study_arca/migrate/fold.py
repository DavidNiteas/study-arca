"""preserved 产物折叠：把 Space 内的 preserved zip/manifest 字节外置。

preserved zip 的历史使命（迁移期原字节留档）已被原生 session 归档替代。仓库/备份
体积是真实成本（两项目 16 棵树 567.6 MB ≈ 折叠前 Space 的 68.5%），而 P7 之后读命令
不再消费这些字节。因此：

- **删除** ``__files__/preserved-*.zip`` + ``__files__/preserved-*.manifest.json`` 的**受管字节
  与 File 记录**；
- **保留** preserved session 实体、alias 映射、迁移报告登记——它们仍指向原 file_id /
  sha256，只是语义从「字节在 Space 内」变成「字节在 fixtures 外部仓库，可按
  ``sa migrate fold --restore`` 从 fixtures 确定性重建」；
- 在项目根页写 ``__files__/preserved-folded.json``（``sa.preserved-fold/1``）：登记被折叠的
  标签、原 file_id/sha256、源目录、``include`` 子集过滤维度（``null`` = 全树，
  老登记缺此字段同样按全树处理）、fixture 项目与 fixtures 清单锚点——这是 folded 态
  的唯一权威登记（verify 验「登记存在性 + fixtures 锚点引用」，不再验字节）；
- 同时给 alias 的 preserved 条目加 ``folded=true`` 等元数据（映射不变，只加状态标注）。

幂等与可逆
----------

- 已折叠（zip 不在、登记一致）→ 0 动作，不重写任何文件；
- ``--restore``：按登记调用 :func:`study_arca.migrate.preserve.preserve_tree` 从
  fixtures 重新打包（确定性 zip；登记带 ``include`` 时按子集过滤重建，保证子集树
  字节与迁移时一致），sha256 与登记一致即视为回填成功，然后移除折叠登记；
  任一 sha 不符则保留登记并如实报告（不静默接受坏字节）。
- 回填成功后**同步更新 alias 的 ``new_ref``**：折叠删字节使旧 file_id 失效，
  rebuild 重 mint 新 file_id，按 ``{旧 file_id: 新 file_id}``（sha 对齐才收）把
  preserved alias 的 ``new_ref`` 改到新 id——alias 语义=指向当前字节；映射不到的
  保守留旧 ``new_ref`` 且不清 folded 标注（不静默指错）。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from arca_wiki.core.identity.ids import mint_id
from arca_wiki.core.space import commands as wiki_commands
from arca_wiki.adapters.filesystem import layout as wiki_layout
from arca_wiki.adapters.filesystem import objects as wiki_objects

from .. import refs
from .. import managed_write
from ..large_text import LargeTextError
from ..entity import _substrate
from ..entity.errors import SessionError
from .alias import FILENAME as ALIAS_FILENAME
from .preserve import MANIFEST_MEDIA_TYPE, SCHEMA as PRESERVED_SCHEMA

FOLD_SCHEMA = "sa.preserved-fold/1"
FOLD_FILENAME = "preserved-folded.json"
FOLD_MEDIA_TYPE = "application/json"
FOLD_STORAGE = "external-fixtures"

ALIAS_FOLD_KEYS = (
    "folded",
    "folded_at",
    "storage",
    "archive",
    "sha256",
    "source_dir",
    "fixture_project",
)


class FoldError(ValueError):
    """折叠/回填的输入或落点错误。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def folder_ledger_path(project_root: Path) -> Path:
    return Path(project_root) / wiki_layout.FILES_DIR / FOLD_FILENAME


def load_fold_ledger(project_root: Path) -> dict[str, Any] | None:
    """读项目折叠登记；不存在返回 ``None``，损坏抛 :class:`FoldError`。"""

    path = folder_ledger_path(project_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FoldError(f"折叠登记不可读（{path}）：{exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != FOLD_SCHEMA:
        raise FoldError(f"折叠登记 schema 不是 {FOLD_SCHEMA}：{path}")
    if not isinstance(data.get("entries"), list):
        raise FoldError(f"折叠登记缺少 entries 数组：{path}")
    return data


def ledger_entries_by_label(project_root: Path) -> dict[str, dict[str, Any]]:
    ledger = load_fold_ledger(project_root)
    if ledger is None:
        return {}
    return {
        str(entry.get("label")): entry
        for entry in ledger.get("entries") or ()
        if isinstance(entry, dict) and entry.get("label")
    }


def ledger_folded_file_ids(project_root: Path) -> set[str]:
    """登记里声明「字节已外置」的原 FileId 集合（verify 的 alias 解析用）。"""

    ledger = load_fold_ledger(project_root)
    if ledger is None:
        return set()
    ids = {
        entry.get("file_id")
        for entry in ledger.get("entries") or ()
        if isinstance(entry, dict)
    }
    return {str(item) for item in ids if item}


def _space_projects(space: refs.SpaceRef) -> list[refs.ProjectRef]:
    """Space 根下的所有项目（与 `list_projects` 同口径：直接子目录 + __record__.json）。"""

    projects: list[refs.ProjectRef] = []
    for entry in sorted(space.root.iterdir(), key=lambda item: item.name):
        if not entry.is_dir() or not (entry / wiki_layout.PROJECT_RECORD_NAME).is_file():
            continue
        projects.append(refs.resolve_project(str(entry)))
    return projects


def _load_report(report: str | Path | None) -> tuple[dict[str, Any] | None, dict[str, dict]]:
    """读迁移报告并建 project_id → project 行索引（可选输入）。"""

    if report is None:
        return None, {}
    if isinstance(report, dict):
        data = report
        path = None
    else:
        path = Path(report)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FoldError(f"迁移报告不可读（{path}）：{exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != "sa.migration-report/1":
        raise FoldError(f"输入不是 sa.migration-report/1 报告：{path}")
    index: dict[str, dict] = {}
    for project in data.get("projects") or ():
        if not isinstance(project, dict):
            continue
        for key in ("project_id", "v0_project_id"):
            value = project.get(key)
            if isinstance(value, str) and value:
                index[value] = project
        project_ref = project.get("project_ref")
        if isinstance(project_ref, str) and project_ref:
            index[Path(project_ref).name] = project
    return data, index


def _resolve_fixture_project(
    fixture_root: Path | None, candidates: Iterable[str]
) -> str:
    """把候选 fixture 项目名收敛成「fixtures 根下真实存在」的目录名；无法解析返回空串。

    Space ``project_id``（``p-…``）与 fixtures 目录名（报告 ``v0_project_id``，如
    ``p-demo-project-beta-checkpoint-report``）不是同一口径；登记必须写真实目录名，
    否则 verify/restore 按名去 fixtures 根下找会落空。给了 fixtures 根就按目录存在性
    校验（解析不到留空，由 verify 给 warn）；没给根就取首选候选（无从校验，保留最佳猜测）。
    """

    ordered: list[str] = []
    for candidate in candidates:
        if isinstance(candidate, str) and candidate and candidate not in ordered:
            ordered.append(candidate)
    if not ordered:
        return ""
    if fixture_root is None:
        return ordered[0]
    for candidate in ordered:
        if (fixture_root / candidate).is_dir():
            return candidate
    return ""


def _fixtures_anchor(fixture_root: Path | None, fixture_project: str) -> dict[str, Any] | None:
    """从 fixtures.json 取一个可核对的锚点（manifest 文件名 + sha256）。

    只读取、不改写。fixtures.json 不存在或项目不在其中 → ``None``（不伪造锚点）。
    """

    if fixture_root is None:
        return None
    index_path = fixture_root / "fixtures.json"
    if not index_path.is_file():
        return None
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    for project in data.get("projects") or ():
        if not isinstance(project, dict):
            continue
        if project.get("id") != fixture_project:
            continue
        manifest = project.get("manifest") or {}
        manifest_path = str(manifest.get("path") or "")
        return {
            "project_id": fixture_project,
            "manifest_file": Path(manifest_path).name or None,
            "manifest_sha256": manifest.get("sha256"),
            "worktree_count": (project.get("files") or {}).get("worktree_count"),
            "worktree_bytes": (project.get("files") or {}).get("worktree_bytes"),
        }
    return None


def _page_file_records(model: Any, *, page_id: str) -> list[Any]:
    return [
        record
        for record in model.files.values()
        if record.owner_page_id == page_id
    ]


def _file_record(model: Any, *, page_id: str, filename: str) -> Any | None:
    return next(
        (
            record
            for record in model.files.values()
            if record.owner_page_id == page_id and record.filename == filename
        ),
        None,
    )


def _apply_put_file(
    model: Any,
    *,
    space_root: str | Path,
    page_rel: str,
    page_id: str,
    filename: str,
    payload: bytes,
    media_type: str,
) -> tuple[Any, str, str]:
    existing = _file_record(model, page_id=page_id, filename=filename)
    file_id = existing.file_id if existing is not None else mint_id("file")
    digest = _sha256_bytes(payload)
    try:
        plan = managed_write.plan_write(space_root, page_rel, filename, payload)
    except LargeTextError as exc:
        raise FoldError(str(exc)) from exc
    model, _receipt = wiki_commands.apply_command(
        model,
        wiki_commands.PutFile(
            owner_page_id=page_id,
            filename=filename,
            media_type=media_type,
            size=len(payload),
            sha256=digest,
            file_id=file_id,
            storage=plan.storage,
        ),
    )
    return model, file_id, digest


def _apply_remove(model: Any, file_id: str) -> Any:
    model, _receipt = wiki_commands.apply_command(
        model, wiki_commands.RemoveFileFromPage(file_id=file_id)
    )
    return model


def _alias_payload_with_fold(
    current: bytes,
    *,
    by_file_id: dict[str, dict[str, Any]],
    folded_at: str,
) -> tuple[bytes, int]:
    """给 preserved alias 条目加折叠元数据；返回 ``(payload, 修改条数)``。"""

    try:
        document = json.loads(current.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FoldError(f"alias 表不可读，拒绝折叠（避免丢映射）：{exc}") from exc
    if not isinstance(document, dict) or document.get("schema") != "sa.legacy-alias/1":
        raise FoldError("alias 表 schema 不是 sa.legacy-alias/1，拒绝折叠")
    changed = 0
    for entry in document.get("aliases") or ():
        if not isinstance(entry, dict):
            continue
        info = by_file_id.get(str(entry.get("new_ref") or ""))
        if info is None or entry.get("kind") != "preserved":
            continue
        desired = {
            "folded": True,
            "folded_at": folded_at,
            "storage": FOLD_STORAGE,
            "archive": info["archive"],
            "sha256": info["sha256"],
            "source_dir": info["source_dir"],
            "fixture_project": info["fixture_project"],
        }
        if any(entry.get(key) != value for key, value in desired.items()):
            entry.update(desired)
            changed += 1
    if not changed:
        return current, 0
    document["updated_at"] = folded_at
    payload = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return payload, changed


def _alias_payload_without_fold(
    current: bytes, file_id_map: dict[str, str]
) -> tuple[bytes, int]:
    """回填后清掉 alias 上的折叠元数据，并把 ``new_ref`` 指向重建后的 file_id。

    ``file_id_map`` = ``{旧 file_id: 新 file_id}``（restore 主循环按 sha 对上的
    preserve_tree 结果收集）。alias 语义 = 指向当前字节：折叠删字节时旧 file_id
    失效，回填重新 mint 新 file_id 后映射须随字节一起更新，否则 ``new_ref`` 会
    指向已删的旧 id（``sa migrate verify`` 的 alias_resolve 失去落点）。

    边界（保守）：某条 folded alias 的旧 ``new_ref`` 不在映射里（无确定新落点，
    如异常/部分回填）→ 保留旧 ``new_ref`` 且不清 folded 标注，不静默指错。
    """

    try:
        document = json.loads(current.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FoldError(f"alias 表不可读，拒绝清理折叠标注：{exc}") from exc
    changed = 0
    for entry in document.get("aliases") or ():
        if not isinstance(entry, dict) or not entry.get("folded"):
            continue
        old_ref = entry.get("new_ref")
        new_ref = file_id_map.get(old_ref) if isinstance(old_ref, str) else None
        if new_ref is None:

            continue
        entry["new_ref"] = new_ref
        for key in ALIAS_FOLD_KEYS:
            entry.pop(key, None)
        changed += 1
    if not changed:
        return current, 0
    document["updated_at"] = _now()
    payload = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return payload, changed


def _preserved_entry(space: refs.SpaceRef, page_rel: str, filename: str) -> Any:
    try:
        entries, _ = wiki_layout.read_manifest(str(space.root), page_rel)
    except Exception:  # noqa: BLE001 - 读不出 manifest 时按「无对象」处理
        return None
    return next((item for item in entries if Path(item.path).name == filename), None)


def _read_physical(
    space: refs.SpaceRef, page_paths: dict[str, str], *, page_id: str, filename: str
) -> bytes:
    page_rel = page_paths.get(page_id)
    if page_rel is None:
        raise FoldError(f"页 {page_id} 没有物理落点（Page 树与目录映射不一致）")
    path = space.root / page_rel / wiki_layout.FILES_DIR / filename
    if path.is_file():
        return path.read_bytes()
    # M2：二进制 preserved 走 Page 对象区，没有物化副本
    entry = _preserved_entry(space, page_rel, filename)
    if entry is not None and entry.uses_objects:
        try:
            return wiki_objects.get(
                str(space.root),
                page_rel,
                entry.sha256,
                allow_hardlinks=_substrate.page_allows_hardlinks(space, page_rel),
            )
        except Exception as exc:  # noqa: BLE001
            raise FoldError(f"读取对象失败（{entry.sha256[:12]}…）：{exc}") from exc
    try:
        return path.read_bytes()
    except OSError as exc:
        raise FoldError(f"读取受管文件失败（{path}）：{exc}") from exc


def _unlink_physical(
    space: refs.SpaceRef, page_paths: dict[str, str], *, page_id: str, filename: str
) -> str | None:
    page_rel = page_paths.get(page_id)
    if page_rel is None:
        return "no-page-path"
    path = space.root / page_rel / wiki_layout.FILES_DIR / filename
    try:
        os.unlink(path)
        return None
    except FileNotFoundError:
        entry = _preserved_entry(space, page_rel, filename)
        if entry is not None and entry.uses_objects:
            try:
                wiki_objects.remove(
                    str(space.root),
                    page_rel,
                    entry.sha256,
                    allow_hardlinks=_substrate.page_allows_hardlinks(space, page_rel),
                )
            except Exception as exc:  # noqa: BLE001
                return f"unlink-failed:{exc}"
            return None
        return None
    except OSError as exc:
        return f"unlink-failed:{exc}"
    return None


def fold_preserved(
    target: str | Path | refs.SpaceRef,
    *,
    report: str | Path | None = None,
    fixture_root: str | Path | None = None,
    project_ids: Iterable[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """把 Space 内 preserved zip/manifest 折叠到外部 fixtures（幂等）。

    参数
    ----
    target:
        Space 目录/短名/``SpaceRef``（项目级折叠不提供——preserved 字节在项目根页，
        但折叠登记与 alias 清理都是项目内事务；按 Space 一次处理更不容易漏项目）。
    report:
        可选迁移报告：用于补全 ``group_id`` / ``v0_project_id``，并在成功后把
        preserved 行标注 ``folded=true``（报告仍是外部文件，不搬进 Space）。
    fixture_root:
        可选 fixtures 根：登记 fixtures 锚点（fixtures.json 的 manifest 文件名+sha）。
    project_ids:
        可选过滤（只处理这些 ``project_id``）。
    dry_run:
        只列动作，不写任何字节。
    """

    space = target if isinstance(target, refs.SpaceRef) else refs.resolve_space(target)
    report_data, report_index = _load_report(report)
    report_path = Path(report) if isinstance(report, (str, Path)) else None
    fixture = Path(fixture_root) if fixture_root is not None else None
    wanted = {str(item) for item in project_ids} if project_ids else None
    projects = [
        item for item in _space_projects(space)
        if wanted is None or item.project_id in wanted
    ]
    if not projects:
        raise FoldError(f"Space 内没有可处理的项目：{space.root}")

    model, page_paths = _substrate.load_model(space)
    folded_at = _now()
    blobs: dict[str, bytes] = {}
    actions: list[dict[str, Any]] = []
    changed = False
    report_rows: list[dict[str, Any]] = []
    ids_to_remove: list[str] = []
    files_to_unlink: list[tuple[str, str, str]] = []
    objects_to_remove: list[tuple[str, str]] = []

    for project in projects:
        record = refs.read_project_record(project.root)
        root_page = record.get("root_page_id")
        if not isinstance(root_page, str) or not root_page:
            raise FoldError(f"项目记录缺少 root_page_id：{project.root / wiki_layout.PROJECT_RECORD_NAME}")
        existing_ledger = load_fold_ledger(project.root)
        existing_entries = {
            str(entry.get("label")): entry
            for entry in (existing_ledger or {}).get("entries") or ()
            if isinstance(entry, dict) and entry.get("label")
        }
        records = _page_file_records(model, page_id=root_page)
        zip_records = sorted(
            (
                item
                for item in records
                if item.filename.startswith("preserved-") and item.filename.endswith(".zip")
            ),
            key=lambda item: item.filename,
        )
        manifest_records = {
            item.filename: item
            for item in records
            if item.filename.startswith("preserved-")
            and item.filename.endswith(".manifest.json")
        }
        report_project = (
            report_index.get(project.project_id)
            or report_index.get(str(record.get("project_id") or ""))
            or report_index.get(project.root.name)
        )

        new_entries: dict[str, dict[str, Any]] = {}
        project_removals: list[str] = []
        for zip_record in zip_records:
            label = zip_record.filename[len("preserved-") : -len(".zip")]
            manifest_name = f"{zip_record.filename[:-4]}.manifest.json"
            manifest_record = manifest_records.get(manifest_name)
            if manifest_record is None:
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "skipped",
                        "message": "zip 缺少同名 manifest，无法确认源目录与 sha（不折叠）",
                    }
                )
                continue
            try:
                manifest = json.loads(
                    _read_physical(
                        space, page_paths, page_id=root_page, filename=manifest_name
                    ).decode("utf-8")
                )
            except (FoldError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "skipped",
                        "message": f"manifest 不可读，不折叠：{exc}",
                    }
                )
                continue
            if not isinstance(manifest, dict) or manifest.get("schema") != PRESERVED_SCHEMA:
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "skipped",
                        "message": "manifest schema 不符，不折叠",
                    }
                )
                continue
            if manifest.get("sha256") != zip_record.sha256:
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "skipped",
                        "message": "manifest 记录的 zip sha 与 File 记录不一致，不折叠",
                    }
                )
                continue

            label = str(manifest.get("label") or label)
            fixture_candidates = []
            if isinstance(report_project, dict) and report_project.get("v0_project_id"):
                fixture_candidates.append(str(report_project["v0_project_id"]))
            fixture_candidates.append(project.project_id)
            fixture_project = _resolve_fixture_project(fixture, fixture_candidates)
            previous = existing_entries.get(label)
            same = bool(
                previous
                and previous.get("file_id") == zip_record.file_id
                and previous.get("sha256") == zip_record.sha256
                and previous.get("manifest_file_id") == manifest_record.file_id
            )
            group_id = (
                str(report_project.get("group_id") or f"preserved-{label}")
                if isinstance(report_project, dict)
                else f"preserved-{label}"
            )
            if isinstance(report_project, dict):
                for row in report_project.get("preserved") or ():
                    if isinstance(row, dict) and row.get("label") == manifest.get("label"):
                        group_id = str(row.get("group_id") or group_id)
                        break
            entry = {
                "label": label,
                "group_id": group_id,
                "archive": zip_record.filename,
                "file_id": zip_record.file_id,
                "sha256": zip_record.sha256,
                "size": zip_record.size,
                "file_count": manifest.get("file_count"),
                "total_bytes": manifest.get("total_bytes"),
                "manifest": manifest_name,
                "manifest_file_id": manifest_record.file_id,
                "manifest_sha256": manifest_record.sha256,
                "source_dir": manifest.get("source_dir"),


                "include": manifest.get("include"),
                "source_root": manifest.get("source_root"),
                "fixture_project": fixture_project,
                "fixtures_anchor": _fixtures_anchor(fixture, fixture_project),
                "storage": FOLD_STORAGE,
                "folded_at": previous.get("folded_at") if same and previous else folded_at,
                "reconstruct": "sa migrate fold --restore --fixtures <fixtures-root>",
            }
            new_entries[label] = entry
            actions.append(
                {
                    "project_id": project.project_id,
                    "label": label,
                    "archive": zip_record.filename,
                    "status": "would-fold" if dry_run else "folded",
                    "size": zip_record.size,
                    "file_count": manifest.get("file_count"),
                    "total_bytes": manifest.get("total_bytes"),
                    "fixture_project": fixture_project,
                }
            )
            report_rows.append(
                {
                    "project_id": project.project_id,
                    "v0_project_id": fixture_project,
                    "label": label,
                    "file_id": zip_record.file_id,
                    "sha256": zip_record.sha256,
                }
            )
            if not dry_run:
                ids_to_remove.extend((zip_record.file_id, manifest_record.file_id))
                project_removals.extend((zip_record.file_id, manifest_record.file_id))
                if getattr(zip_record, "storage", "") == "objects":
                    objects_to_remove.append((page_paths.get(root_page, ""), zip_record.sha256))
                else:
                    files_to_unlink.append((root_page, zip_record.filename, "zip"))
                files_to_unlink.append((root_page, manifest_name, "manifest"))


        merged = dict(existing_entries)
        merged.update(new_entries)
        if merged:
            folded_at_for_ledger = (
                existing_ledger.get("folded_at")
                if existing_ledger and merged == existing_entries
                else folded_at
            )
            ledger_document = {
                "schema": FOLD_SCHEMA,
                "project_id": project.project_id,
                "folded_at": folded_at_for_ledger,
                "storage": FOLD_STORAGE,
                "note": (
                    "preserved 字节已外置到 fixtures 外部仓库；本登记保留原 file_id/sha256 与"
                    "重建路径。verify 对 folded 条目验登记存在性 + fixtures 锚点引用，不再验字节。"
                ),
                "entries": [merged[key] for key in sorted(merged)],
            }
            same_ledger = bool(existing_ledger and existing_ledger == ledger_document)
            if not same_ledger:
                payload = (
                    json.dumps(ledger_document, ensure_ascii=False, indent=2) + "\n"
                ).encode("utf-8")
                if not dry_run:
                    model, _ledger_id, _digest = _apply_put_file(
                        model,
                        space_root=space.root,
                        page_rel=page_paths.get(root_page, ""),
                        page_id=root_page,
                        filename=FOLD_FILENAME,
                        payload=payload,
                        media_type=FOLD_MEDIA_TYPE,
                    )
                    blobs[_ledger_id] = payload
                    changed = True
            elif not dry_run and not zip_records:
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": None,
                        "status": "already-folded",
                        "message": f"{len(merged)} 棵树已在折叠登记中（0 动作）",
                    }
                )


        alias_record = _file_record(model, page_id=root_page, filename=ALIAS_FILENAME)
        if alias_record is not None and new_entries:
            by_file_id = {
                str(entry["file_id"]): entry for entry in new_entries.values()
            }
            try:
                current = _read_physical(
                    space, page_paths, page_id=root_page, filename=ALIAS_FILENAME
                )
            except FoldError:
                current = b""
            if current and by_file_id:
                annotated, count = _alias_payload_with_fold(
                    current, by_file_id=by_file_id, folded_at=folded_at
                )
                if count:
                    actions.append(
                        {
                            "project_id": project.project_id,
                            "label": None,
                            "status": "alias-annotated",
                            "message": f"{count} 条 preserved alias 标注 folded=true",
                        }
                    )
                    if not dry_run:
                        model, alias_id, _digest = _apply_put_file(
                            model,
                            space_root=space.root,
                            page_rel=page_paths.get(root_page, ""),
                            page_id=root_page,
                            filename=ALIAS_FILENAME,
                            payload=annotated,
                            media_type=MANIFEST_MEDIA_TYPE,
                        )
                        blobs[alias_id] = annotated
                        changed = True


        for file_id in project_removals:
            model = _apply_remove(model, file_id)
            changed = True

    if not dry_run and changed:


        try:
            _substrate.save_model(space, model, page_paths=page_paths, blobs=blobs)
        except SessionError as exc:
            raise FoldError(f"折叠落盘被拒绝：{exc}") from exc
        unlink_errors: list[str] = []
        for page_id, filename, _kind in files_to_unlink:
            problem = _unlink_physical(
                space, page_paths, page_id=page_id, filename=filename
            )
            if problem:
                unlink_errors.append(f"{filename}:{problem}")
        for page_rel, sha256 in objects_to_remove:
            try:
                wiki_objects.remove(
                    str(space.root),
                    page_rel,
                    sha256,
                    allow_hardlinks=_substrate.page_allows_hardlinks(space, page_rel),
                )
            except Exception as exc:  # noqa: BLE001
                unlink_errors.append(f"objects/{sha256[:12]}:{exc}")
        if unlink_errors:
            actions.append(
                {
                    "project_id": None,
                    "label": None,
                    "status": "unlink-incomplete",
                    "message": "字节删除未完成（重跑 fold 会继续）："
                    + "；".join(unlink_errors[:5]),
                }
            )
    elif dry_run and ids_to_remove:
        pass


    report_written = False
    if (
        not dry_run
        and report_path is not None
        and report_data is not None
        and report_rows
    ):
        report_written = _annotate_report(report_data, report_rows, folded_at, report_path)

    folded_count = sum(1 for item in actions if item["status"] in ("folded", "would-fold"))
    already_count = sum(1 for item in actions if item["status"] == "already-folded")
    if dry_run:
        status = "dry-run"
    elif changed:
        status = "folded"
    elif already_count or not actions:
        status = "noop"
    else:
        status = "partial"
    payload: dict[str, Any] = {
        "status": status,
        "command": "migrate fold",
        "dry_run": dry_run,
        "space_ref": str(space.root),
        "report": str(report) if report is not None else None,
        "report_annotated": report_written,
        "fixtures": str(fixture) if fixture is not None else None,
        "folded": folded_count,
        "already_folded": already_count,
        "actions": actions,
        "trash": {
            "removed_files": len(files_to_unlink) if not dry_run else 0,
            "removed_ids": len(ids_to_remove),
            "bytes": sum(item.get("size") or 0 for item in actions if item.get("size")),
        },
    }
    return payload


def _annotate_report(
    data: dict[str, Any],
    rows: list[dict[str, Any]],
    folded_at: str,
    path: Path,
) -> bool:
    """把 folded 状态写回报告 preserved 行（按 project_id/label/file_id 匹配）。"""

    wanted = {
        (row["project_id"], row["label"], row["file_id"]) for row in rows
    }
    changed = 0
    for project in data.get("projects") or ():
        if not isinstance(project, dict):
            continue
        project_id = project.get("project_id")
        for row in project.get("preserved") or ():
            if not isinstance(row, dict):
                continue
            key = (project_id, row.get("label"), row.get("file_id"))
            if key not in wanted:
                continue
            desired = {
                "folded": True,
                "folded_at": folded_at,
                "storage": FOLD_STORAGE,
                "archived_external": True,
                "reconstruct": "sa migrate fold --restore --fixtures <fixtures-root>",
            }
            if any(row.get(key_) != value for key_, value in desired.items()):
                row.update(desired)
                changed += 1
    if not changed:
        return False
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return True


def restore_preserved(
    target: str | Path | refs.SpaceRef,
    *,
    fixture_root: str | Path,
    project_ids: Iterable[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """从 fixtures 按折叠登记回填 preserved zip/manifest；成功后清折叠登记。

    ``fixture_root`` 下应有 ``<fixture_project>/<source_dir>``。重建走
    :func:`preserve_tree`（确定性 zip），sha256 必须与登记一致才算成功。
    """

    from .preserve import preserve_tree

    space = target if isinstance(target, refs.SpaceRef) else refs.resolve_space(target)
    fixture = Path(fixture_root)
    if not fixture.is_dir():
        raise FoldError(f"fixtures 根不存在：{fixture}")
    wanted = {str(item) for item in project_ids} if project_ids else None
    projects = [
        item for item in _space_projects(space)
        if wanted is None or item.project_id in wanted
    ]
    if not projects:
        raise FoldError(f"Space 内没有可处理的项目：{space.root}")

    actions: list[dict[str, Any]] = []

    restored_projects: list[tuple[refs.ProjectRef, dict[str, str]]] = []
    errors = 0
    for project in projects:
        ledger = load_fold_ledger(project.root)
        if ledger is None:
            continue
        all_ok = True
        file_id_map: dict[str, str] = {}
        for entry in ledger.get("entries") or ():
            label = entry.get("label")
            fixture_project = _resolve_fixture_project(
                fixture, (entry.get("fixture_project"), project.project_id)
            ) or str(entry.get("fixture_project") or project.project_id)
            source_dir = entry.get("source_dir")
            if not label or not isinstance(source_dir, str):
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "error",
                        "message": "折叠登记缺少 label/source_dir，无法重建",
                    }
                )
                errors += 1
                all_ok = False
                continue
            source_root = fixture / str(fixture_project)
            if not source_root.is_dir():
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "error",
                        "message": f"fixtures 项目目录不存在：{source_root}",
                    }
                )
                errors += 1
                all_ok = False
                continue
            if dry_run:
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "would-restore",
                        "source": str(source_root / source_dir),
                    }
                )
                continue
            try:
                result = preserve_tree(
                    project,
                    source_dir,
                    label=label,
                    include=entry.get("include"),
                    source_root=source_root,
                )
            except Exception as exc:  # noqa: BLE001
                actions.append(
                    {
                        "project_id": project.project_id,
                        "label": label,
                        "status": "error",
                        "message": f"重建失败：{exc}",
                    }
                )
                errors += 1
                all_ok = False
                continue
            sha_ok = result.get("sha256") == entry.get("sha256")
            actions.append(
                {
                    "project_id": project.project_id,
                    "label": label,
                    "status": "restored" if sha_ok else "sha-mismatch",
                    "sha256": result.get("sha256"),
                    "expected_sha256": entry.get("sha256"),
                    "include": entry.get("include"),
                }
            )


            old_id = entry.get("file_id")
            new_id = result.get("file_id")
            if (
                sha_ok
                and isinstance(old_id, str)
                and old_id
                and isinstance(new_id, str)
                and new_id
            ):
                file_id_map[old_id] = new_id
            if not sha_ok:
                errors += 1
                all_ok = False
        if all_ok and not dry_run:
            restored_projects.append((project, file_id_map))

    if not dry_run:
        for project, file_id_map in restored_projects:
            _clear_fold_registration(space, project, file_id_map)

    return {
        "status": "dry-run" if dry_run else ("restored" if not errors else "partial"),
        "command": "migrate fold",
        "mode": "restore",
        "dry_run": dry_run,
        "space_ref": str(space.root),
        "fixtures": str(fixture),
        "restored": sum(1 for item in actions if item["status"] == "restored"),
        "errors": errors,
        "actions": actions,
    }


def _clear_fold_registration(
    space: refs.SpaceRef,
    project: refs.ProjectRef,
    file_id_map: dict[str, str] | None = None,
) -> None:
    """回填成功后删除折叠登记文件，清掉 alias 的 folded 元数据并更新 new_ref。

    ``file_id_map`` = ``{旧 file_id: 新 file_id}``：把 alias 的 ``new_ref`` 从折叠前
    旧 id 改到 rebuild 后的新 id（alias 语义=指向当前字节）；缺省空映射=只清标注。
    """

    model, page_paths = _substrate.load_model(space)
    record = refs.read_project_record(project.root)
    root_page = record.get("root_page_id")
    if not isinstance(root_page, str) or not root_page:
        raise FoldError(f"项目记录缺少 root_page_id：{project.root / wiki_layout.PROJECT_RECORD_NAME}")
    blobs: dict[str, bytes] = {}
    ledger_record = _file_record(model, page_id=root_page, filename=FOLD_FILENAME)
    if ledger_record is not None:
        model = _apply_remove(model, ledger_record.file_id)
    alias_record = _file_record(model, page_id=root_page, filename=ALIAS_FILENAME)
    if alias_record is not None:
        try:
            current = _read_physical(
                space, page_paths, page_id=root_page, filename=ALIAS_FILENAME
            )
        except FoldError:
            current = b""
        if current:
            cleaned, count = _alias_payload_without_fold(current, file_id_map or {})
            if count:
                model, alias_id, _digest = _apply_put_file(
                    model,
                    space_root=space.root,
                    page_rel=page_paths.get(root_page, ""),
                    page_id=root_page,
                    filename=ALIAS_FILENAME,
                    payload=cleaned,
                    media_type=MANIFEST_MEDIA_TYPE,
                )
                blobs[alias_id] = cleaned
    try:
        _substrate.save_model(space, model, page_paths=page_paths, blobs=blobs)
    except SessionError as exc:
        raise FoldError(f"清理折叠登记落盘被拒绝：{exc}") from exc


    if ledger_record is not None:
        problem = _unlink_physical(
            space, page_paths, page_id=root_page, filename=FOLD_FILENAME
        )
        if problem:
            raise FoldError(f"折叠登记文件删除失败（{FOLD_FILENAME}）：{problem}")


def report_lines(payload: dict[str, Any]) -> list[str]:
    """人读摘要（CLI 打印用）。"""

    mode = "restore" if payload.get("mode") == "restore" else "fold"
    head = f"preserved {mode}（{'dry-run' if payload.get('dry_run') else 'apply'}）· {payload['status']}"
    if payload.get("space_ref"):
        head += f" · {payload['space_ref']}"
    lines = [head]
    for action in payload.get("actions") or ():
        label = action.get("label") or "-"
        projection = action.get("project_id") or "-"
        message = action.get("message") or ""
        size = action.get("size")
        suffix = f"（{size} B）" if size else ""
        lines.append(f"  [{action.get('status')}] {projection} · {label}{suffix} {message}".rstrip())
    if payload.get("mode") != "restore":
        trash = payload.get("trash") or {}
        if trash:
            lines.append(
                f"  删除 {trash.get('removed_files')} 个物理文件 / "
                f"{trash.get('removed_ids')} 条 File 记录"
            )
    if payload.get("report_annotated"):
        lines.append("  迁移报告 preserved 行已标注 folded=true")
    return lines


__all__ = [
    "ALIAS_FOLD_KEYS",
    "FOLD_FILENAME",
    "FOLD_SCHEMA",
    "FOLD_STORAGE",
    "FoldError",
    "fold_preserved",
    "folder_ledger_path",
    "ledger_entries_by_label",
    "ledger_folded_file_ids",
    "load_fold_ledger",
    "report_lines",
    "restore_preserved",
]
