"""stale-alias 修复（1.0.6）：二次 apply 场景的 preserved alias 悬空收口。

背景
----

1.0.5 修的是 ``sa migrate fold --restore`` 的 ``new_ref`` 悬空（按 sha 对齐新旧
file_id）。本模块处理**另一种**悬空，与「restore 悬空」非同根因：

- 同一 Space 上二次 ``sa migrate apply`` + ``include`` 维度变更 → ``preserve_tree``
  重 mint 新 zip file_id；而 alias 表是**追加式**（同键同值幂等、不同值不覆盖），
  老 preserved 条目继续指向第一次 apply 的 zip file_id。该 id 已随重 mint 失效
  （``new_ref`` 不在项目根页 manifest 里），``sa migrate verify`` 的
  ``alias_resolve`` 因此失据。
- 这类条目**没有** ``folded/sha256/archive`` 元数据（fresh 链未 fold），1.0.5 的
  「按旧 new_ref 查 sha 映射」通道没有输入可用。

对齐依据（经理 p104 实测确认）
------------------------------

``alias.domain`` → 磁盘现存 preserved 树 label（``PRESERVED_GROUP_LABELS`` 的显式
映射，如 ``outputs-legacy → v0-outputs-legacy``；无映射时按 ``v0-<domain>`` 推断）
→ 该树当前 zip 在项目根页 manifest 里的 file_id（``load_model`` 已按声明 sha 校验
物理字节；本模块再要求同名 ``preserved-<label>.manifest.json`` 的 ``sha256`` 与该
zip 的 File 记录一致，双重确认后才写）。

安全护栏
--------

- 只动 ``kind=preserved`` 且 ``new_ref`` 不在 manifest 的条目；其他 kind 一律不碰。
- folded 通道不败坏：条目带 ``folded`` 或 ``new_ref`` 命中折叠登记 file_id → 跳过
  （由 ``fold --restore`` 的 sha 对齐通道负责，本模块不按 domain 猜）。
- 域无对应树 / 树缺 manifest / manifest 与 zip sha 不符 / manifest schema 不符 →
  **保留悬空并如实报告**，绝不瞎指。
- ``--dry-run`` 只列动作、不写字节（默认关闭）；修复后 ``updated_at`` 刷新，
  二跑 0 悬空 0 动作（幂等）。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .. import refs
from ..entity import _substrate
from ..entity.errors import SessionError
from .alias import FILENAME as ALIAS_FILENAME
from .alias import MEDIA_TYPE as ALIAS_MEDIA_TYPE
from .alias import SCHEMA as ALIAS_SCHEMA
from .fold import ledger_folded_file_ids
from .v0.rules import PRESERVED_GROUP_LABELS

REPAIR_COMMAND = "migrate repair-aliases"
ZIP_PREFIX = "preserved-"
ZIP_SUFFIX = ".zip"
MANIFEST_SUFFIX = ".manifest.json"
PRESERVED_SCHEMA = "sa.preserved-tree/1"


class RepairError(ValueError):
    """修复命令的输入或落点错误。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 目标解析
# ---------------------------------------------------------------------------


def _resolve_targets(
    target: str | Path | refs.SpaceRef | refs.ProjectRef,
) -> tuple[refs.SpaceRef, list[refs.ProjectRef]]:
    """把 ``<space|project>`` 解析成 ``(space, [projects])``。

    - 项目目录（含 ``record.json``）→ 单个项目；
    - Space 目录 / 短名 → Space 下全部项目；
    - project_id（``p-YYYYMMDD-...``）→ 按 ID 解析（需在所属 Space 内或可解析）。
    """

    if isinstance(target, refs.SpaceRef):
        space = target
    elif isinstance(target, refs.ProjectRef):
        return target.space_ref, [target]
    else:
        path = Path(str(target))
        if path.is_dir() and (path / refs.PROJECT_RECORD_NAME).is_file():
            try:
                project = refs.resolve_project(str(path))
            except refs.RefError as exc:
                raise RepairError(f"项目无法解析：{target}（{exc}）") from exc
            return project.space_ref, [project]
        try:
            space = refs.resolve_space(target)
        except refs.RefError as space_exc:
            try:
                project = refs.resolve_project(str(target))
            except refs.RefError as project_exc:
                raise RepairError(
                    f"无法解析为 Space 或项目：{target}"
                    f"（Space：{space_exc}；项目：{project_exc}）"
                ) from project_exc
            return project.space_ref, [project]

    projects = [
        refs.resolve_project(str(entry))
        for entry in sorted(space.root.iterdir(), key=lambda item: item.name)
        if entry.is_dir() and (entry / refs.PROJECT_RECORD_NAME).is_file()
    ]
    if not projects:
        raise RepairError(f"Space 内没有项目：{space.root}")
    return space, projects


