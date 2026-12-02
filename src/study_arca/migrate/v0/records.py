"""v0 记录级解析：核心 JSON → 记录数组。

原则：
- **原 id 原样保留**，另标 ``domain``——v0 存在跨域同名 ID
  （``s-``/``c-``/``a-``/``p-``/``r-``/``q-``/``d-``），不能只按 id 字符串映射。
- **原字段全量转存**，不裁剪——语义取舍留 P4.2。
- 单文件/单行解析失败 → ``parse-error`` 记录（含原始字节摘要），不中断整体。
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

#: 解析失败时内联原始字节的上限（超过则只留 sha256/长度）。
RAW_INLINE_LIMIT = 64 * 1024

#: 记录容器（文档性登记）：相对路径模式 → 记录域。
#: 实际抽取分支见 ``extract_records``；不同容器可能产生多个记录 kind。
CONTAINERS = {
    "project.json": "project",
    "work-orders": "work-orders",
    "brief/provided/manifest.json": "provided-inputs",
    "brief/inbox": "brief-inbox",
    "dialect/dialect.json": "dialect",
    "references/index.json": "references",
    "references/ref-": "references",
    "search": "sources",
    "analysis/findings": "findings",
    "research/cycle.json": "cycle",
    "synthesis/ledger.json": "ledger",
    "work-model/model.json": "work-model",
    "outputs": "outputs",
}


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _error_record(rel: str, data: bytes, error: Exception, *, line: int | None = None) -> dict:
    source = rel if line is None else f"{rel}#line {line}"
    record: dict[str, Any] = {
        "kind": "parse-error",
        "domain": "parse",
        "id": None,
        "source": source,
        "error": f"{type(error).__name__}: {error}",
        "raw_bytes_sha256": _sha256(data),
        "raw_bytes_length": len(data),
    }
    if len(data) <= RAW_INLINE_LIMIT:
        record["raw_base64"] = base64.b64encode(data).decode("ascii")
    return record


def _load_json(rel: str, path: Path) -> tuple[Any | None, dict | None, bytes | None]:
    """返回 (data, error_record, raw_bytes)。"""
    try:
        raw = _read_bytes(path)
    except OSError as exc:
        return None, _error_record(rel, b"", exc), None
    try:
        return json.loads(raw.decode("utf-8-sig")), None, raw
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, _error_record(rel, raw, exc), raw


def _rec(kind: str, domain: str, record_id: Any, source: str, data: Any) -> dict:
    return {"kind": kind, "domain": domain, "id": record_id, "source": source, "data": data}


def _list_container(data: Any, key: str) -> list:
    if isinstance(data, dict) and isinstance(data.get(key), list):
        return data[key]
    return []


def extract_records(project_dir: Path, rel_paths: Iterable[str]) -> tuple[list[dict], list[dict]]:
    """解析一个 v0 项目目录，返回 (records, documents)。

    ``documents`` 是容器级摘要（路径/类型/schema/记录数），不含业务字段副本。
    """
    records: list[dict] = []
    documents: list[dict] = []

    for rel in sorted(rel_paths):
        path = project_dir / rel
        name = rel.rsplit("/", 1)[-1]

        if rel == "project.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            documents.append({"path": rel, "type": "project", "schema": _schema(data), "keys": _keys(data)})
            records.append(_rec("project", "project", _get_id(data), rel, data))
            continue

        if rel.startswith("work-orders/") and name.startswith("wo-") and name.endswith(".json"):
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            records.append(_rec("work-order", "work-orders", _get_id(data), rel, data))
            continue

        if rel == "brief/provided/manifest.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            items = _list_container(data, "items")
            documents.append({"path": rel, "type": "provided-inputs", "schema": _schema(data), "record_count": len(items)})
            for index, item in enumerate(items):
                records.append(_rec("provided-input", "provided-inputs", _get_id(item), f"{rel}#items[{index}]", item))
            continue

        if rel.startswith("brief/inbox/") and name.endswith(".json"):
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            if isinstance(data, list):
                documents.append({"path": rel, "type": "brief-inbox", "record_count": len(data)})
                for index, item in enumerate(data):
                    records.append(_rec("brief-inbox-entry", "brief-inbox", _get_id(item), f"{rel}#[{index}]", item))
            else:
                documents.append({"path": rel, "type": "brief-inbox", "record_count": 1})
                records.append(_rec("brief-inbox", "brief-inbox", _get_id(data), rel, data))
            continue

        if rel == "dialect/dialect.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            records.append(_rec("dialect", "dialect", _get_id(data), rel, data))
            continue

        if rel == "references/index.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            refs = _list_container(data, "references")
            documents.append({"path": rel, "type": "references-index", "schema": _schema(data), "record_count": len(refs)})
            for index, item in enumerate(refs):
                records.append(_rec("reference", "references", _get_id(item), f"{rel}#references[{index}]", item))
            continue

        if rel.startswith("references/ref-") and name == "manifest.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            records.append(_rec("reference-manifest", "references", _get_id(data), rel, data))
            continue

        if name == "meta.json" and rel.startswith("search/s-") and len(rel.split("/")) == 3:
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            records.append(_rec("source", "sources", _get_id(data), rel, data))
            continue

        if rel == "search/queries.jsonl":
            try:
                raw = _read_bytes(path)
            except OSError as exc:
                records.append(_error_record(rel, b"", exc))
                continue
            count = 0
            for line_no, line in enumerate(raw.splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line.decode("utf-8-sig"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    records.append(_error_record(rel, line, exc, line=line_no))
                    continue
                count += 1
                records.append(_rec("search-query", "search-queries", None, f"{rel}#line {line_no}", item))
            documents.append({"path": rel, "type": "search-queries", "record_count": count})
            continue

        if rel in (
            "analysis/findings/claims.json",
            "analysis/findings/facts.json",
            "analysis/findings/conflicts.json",
        ):
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            key, kind = {
                "claims.json": ("claims", "finding.claim"),
                "facts.json": ("facts", "finding.fact"),
                "conflicts.json": ("conflicts", "finding.conflict"),
            }[name]
            items = _list_container(data, key)
            documents.append({"path": rel, "type": f"findings-{key}", "record_count": len(items)})
            for index, item in enumerate(items):
                records.append(_rec(kind, "findings", _get_id(item), f"{rel}#{key}[{index}]", item))
            continue

        if rel == "research/cycle.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            items = _list_container(data, "records")
            documents.append({"path": rel, "type": "record-cycle", "schema": _schema(data), "record_count": len(items)})
            for index, item in enumerate(items):
                rtype = item.get("type") if isinstance(item, dict) else None
                kind = f"cycle.{rtype}" if isinstance(rtype, str) else "cycle.unknown"
                records.append(_rec(kind, "cycle", _get_id(item), f"{rel}#records[{index}]", item))
            continue

        if rel == "synthesis/ledger.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            items = _list_container(data, "records")
            documents.append({"path": rel, "type": "record-ledger", "schema": _schema(data), "record_count": len(items)})
            for index, item in enumerate(items):
                rtype = item.get("type") if isinstance(item, dict) else None
                kind = f"ledger.{rtype}" if isinstance(rtype, str) else "ledger.unknown"
                records.append(_rec(kind, "ledger", _get_id(item), f"{rel}#records[{index}]", item))
            continue

        if rel == "work-model/model.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            items = _list_container(data, "items")
            unknowns = _list_container(data, "unknowns")
            documents.append(
                {
                    "path": rel,
                    "type": "work-model",
                    "schema": _schema(data),
                    "record_count": len(items) + len(unknowns),
                }
            )
            for index, item in enumerate(items):
                records.append(_rec("work-model.item", "work-model", _get_id(item), f"{rel}#items[{index}]", item))
            for index, item in enumerate(unknowns):
                records.append(_rec("work-model.unknown", "work-model", _get_id(item), f"{rel}#unknowns[{index}]", item))
            continue

        if rel == "outputs/registry.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            items = _list_container(data, "records")
            documents.append({"path": rel, "type": "outputs-registry", "schema": _schema(data), "record_count": len(items)})
            for index, item in enumerate(items):
                rtype = item.get("type") if isinstance(item, dict) else None
                kind = f"output.{rtype}" if isinstance(rtype, str) else "output.unknown"
                records.append(_rec(kind, "outputs", _get_id(item), f"{rel}#records[{index}]", item))
            continue

        if rel.startswith("outputs/") and name.endswith((".record.json", ".review.json")):
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            kind = "output.legacy-record" if name.endswith(".record.json") else "output.legacy-review"
            records.append(_rec(kind, "outputs-legacy", _get_id(data), rel, data))
            continue

        if rel == "search/index.json":
            data, err, _ = _load_json(rel, path)
            if err:
                records.append(err)
                continue
            documents.append(
                {
                    "path": rel,
                    "type": "search-index",
                    "record_count": len(_list_container(data, "sources")),
                    "note": "索引摘要；source 记录以 search/<s>/meta.json 为准，避免双计",
                }
            )
            continue

    return records, documents


def _get_id(data: Any) -> Any:
    return data.get("id") if isinstance(data, dict) else None


def _schema(data: Any) -> Any:
    return data.get("schema") if isinstance(data, dict) else None


def _keys(data: Any) -> list[str]:
    return sorted(data.keys()) if isinstance(data, dict) else []
