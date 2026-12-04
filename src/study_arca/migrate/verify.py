"""迁移报告四层复验（P2-8）：把 P4.3 的「审计员手搓脚本」变成仓内一键命令。

输入：``sa.migration-report/1``（apply 产出）与它指向的目标 Space。
输出：``study_arca.migration-verify/1``——L0 清单 / L1 身份 / L2 业务 / L3 字节。

设计口径
--------

- **只读**：不写 Space、不改报告。
- **按 id 判存在**：报告里的 ``entity_ref`` 是创建时路径，嵌套实体在 flush 后已搬入
  父 session；存在性以 **entity_id 在物理树中**为准（P2-8）。
- **L3 字节**：preserved zip 全量 sha256 + manifest 逐项抽检（源树可用时）；材料按
  报告 ``path_on_disk`` 全量比对 sha256（P2-5 的真实物理路径）。
- 源树不可用（跨机/已清理）→ 该抽检记 ``skipped``（warn），不判 fail。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .. import refs
from .alias import AliasError, AliasTable
from .fold import FoldError, ledger_entries_by_label, ledger_folded_file_ids
from .report import validate_report

VERIFY_SCHEMA = "study_arca.migration-verify/1"
LAYERS = ("L0", "L1", "L2", "L3")
_ENTITY_PREFIXES = ("ses-", "task-", "sec-", "ch-", "bk-")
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


def _file_index(project_root: Path) -> dict[str, tuple[Path, str]]:
    """file_id → (页面目录, 相对路径)：扫项目内全部 ``files/manifest.json``。"""

    index: dict[str, tuple[Path, str]] = {}
    for manifest_path in project_root.rglob("files/manifest.json"):
        page_dir = manifest_path.parent.parent
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        for entry in manifest.get("files") or []:
            if isinstance(entry, dict) and entry.get("file_id") and entry.get("path"):
                index[entry["file_id"]] = (page_dir, entry["path"])
    return index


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

    # ------------------------------------------------------------------ L0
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

    # 目标 Space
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
        if not (project_root / "record.json").is_file():
            layers["L1"].append(
                _item("L1", f"project:{v0_id}", "fail", f"项目不存在：{project_root}")
            )
            continue
        try:
            project_ref = refs.resolve_project(project_root)
        except refs.RefError as exc:  # pragma: no cover - 防御
            layers["L1"].append(_item("L1", f"project:{v0_id}", "fail", str(exc)))
            continue
        entity_paths = _entity_paths(project_root)
        file_index = _file_index(project_root)
        try:
            folded_entries = ledger_entries_by_label(project_root)
            folded_ids = ledger_folded_file_ids(project_root)
            fold_error = None
        except FoldError as exc:
            folded_entries, folded_ids = {}, set()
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

        # ---------------------------------------------------------- L1 身份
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
            bad: list[str] = []
            for entry in table.entries:
                ref = entry.get("new_ref")
                if entry.get("kind") == "project":
                    ok = ref == project_id
                elif entry.get("kind") == "preserved" and (
                    entry.get("folded") or ref in folded_ids
                ):
                    # 1.0.2：preserved 字节已折叠外置 → 解析目标是 folded 登记里的原 FileId
                    ok = ref in folded_ids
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
                    f"{len(table)} 条全部可解析" if not bad else f"{len(bad)} 条不可解析：{bad[:5]}",
                )
            )

        # ---------------------------------------------------------- L2 业务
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

        # ---------------------------------------------------------- L3 字节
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
        for row in preserved:
            label = row.get("label")
            file_id = row.get("file_id")
            ledger_entry = folded_entries.get(str(label))
            if row.get("folded") or ledger_entry is not None:
                # 1.0.2 折叠态：字节已外置，不验 zip；验登记存在性 + fixtures 锚点引用。
                folded_count += 1
                if ledger_entry is None:
                    preserved_bad.append(f"{label}:fold-registration-missing")
                    continue
                if row.get("file_id") and ledger_entry.get("file_id") != row.get("file_id"):
                    preserved_bad.append(f"{label}:fold-file-id")
                if row.get("sha256") and ledger_entry.get("sha256") != row.get("sha256"):
                    preserved_bad.append(f"{label}:fold-sha")
                if fixture is not None:
                    fixture_project = ledger_entry.get("fixture_project") or v0_id
                    if not (fixture / str(fixture_project)).is_dir():
                        anchor_bad.append(f"{label}:fixture-project-missing")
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
            located = file_index.get(file_id)
            if located is None:
                preserved_bad.append(f"{label}:zip-missing")
                continue
            page_dir, relative = located
            zip_path = page_dir / "files" / relative
            if not zip_path.is_file():
                preserved_bad.append(f"{label}:zip-path-missing")
                continue
            digest = _sha256_file(zip_path)
            if digest != row.get("sha256"):
                preserved_bad.append(f"{label}:zip-sha")
            manifest_located = file_index.get(row.get("manifest_file_id"))
            if manifest_located is None:
                preserved_bad.append(f"{label}:manifest-missing")
                continue
            manifest_path = manifest_located[0] / "files" / manifest_located[1]
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                preserved_bad.append(f"{label}:manifest-unreadable")
                continue
            if manifest.get("sha256") != digest:
                preserved_bad.append(f"{label}:manifest-zip-sha")
            entries = manifest.get("entries") or []
            source_root = Path(str(manifest.get("source_root") or ""))
            if not source_root.is_dir():
                if fixture is not None:
                    source_root = fixture / str(v0_id)
                else:
                    skipped_entries += len(entries)
                    continue
            step = max(1, len(entries) // max(1, sample))
            for entry in entries[::step][: max(1, sample)]:
                source = source_root / str(manifest.get("source_dir") or "") / entry["path"]
                checked_entries += 1
                if not source.is_file():
                    skipped_entries += 1
                    continue
                if _sha256_file(source) != entry.get("sha256"):
                    preserved_bad.append(f"{label}:entry-sha:{entry.get('path')}")
        layers["L3"].append(
            _item(
                "L3",
                f"preserved_bytes:{v0_id}",
                "fail"
                if preserved_bad
                else ("warn" if skipped_entries or anchor_bad else "ok"),
                f"{len(preserved)} 棵树；抽检 {checked_entries} 条"
                + (f"；已折叠 {folded_count} 棵（验登记+fixtures 锚点）" if folded_count else "")
                + (f"；跳过 {skipped_entries}" if skipped_entries else "")
                + (f"；{len(preserved_bad)} 个不符" if preserved_bad else "")
                + (f"；{len(anchor_bad)} 个锚点异常" if anchor_bad else "")
                + (f"；折叠登记不可读：{fold_error}" if fold_error else ""),
                bad=preserved_bad[:5],
                anchor_bad=anchor_bad[:5],
                folded=folded_count,
                skipped_entries=skipped_entries,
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