# ---------------------------------------------------------------------------
# preserved 树索引（label → 当前 zip 的 File 记录）
# ---------------------------------------------------------------------------


def _tree_index(
    model: Any, *, page_id: str, files_dir: Path
) -> dict[str, dict[str, Any]]:
    """项目根页上的 preserved 树索引：``label → {file_id, sha256, verified, reason}``。

    只认 ``preserved-<label>.zip`` 且**同名 manifest 可信**的树：manifest 必须可读、
    schema 为 ``sa.preserved-tree/1``、记录的 zip sha 与该 zip 的 File 记录一致、
    label 自洽。任一项不满足 → ``verified=False`` 并带原因（调用方据此保留悬空）。
    """

    records = {
        record.filename: record
        for record in model.files.values()
        if record.owner_page_id == page_id
    }
    trees: dict[str, dict[str, Any]] = {}
    for filename, record in records.items():
        if not (filename.startswith(ZIP_PREFIX) and filename.endswith(ZIP_SUFFIX)):
            continue
        label = filename[len(ZIP_PREFIX) : -len(ZIP_SUFFIX)]
        manifest_name = filename[: -len(ZIP_SUFFIX)] + MANIFEST_SUFFIX
        info: dict[str, Any] = {
            "label": label,
            "file_id": record.file_id,
            "sha256": record.sha256,
            "manifest_name": manifest_name,
            "verified": False,
            "reason": None,
        }
        if manifest_name not in records:
            info["reason"] = "manifest-missing"
            trees[label] = info
            continue
        try:
            manifest = json.loads(
                (files_dir / manifest_name).read_text(encoding="utf-8")
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            info["reason"] = f"manifest-unreadable:{exc}"
            trees[label] = info
            continue
        if not isinstance(manifest, dict) or manifest.get("schema") != PRESERVED_SCHEMA:
            info["reason"] = "manifest-schema"
        elif str(manifest.get("sha256") or "") != str(record.sha256 or ""):
            info["reason"] = "manifest-zip-sha-mismatch"
        elif manifest.get("label") not in (None, label):
            info["reason"] = "manifest-label-mismatch"
        else:
            info["verified"] = True
            info["source_dir"] = manifest.get("source_dir")
            info["include"] = manifest.get("include")
        trees[label] = info
    return trees


def _candidate_labels(domain: str) -> list[str]:
    """domain → 候选树 label（显式映射优先，``v0-<domain>`` 推断兜底）。"""

    labels: list[str] = []
    mapped = PRESERVED_GROUP_LABELS.get(domain)
    if mapped:
        labels.append(mapped)
    fallback = f"v0-{domain}"
    if fallback not in labels:
        labels.append(fallback)
    return labels


def _choose_tree(
    domain: str, trees: dict[str, dict[str, Any]]
) -> tuple[str | None, dict[str, Any] | None, str | None]:
    """按 domain 选树：返回 ``(label, info, reason)``。

    命中候选 label 但树未通过校验 → 立即停止并给出原因（不继续尝试下一个候选，
    避免「主映射不可信时退到弱推断」导致误指）。
    """

    candidates = _candidate_labels(domain)
    for label in candidates:
        info = trees.get(label)
        if info is None:
            continue
        if not info["verified"]:
            return label, None, f"tree-unverified:{label}:{info['reason']}"
        return label, info, None
    return None, None, "no-tree:" + "/".join(candidates)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def _read_alias_document(
    space: refs.SpaceRef, page_paths: dict[str, str], root_page: str
) -> bytes:
    page_rel = page_paths.get(root_page)
    if page_rel is None:
        raise RepairError(f"项目根页 {root_page} 没有物理落点（Page 树与目录映射不一致）")
    path = space.root / page_rel / "files" / ALIAS_FILENAME
    try:
        return path.read_bytes()
    except OSError as exc:
        raise RepairError(f"读取 alias 表失败（{path}）：{exc}") from exc


def repair_aliases(
    target: str | Path | refs.SpaceRef | refs.ProjectRef,
    *,
    project_ids: Iterable[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """修复二次 apply 后悬空的 preserved alias（``domain → v0-<domain>`` 树对齐）。

    参数
    ----
    target:
        Space 目录/短名/``SpaceRef``，或项目目录/``ProjectRef``/project_id。
    project_ids:
        可选过滤（只处理这些 ``project_id``）。
    dry_run:
        只列动作，不写任何字节。
    """

    space, projects = _resolve_targets(target)
    wanted = {str(item) for item in project_ids} if project_ids else None
    projects = [
        project
        for project in projects
        if wanted is None or project.project_id in wanted
    ]
    if not projects:
        raise RepairError(f"没有匹配的项目：{space.root}")

    try:
        model, page_paths = _substrate.load_model(space)
    except SessionError as exc:
        raise RepairError(f"Space 物理树不可用，拒绝修复：{space.root}：{exc}") from exc
    repaired_at = _now()
    project_reports: list[dict[str, Any]] = []
    total_dangling = total_repaired = total_skipped = 0
    changed_any = False

    for project in projects:
        record = refs.read_project_record(project.root)
        root_page = record.get("root_page_id")
        if not isinstance(root_page, str) or not root_page:
            raise RepairError(f"项目记录缺少 root_page_id：{project.root / 'record.json'}")

        alias_record = next(
            (
                item
                for item in model.files.values()
                if item.owner_page_id == root_page and item.filename == ALIAS_FILENAME
            ),
            None,
        )
        if alias_record is None:
            project_reports.append(
                {
                    "project_id": project.project_id,
                    "status": "no-alias-file",
                    "preserved": 0,
                    "dangling": 0,
                    "repaired": 0,
                    "skipped": 0,
                    "repairs": [],
                    "unrepaired": [],
                }
            )
            continue

        current = _read_alias_document(space, page_paths, root_page)
        try:
            document = json.loads(current.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RepairError(
                f"alias 表不可读，拒绝修复（避免丢映射）：{project.root}：{exc}"
            ) from exc
        if not isinstance(document, dict) or document.get("schema") != ALIAS_SCHEMA:
            raise RepairError(
                f"alias 表 schema 不是 {ALIAS_SCHEMA}，拒绝修复：{project.root}"
            )

        manifest_ids = {
            item.file_id
            for item in model.files.values()
            if item.owner_page_id == root_page
        }
        folded_ids = ledger_folded_file_ids(project.root)
        page_rel = page_paths.get(root_page)
        if page_rel is None:
            raise RepairError(f"项目根页 {root_page} 没有物理落点")
        trees = _tree_index(
            model, page_id=root_page, files_dir=space.root / page_rel / "files"
        )

        entries = document.get("aliases") or []
        preserved_count = sum(
            1
            for entry in entries
            if isinstance(entry, dict) and entry.get("kind") == "preserved"
        )
        dangling = 0
        repairs: list[dict[str, Any]] = []
        unrepaired: list[dict[str, Any]] = []

        for entry in entries:
            if not isinstance(entry, dict) or entry.get("kind") != "preserved":
                continue
            new_ref = entry.get("new_ref")
            if isinstance(new_ref, str) and new_ref in manifest_ids:
                continue
            dangling += 1
            domain = str(entry.get("domain") or "")
            if entry.get("folded") or (
                isinstance(new_ref, str) and new_ref in folded_ids
            ):
                unrepaired.append(
                    {
                        "domain": domain,
                        "legacy_id": entry.get("legacy_id"),
                        "new_ref": new_ref,
                        "reason": "folded-channel",
                    }
                )
                continue
            label, info, reason = _choose_tree(domain, trees)
            if info is None:
                unrepaired.append(
                    {
                        "domain": domain,
                        "legacy_id": entry.get("legacy_id"),
                        "new_ref": new_ref,
                        "reason": reason,
                    }
                )
                continue
            entry["new_ref"] = info["file_id"]
            repairs.append(
                {
                    "domain": domain,
                    "legacy_id": entry.get("legacy_id"),
                    "label": label,
                    "new_ref_before": new_ref,
                    "new_ref_after": info["file_id"],
                }
            )

        write: dict[str, Any] | None = None
        if repairs:
            document["updated_at"] = repaired_at
            payload = (
                json.dumps(document, ensure_ascii=False, indent=2) + "\n"
            ).encode("utf-8")
            if not dry_run:
                try:
                    written = _substrate.put_file(
                        space,
                        page_id=root_page,
                        filename=ALIAS_FILENAME,
                        payload=payload,
                        media_type=ALIAS_MEDIA_TYPE,
                    )
                except SessionError as exc:
                    raise RepairError(
                        f"alias 表落盘被拒绝（{project.project_id}）：{exc}"
                    ) from exc
                write = {
                    "file_id": written["file_id"],
                    "sha256": written["sha256"],
                    "updated": written["updated"],
                }
                changed_any = True

        if repairs:
            status = "would-repair" if dry_run else "repaired"
        elif dangling:
            status = "unresolved"
        else:
            status = "noop"

        total_dangling += dangling
        total_repaired += len(repairs)
        total_skipped += len(unrepaired)
        project_reports.append(
            {
                "project_id": project.project_id,
                "status": status,
                "preserved": preserved_count,
                "dangling": dangling,
                "repaired": len(repairs),
                "skipped": len(unrepaired),
                "repairs": repairs,
                "unrepaired": unrepaired,
                "write": write,
            }
        )

    if dry_run:
        status = "dry-run"
    elif total_dangling == 0:
        status = "noop"
    elif total_repaired == total_dangling:
        status = "repaired"
    elif total_repaired:
        status = "partial"
    else:
        status = "unresolved"

    return {
        "status": status,
        "command": REPAIR_COMMAND,
        "dry_run": dry_run,
        "space_ref": str(space.root),
        "changed": changed_any,
        "projects": project_reports,
        "totals": {
            "projects": len(project_reports),
            "dangling": total_dangling,
            "repaired": total_repaired,
            "skipped": total_skipped,
        },
    }


def report_lines(result: dict[str, Any]) -> list[str]:
    """人读清单（与 fold 的命令行风格一致；机器可读以 JSON 回执为准）。"""

    mode = "（dry-run，只列不写）" if result["dry_run"] else ""
    lines = [f"{REPAIR_COMMAND}{mode}：{result['status']}"]
    lines.append(f"Space：{result['space_ref']}")
    for project in result["projects"]:
        lines.append(
            f"- {project['project_id']}：preserved {project['preserved']} 条，"
            f"悬空 {project['dangling']}，修复 {project['repaired']}，"
            f"保留 {project['skipped']}（{project['status']}）"
        )
        for row in project["repairs"]:
            verb = "would-repair" if result["dry_run"] else "repaired"
            lines.append(
                f"    [{verb}] {row['domain']}:{row['legacy_id']} → "
                f"{row['label']} ({row['new_ref_after']})"
            )
        for row in project["unrepaired"]:
            lines.append(
                f"    [kept] {row['domain']}:{row['legacy_id']} → {row['reason']}"
            )
    totals = result["totals"]
    lines.append(
        f"合计：悬空 {totals['dangling']} / 修复 {totals['repaired']} / "
        f"保留 {totals['skipped']}"
    )
    return lines


__all__ = [
    "REPAIR_COMMAND",
    "RepairError",
    "repair_aliases",
    "report_lines",
]
