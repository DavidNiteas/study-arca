"""迁移报告四层复验：把 的「审计员手搓脚本」变成仓内一键命令。

输入：``sa.migration-report/1``（apply 产出）与它指向的目标 Space。
输出：``study_arca.migration-verify/1``——L0 清单 / L1 身份 / L2 业务 / L3 字节。

设计口径
--------

- **只读**：不写 Space、不改报告。
- **按 id 判存在**：报告里的 ``entity_ref`` 是创建时路径，嵌套实体在 flush 后已搬入
  父 session；存在性以 **entity_id 在物理树中**为准。
- **L3 字节**：preserved zip 全量 sha256 + manifest 逐项抽检（源树可用时）；材料按
  报告 ``path_on_disk`` 全量比对 sha256。
- 源树不可用（跨机/已清理）→ 该抽检记 ``skipped``（warn），不判 fail。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .. import blob_transport, refs
from arca_wiki.adapters.filesystem import objects as wiki_objects
from arca_wiki.adapters.filesystem.layout import FILES_DIR, PROJECT_RECORD_NAME
from .alias import AliasError, AliasTable
from .fold import FoldError, load_fold_ledger
from .report import validate_report

VERIFY_SCHEMA = "study_arca.migration-verify/1"
LAYERS = ("L0", "L1", "L2", "L3")
_ENTITY_PREFIXES = ("ses-", "task-", "view-", "app-", "sec-", "ch-", "bk-")
_STATUS_ORDER = ("fail", "warn", "skipped", "ok")


class VerifyError(ValueError):
    """verify 输入错误（报告不可读/schema 不对）。"""


def _item(layer: str, name: str, status: str, detail: str, **extra: Any) -> dict:
    payload = {"layer": layer, "name": name, "status": status, "detail": detail}
    payload.update(extra)
    return payload


def _overall(items: list[dict]) -> str:
    statuses = {item["status"] for item in items}
    if "fail" in statuses:
        return "fail"
    if "warn" in statuses:
        return "warn"
    if "skipped" in statuses:
        return "skipped"
    return "ok"


def _load_report(report: Any) -> dict:
    if isinstance(report, dict):
        data = report
    else:
        path = Path(report)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise VerifyError(f"报告不可读（{path}）：{exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != "sa.migration-report/1":
        raise VerifyError("输入不是 sa.migration-report/1 报告")
    return data


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _entity_paths(project_root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for kind in ("session", "section", "chapter", "book"):
        for root in refs.iter_entity_dirs(project_root, kind):
            found[root.name] = root
    return found


def _file_index(project_root: Path) -> dict[str, tuple[Path, dict]]:
    """file_id → (页面目录, manifest 条目)：扫项目内全部 ``__files__/manifest.json``。"""

    index: dict[str, tuple[Path, dict]] = {}
    for manifest_path in project_root.rglob(f"{FILES_DIR}/manifest.json"):
        page_dir = manifest_path.parent.parent
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        for entry in manifest.get("files") or []:
            if isinstance(entry, dict) and entry.get("file_id") and entry.get("path"):
                index[entry["file_id"]] = (page_dir, entry)
    return index


def _find_entry(project_root: Path, filename: str) -> tuple[Path, dict] | None:
    """按文件名在项目内定位 manifest 条目（``--restore`` 会重新 mint file_id）。"""

    for manifest_path in project_root.rglob(f"{FILES_DIR}/manifest.json"):
        page_dir = manifest_path.parent.parent
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        for entry in manifest.get("files") or []:
            if isinstance(entry, dict) and Path(str(entry.get("path") or "")).name == filename:
                return page_dir, entry
    return None


def _entry_bytes(project_root: Path, page_dir: Path, entry: dict) -> bytes:
    """manifest 条目的权威字节：objects → 对象区；text → 物化视图。"""

    if entry.get("storage") == "objects":
        space_root = project_root.parent
        page_rel = page_dir.relative_to(space_root).as_posix()
        return wiki_objects.get(
            str(space_root),
            page_rel,
            str(entry.get("sha256") or ""),
            allow_hardlinks=blob_transport.project_allows_hardlinks(project_root),
        )
    return (page_dir / FILES_DIR / str(entry.get("path") or "")).read_bytes()


def _resolve_fixture_project(fixture_root: Path, *candidates: Any) -> str | None:
    """在 fixtures 根里解析 fixture 项目目录名（候选按序取第一个真实存在的目录）。

    折叠登记历史上可能写的是 Space ``project_id``（``p-…``）而 fixtures 目录名是 v0
    项目 id（报告 ``v0_project_id``，如 ``p-demo-project-beta-checkpoint-report``）。
    这里不再假设单一口径，而是按「目录真实存在」解析，兼容两种历史写法。
    """

    seen: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if (fixture_root / candidate).is_dir():
            return candidate
    return None


def _verify_preserved_bytes(
    row: dict,
    *,
    project_root: Path,
    file_index: dict[str, tuple[Path, dict]],
    fixture: Path | None,
    v0_id: str,
    sample: int,
    check_report_sha: bool = True,
) -> tuple[list[str], int, int]:
    """按报告行验 preserved zip/manifest 字节（未折叠态）。

    返回 ``(问题列表, 抽检条数, 跳过条数)``。``file_id`` 定位失败时按 ``archive``
    文件名兜底（``sa migrate fold --restore`` 重新 mint file_id、但保留同名 zip/manifest）。
    未折叠 Space 的正常路径仍走 ``file_id``（与 1.0.2 语义一字不差，兜底只在失败时触发）。

    ``check_report_sha``：报告行曾标注 folded（已从折叠态回填）时为 ``False``——此时
    字节是按重建路径再来的一份，报告 sha 是「折叠前原字节」的时点值，逐值相等在语义上
    不该成立；改验「回填树自洽」（zip 存在 + manifest 可读 + manifest.sha == zip digest），
    而不是拿回归字节去比原 sha。未折叠 Space 的正常路径保持 ``True``（严格逐值比对）。
    """

    bad: list[str] = []
    checked = 0
    skipped = 0
    label = row.get("label")
    archive = row.get("archive")
    located = file_index.get(row.get("file_id"))
    if located is None and archive:
        located = _find_entry(project_root, str(archive))
    if located is None:
        bad.append(f"{label}:zip-missing")
        return bad, checked, skipped
    page_dir, zip_entry = located
    try:
        zip_bytes = _entry_bytes(project_root, page_dir, zip_entry)
    except Exception as exc:  # noqa: BLE001 - 对象/物化不可读（与「路径缺失」区分）
        code = getattr(exc, "code", type(exc).__name__)
        bad.append(f"{label}:object_unreadable:{code}")
        return bad, checked, skipped
    digest = _sha256_bytes(zip_bytes)
    if check_report_sha and digest != row.get("sha256"):
        bad.append(f"{label}:zip-sha")
    manifest_located = file_index.get(row.get("manifest_file_id"))
    if manifest_located is None and isinstance(archive, str) and archive.endswith(".zip"):
        manifest_located = _find_entry(project_root, archive[: -len(".zip")] + ".manifest.json")
    if manifest_located is None:
        bad.append(f"{label}:manifest-missing")
        return bad, checked, skipped
    try:
        manifest_bytes = _entry_bytes(project_root, manifest_located[0], manifest_located[1])
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        bad.append(f"{label}:manifest-unreadable")
        return bad, checked, skipped
    if manifest.get("sha256") != digest:
        bad.append(f"{label}:manifest-zip-sha")
    entries = manifest.get("entries") or []
    source_root = Path(str(manifest.get("source_root") or ""))
    if not source_root.is_dir():
        if fixture is not None:
            source_root = fixture / str(v0_id)
        else:
            return bad, checked, len(entries)
    step = max(1, len(entries) // max(1, sample))
    for entry in entries[::step][: max(1, sample)]:
        source = source_root / str(manifest.get("source_dir") or "") / entry["path"]
        checked += 1
        if not source.is_file():
            skipped += 1
            continue
        if _sha256_file(source) != entry.get("sha256"):
            bad.append(f"{label}:entry-sha:{entry.get('path')}")
    return bad, checked, skipped


def verify_report(
    report: Any,
    *,
    sample: int = 5,
    fixture_root: str | Path | None = None,
) -> dict:
    """对一份迁移报告做 L0–L3 复验，返回 ``study_arca.migration-verify/1``。"""

    data = _load_report(report)
    fixture = Path(fixture_root) if fixture_root is not None else None
    layers: dict[str, list[dict]] = {layer: [] for layer in LAYERS}


    errors = validate_report(data)
    layers["L0"].append(
        _item(
            "L0",
            "report_schema",
            "fail" if errors else "ok",
            "报告结构非法：" + "；".join(errors[:5]) if errors else "报告结构合法",
            errors=errors,
        )
    )
    totals = data.get("totals") or {}
    projects = data.get("projects") or []
    summed = sum(
        (item.get("reconciliation") or {}).get("records_total", 0) for item in projects
    )
    layers["L0"].append(
        _item(
            "L0",
            "records_total",
            "ok" if totals.get("records_total") == summed else "fail",
            f"totals.records_total={totals.get('records_total')} / 项目求和={summed}",
        )
    )
    coverage = (data.get("plan") or {}).get("coverage") or {}
    complete = bool(coverage.get("complete")) and bool(totals.get("records_complete"))
    layers["L0"].append(
        _item(
            "L0",
            "coverage_complete",
            "ok" if complete else "fail",
            f"plan.coverage.complete={coverage.get('complete')} / totals.records_complete={totals.get('records_complete')}",
        )
    )


    target = data.get("target") or {}
    space_root = Path(str(target.get("space_ref") or ""))
    if not space_root.is_dir():
        layers["L0"].append(
            _item("L0", "space_ref", "fail", f"目标 Space 不存在：{space_root}")
        )
        return _result(data, layers)
    try:
        space = refs.resolve_space(str(space_root))
    except refs.RefError as exc:
        layers["L0"].append(_item("L0", "space_ref", "fail", str(exc)))
        return _result(data, layers)
    layers["L0"].append(
        _item("L0", "space_ref", "ok", f"目标 Space 可解析：{space.root}")
    )

    for project in projects:
        v0_id = project.get("v0_project_id")
        project_id = project.get("project_id")
        project_root = space.root / str(project_id)
        if not (project_root / PROJECT_RECORD_NAME).is_file():
            layers["L1"].append(
                _item("L1", f"project:{v0_id}", "fail", f"项目不存在：{project_root}")
            )
            continue
        try:
            project_ref = refs.resolve_project(project_root)
        except refs.RefError as exc:
            layers["L1"].append(_item("L1", f"project:{v0_id}", "fail", str(exc)))
            continue
        entity_paths = _entity_paths(project_root)
        file_index = _file_index(project_root)
        try:
            fold_ledger = load_fold_ledger(project_root)
            folded_entries = {
                str(entry.get("label")): entry
                for entry in (fold_ledger or {}).get("entries") or ()
                if isinstance(entry, dict) and entry.get("label")
            }
            folded_ids = {
                str(entry.get("file_id"))
                for entry in folded_entries.values()
                if entry.get("file_id")
            }
            folded_archives = {
                str(entry.get("archive"))
                for entry in folded_entries.values()
                if entry.get("archive")
            }
            folded_shas = {
                str(entry.get("sha256"))
                for entry in folded_entries.values()
                if entry.get("sha256")
            }
            fold_error = None
        except FoldError as exc:
            fold_ledger = None
            folded_entries, folded_ids = {}, set()
            folded_archives, folded_shas = set(), set()
            fold_error = str(exc)
        reconciliation = project.get("reconciliation") or {}
        project_legacy = project.get("project_legacy") or {}
        if project_legacy:
            record = refs.read_project_record(project_root)
            legacy_ok = (
                record.get("legacy_status") == project_legacy.get("v0_status")
                and record.get("lifecycle") == project_legacy.get("lifecycle")
            )
            layers["L1"].append(
                _item(
                    "L1",
                    f"project_legacy:{v0_id}",
                    "ok" if legacy_ok else "fail",
                    f"legacy_status={record.get('legacy_status')!r} / "
                    f"lifecycle={record.get('lifecycle')!r}",
                )
            )


        try:
            table = AliasTable.load(project_ref)
        except AliasError as exc:
            layers["L1"].append(_item("L1", f"alias:{v0_id}", "fail", str(exc)))
            table = None
        if table is not None:
            reported = (project.get("aliases") or {}).get("count")
            layers["L1"].append(
                _item(
                    "L1",
                    f"alias_count:{v0_id}",
                    "ok" if reported == len(table) else "fail",
                    f"报告 {reported} / 磁盘 {len(table)}",
                )
            )
            keys = [(e["domain"], e["legacy_id"], e["kind"]) for e in table.entries]
            layers["L1"].append(
                _item(
                    "L1",
                    f"alias_unique:{v0_id}",
                    "ok" if len(keys) == len(set(keys)) else "fail",
                    f"{len(keys)} 条，唯一键 {len(set(keys))}",
                )
            )

            preserved_archives = {
                str(row["file_id"]): str(row["archive"])
                for row in (project.get("preserved") or [])
                if row.get("file_id") and row.get("archive")
            }
            file_names = {
        Path(str(entry.get("path") or "")).name
        for _page_dir, entry in file_index.values()
    }
            bad: list[str] = []
            folded_alias = 0
            for entry in table.entries:
                ref = entry.get("new_ref")
                if entry.get("kind") == "project":
                    ok = ref == project_id
                elif entry.get("kind") == "preserved":


                    is_folded = bool(entry.get("folded") or ref in folded_ids)
                    ok = ref in file_index or ref in folded_ids
                    if not ok and is_folded:
                        ok = bool(
                            (entry.get("archive") and entry.get("archive") in folded_archives)
                            or (entry.get("sha256") and entry.get("sha256") in folded_shas)
                        )
                    if not ok:
                        archive = preserved_archives.get(str(ref))
                        ok = bool(archive and archive in file_names)
                    if ok and is_folded:
                        folded_alias += 1
                elif isinstance(ref, str) and ref.startswith(_ENTITY_PREFIXES):
                    ok = ref in entity_paths
                else:
                    ok = ref in file_index
                if not ok:
                    bad.append(f"{entry['domain']}:{entry['legacy_id']}→{ref}")
            layers["L1"].append(
                _item(
                    "L1",
                    f"alias_resolve:{v0_id}",
                    "ok" if not bad else "fail",
                    (
                        f"{len(table)} 条全部可解析"
                        + (f"（{folded_alias} 条 folded 走登记）" if folded_alias else "")
                        if not bad
                        else f"{len(bad)} 条不可解析：{bad[:5]}"
                    ),
                )
            )


        entities = project.get("entities") or []
        missing_entities = [
            item.get("entity_id") for item in entities if item.get("entity_id") not in entity_paths
        ]
        layers["L2"].append(
            _item(
                "L2",
                f"entities:{v0_id}",
                "ok" if not missing_entities else "fail",
                f"{len(entities)} 行；缺失 {len(missing_entities)}",
                missing=missing_entities[:5],
            )
        )
        appends = project.get("appends") or []
        bad_appends = [
            item.get("target") for item in appends if item.get("target") not in entity_paths
        ]
        layers["L2"].append(
            _item(
                "L2",
                f"appends:{v0_id}",
                "ok" if not bad_appends else "fail",
                f"{len(appends)} 行；目标缺失 {len(bad_appends)}",
                missing=bad_appends[:5],
            )
        )
        materials = project.get("materials") or []
        bad_materials = [
            row.get("legacy_id")
            for row in materials
            if row.get("file_id") is not None and row.get("file_id") not in file_index
        ]
        layers["L2"].append(
            _item(
                "L2",
                f"materials:{v0_id}",
                "ok" if not bad_materials else "fail",
                f"{len(materials)} 行；file_id 缺失 {len(bad_materials)}",
                missing=bad_materials[:5],
            )
        )
        layers["L2"].append(
            _item(
                "L2",
                f"counts:{v0_id}",
                "ok" if reconciliation.get("records_complete") else "fail",
                "对账 " + ("完整" if reconciliation.get("records_complete") else "不完整"),
                records_total=reconciliation.get("records_total"),
                accounted=reconciliation.get("records_accounted"),
            )
        )
        documents = project.get("documents") or []
        bad_documents = [
            row.get("path")
            for row in documents
            if row.get("file_id") is not None and row.get("file_id") not in file_index
        ]
        layers["L2"].append(
            _item(
                "L2",
                f"documents:{v0_id}",
                "ok" if not bad_documents else "fail",
                f"{len(documents)} 行语义文档；file_id 缺失 {len(bad_documents)}",
                missing=bad_documents[:5],
            )
        )


        material_bad: list[str] = []
        for row in materials:
            for file_row in row.get("files") or []:
                path = Path(str(file_row.get("path_on_disk") or ""))
                if not path.is_file():
                    material_bad.append(f"missing:{path}")
                    continue
                if _sha256_file(path) != file_row.get("sha256"):
                    material_bad.append(f"sha:{path}")
                if path.name != file_row.get("filename"):
                    material_bad.append(f"name:{path.name}")
        layers["L3"].append(
            _item(
                "L3",
                f"material_bytes:{v0_id}",
                "ok" if not material_bad else "fail",
                f"{sum(len(r.get('files') or []) for r in materials)} 个文件"
                + ("" if not material_bad else f"；{len(material_bad)} 个不符"),
                bad=material_bad[:5],
            )
        )

        document_bad: list[str] = []
        for row in documents:
            for file_row in row.get("files") or []:
                path = Path(str(file_row.get("path_on_disk") or ""))
                if not path.is_file():
                    document_bad.append(f"missing:{path}")
                    continue
                if _sha256_file(path) != file_row.get("sha256"):
                    document_bad.append(f"sha:{path}")
        layers["L3"].append(
            _item(
                "L3",
                f"document_bytes:{v0_id}",
                "ok" if not document_bad else "fail",
                f"{sum(len(r.get('files') or []) for r in documents)} 个语义文档"
                + ("" if not document_bad else f"；{len(document_bad)} 个不符"),
                bad=document_bad[:5],
            )
        )

        preserved = project.get("preserved") or []
        preserved_bad: list[str] = []
        anchor_bad: list[str] = []
        skipped_entries = 0
        checked_entries = 0
        folded_count = 0
        remint: list[str] = []
        ledger_present = fold_ledger is not None
        if ledger_present:


            ledger_labels = set(folded_entries)
            for row in preserved:
                label = str(row.get("label"))
                if label not in ledger_labels:

                    preserved_bad.append(f"{label}:fold-tree-missing")
            for row in preserved:
                label = str(row.get("label"))
                ledger_entry = folded_entries.get(label)
                if ledger_entry is None:
                    if row.get("folded"):
                        preserved_bad.append(f"{label}:fold-registration-missing")
                    else:

                        bad, checked, skipped = _verify_preserved_bytes(
                            row,
                            project_root=project_root,
                            file_index=file_index,
                            fixture=fixture,
                            v0_id=v0_id,
                            sample=sample,
                        )
                        preserved_bad.extend(bad)
                        checked_entries += checked
                        skipped_entries += skipped
                    continue
                folded_count += 1
                missing_fields = [
                    field
                    for field in ("archive", "sha256", "size", "file_count", "reconstruct")
                    if ledger_entry.get(field) in (None, "")
                ]
                if missing_fields:
                    preserved_bad.append(
                        f"{label}:fold-registration-incomplete:{'+'.join(missing_fields)}"
                    )
                if row.get("file_id") and ledger_entry.get("file_id") != row.get("file_id"):
                    remint.append(label)
                elif row.get("sha256") and ledger_entry.get("sha256") != row.get("sha256"):
                    remint.append(label)
                if fixture is not None:
                    fixture_project = _resolve_fixture_project(
                        fixture,
                        ledger_entry.get("fixture_project"),
                        v0_id,
                        project_id,
                    )
                    if fixture_project is None:
                        anchor_bad.append(f"{label}:fixture-project-missing")
                    else:
                        source_dir = ledger_entry.get("source_dir")
                        if source_dir and not (
                            fixture / fixture_project / str(source_dir)
                        ).is_dir():
                            anchor_bad.append(f"{label}:fixture-source-missing")
                    anchor = ledger_entry.get("fixtures_anchor") or {}
                    manifest_file = anchor.get("manifest_file")
                    manifest_sha = anchor.get("manifest_sha256")
                    if manifest_file and manifest_sha:
                        manifest_path = fixture / "manifests" / str(manifest_file)
                        if not manifest_path.is_file():
                            anchor_bad.append(f"{label}:fixtures-manifest-missing")
                        elif _sha256_file(manifest_path) != manifest_sha:
                            anchor_bad.append(f"{label}:fixtures-manifest-sha")
                continue
        else:


            for row in preserved:
                label = str(row.get("label"))
                stale_folded = bool(row.get("folded"))
                bad, checked, skipped = _verify_preserved_bytes(
                    row,
                    project_root=project_root,
                    file_index=file_index,
                    fixture=fixture,
                    v0_id=v0_id,
                    sample=sample,
                    check_report_sha=not stale_folded,
                )


                if stale_folded and any(item.endswith(":zip-missing") for item in bad):
                    bad = [f"{label}:fold-registration-missing"]
                preserved_bad.extend(bad)
                checked_entries += checked
                skipped_entries += skipped
        layers["L3"].append(
            _item(
                "L3",
                f"preserved_bytes:{v0_id}",
                "fail"
                if preserved_bad
                else ("warn" if skipped_entries or anchor_bad else "ok"),
                f"{len(preserved)} 棵树；抽检 {checked_entries} 条"
                + (f"；已折叠 {folded_count} 棵（验登记自洽+fixtures 锚点+树清单）" if folded_count else "")
                + (f"；{len(remint)} 棵 file_id/sha 已在 restore 后重 mint（信息性）" if remint else "")
                + (f"；跳过 {skipped_entries}" if skipped_entries else "")
                + (f"；{len(preserved_bad)} 个不符" if preserved_bad else "")
                + (f"；{len(anchor_bad)} 个锚点异常" if anchor_bad else "")
                + (f"；折叠登记不可读：{fold_error}" if fold_error else ""),
                bad=preserved_bad[:5],
                anchor_bad=anchor_bad[:5],
                folded=folded_count,
                skipped_entries=skipped_entries,
                reminted=remint[:5],
            )
        )

    return _result(data, layers)


def _result(report: dict, layers: dict[str, list[dict]]) -> dict:
    layer_rows = []
    counts = {status: 0 for status in _STATUS_ORDER}
    for layer in LAYERS:
        items = layers[layer]
        status = _overall(items) if items else "skipped"
        for item in items:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        layer_rows.append(
            {
                "id": layer,
                "status": status,
                "checks": items,
                "counts": {
                    status: sum(1 for item in items if item["status"] == status)
                    for status in _STATUS_ORDER
                },
            }
        )
    overall = _overall(
        [{"status": row["status"]} for row in layer_rows if row["status"] != "skipped"]
    )
    return {
        "schema": VERIFY_SCHEMA,
        "status": overall,
        "report": {
            "schema": report.get("schema"),
            "generated_at": report.get("generated_at"),
            "source": report.get("source"),
        },
        "target": report.get("target"),
        "layers": layer_rows,
        "counts": counts,
    }


def report_lines(result: dict) -> list[str]:
    """人读摘要（CLI 打印用）。"""

    lines = [f"迁移报告复验：{result['status']}（schema={result['schema']}）"]
    for layer in result["layers"]:
        lines.append(f"  {layer['id']}: {layer['status']}")
        for item in layer["checks"]:
            lines.append(f"    [{item['status']}] {item['name']} · {item['detail']}")
    return lines


__all__ = ["VERIFY_SCHEMA", "VerifyError", "report_lines", "verify_report"]
