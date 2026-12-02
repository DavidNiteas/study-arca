"""v0 文件类型判定（v0-inventory §2.2 的 50 条登记 → 常量表）。

判定只做**形状识别**：路径模式（主）+ 少量 schema 提示（仅用于区分同一路径
下的两代 ``project.json``）。不读取业务字段、不推断语义。

未识别文件一律落 ``unknown``，并保留原始路径——不猜。
"""
from __future__ import annotations

import posixpath

UNKNOWN = "unknown"

#: v0-inventory §2.2 登记的 50 条文件类型。
#: 每条 = (type, sample, rule)；sample 仅用于测试与报告展示，
#: rule 是给人读的判定说明（实际判定在 classify 中按顺序实现）。
TYPE_TABLE: tuple[tuple[str, str, str], ...] = (
    # A · 身份、工单、引用、方言
    ("project-legacy", "project.json", "根 project.json，无 schema（legacy research）"),
    ("project-workspace", "project.json", "根 project.json，schema=sa.workspace/1"),
    ("work-order", "work-orders/wo-0001.json", "work-orders/wo-*.json"),
    ("provided-inputs-manifest", "brief/provided/manifest.json", "brief/provided/manifest.json"),
    ("brief-inbox-json", "brief/inbox/x.json", "brief/inbox/*.json"),
    ("dialect", "dialect/dialect.json", "dialect/dialect.json"),    ("references-index", "references/index.json", "references/index.json"),
    ("reference-manifest", "references/ref-0001/manifest.json", "references/ref-*/manifest.json"),
    # B · 证据台账
    ("source-meta", "search/s-0001-x/meta.json", "search/<s-####-*>/meta.json"),
    ("source-extracted", "search/s-0001-x/extracted.md", "search/<s>/extracted.md"),
    ("source-raw", "search/s-0001-x/raw/x.pdf", "search/<s>/raw/**"),
    ("search-index", "search/index.json", "search/index.json"),
    ("search-queries", "search/queries.jsonl", "search/queries.jsonl"),
    ("findings-claims", "analysis/findings/claims.json", "analysis/findings/claims.json"),
    ("findings-facts", "analysis/findings/facts.json", "analysis/findings/facts.json"),
    ("findings-conflicts", "analysis/findings/conflicts.json", "analysis/findings/conflicts.json"),
    # C · 研究循环
    ("record-cycle", "research/cycle.json", "research/cycle.json"),
    ("cycle-artifact", "research/artifacts/a-x/layout.json", "research/artifacts/**（目录名=artifact id）"),
    # D · 总结型
    ("record-ledger", "synthesis/ledger.json", "synthesis/ledger.json"),
    ("snapshot", "synthesis/snapshots/x-v1/snapshot.json", "synthesis/snapshots/<id>/snapshot.json"),
    ("work-model", "work-model/model.json", "work-model/model.json"),
    ("alignment-md", "synthesis/alignments/r-0001.md", "synthesis/alignments/<round>.md"),
    # E · 报告编排、输出登记、呈现
    ("report-document", "report/document.json", "report/document.json"),
    ("report-plan", "report/rpt-0001/plan.json", "report/rpt-####/plan.json"),
    ("report-manifest", "report/rpt-0001/manifest.json", "report/rpt-####/manifest.json"),
    ("report-rpt-document", "report/rpt-0001/document.json", "report/rpt-####/document.json"),
    ("report-artifact", "report/rpt-0001/artifacts/report.docx", "report/rpt-####/artifacts/**"),
    ("report-preview", "report/rpt-0001/previews/v1.0/01.png", "report/rpt-####/previews/**（含 measurements.json）"),
    ("deck-core-plan", "report/deck-x/deck-core/plan.json", "report/**/deck-core/plan.json"),
    ("deck-core-layout", "report/deck-x/deck-core/layout.json", "report/**/deck-core/layout.json"),
    ("output-request", "report/deck-x/request.json", "report/**/request.json"),
    ("document-plan", "report/output-v63/document-plan.json", "report/**/*document-plan.json / *experience-plan.json"),
    ("outputs-registry", "outputs/registry.json", "outputs/registry.json"),
    ("output-legacy-record", "outputs/x.review.json", "outputs/<id>.record.json / .review.json（遗留散文件）"),
    # F · 交付物、发布、归档
    ("deliverable-report-manifest", "deliverables/report/v1.0/manifest.json", "deliverables/report/<v>/manifest.json"),
    ("deliverable-deck-manifest", "deliverables/deck/v1.0/manifest.json", "deliverables/deck/<v>/manifest.json"),
    ("deck-content", "deliverables/deck/v7.0/content.json", "deliverables/deck/<v>/content.json"),
    ("deck-layout", "deliverables/deck/v7.0/layout.json", "deliverables/deck/<v>/layout.json"),
    ("deck-measurements", "deliverables/deck/v7.0/measurements.json", "deliverables/deck/<v>/measurements.json"),
    ("publish-manifest", "publish/v1.0/manifest.json", "publish/<版本>/manifest.json（含 release/）"),
    ("publish-packed-zip", "publish/packed/x-v1.0.zip", "publish/packed/*.zip"),
    ("report-archive-manifest", "archive/reports/rpt-0001/pre-v1.0-development.manifest.json", "archive/reports/rpt-####/*-development.manifest.json"),
    # G · Program 与发布元数据
    ("program", "program.json", "program.json（id=work-root/prog-*）"),
    ("gitmodules", ".gitmodules", ".gitmodules"),
    ("program-index", "program-index.json", "sa program index --output 产物（纯输出 schema）"),
    ("release-manifest", "RELEASE.json", "产品仓根 RELEASE.json（sa.release/2）"),
    # H · 无 schema 的自由格式（显式归类，避免被当未知文件）
    ("tools-json", "tools/sources.json", "tools/*.json（项目本地 source --batch 输入）"),
    ("structures-index", "analysis/structures/index.json", "analysis/structures/index.json"),
    ("notes-json", "analysis/notes/x.json", "analysis/notes/**/*.json"),
    ("project-markdown", "brief/brief.md", "brief/analysis/_dev/deliverables 下的 *.md（人读文档）"),
)

#: 50 条登记之外的兜底/补充类型。只做形状归类，不新增业务语义。
EXTRA_TYPES: tuple[tuple[str, str], ...] = (
    ("provided-input-file", "brief/provided/**（manifest 之外的材料原件）"),
    ("dialect-asset", "dialect/ 下 dialect.json 之外的二进制/材料"),
    ("source-asset", "search/ 下 meta/extracted/raw/index/queries 之外的文件"),
    ("analysis-asset", "analysis/ 下的 csv/图片/代码等过程材料"),
    ("deliverable-asset", "deliverables/ 下的二进制/其他材料"),
    ("publish-asset", "publish/ 下 manifest/zip 之外的材料"),
    ("archive-asset", "archive/ 下归档材料"),
    ("report-asset", "report/ 下未登记报告结构的材料"),
    ("report-aux-plan", "report/rpt-####/plans/*.json（辅助排版计划）"),
    ("report-preview-manifest", "report/**/preview-manifest.json"),
    ("deliverable-report-document", "deliverables/report/<v>/document.json（历史 sa.document/1）"),
    ("render-layout", "report/**/layout.json（非 deck-core 的旧渲染布局）"),
    ("config-dotfile", ".gitignore / .gitattributes / .gitkeep"),
    ("source-code", "*.py / *.ps1"),
    ("web-asset", "*.html / *.css / *.js"),
    ("notebook", "*.ipynb"),
    ("data-text", "*.csv / *.tsv / *.txt / *.mgf / *.msp"),
    ("json-document", "未登记的 *.json"),
    ("jsonl-document", "未登记的 *.jsonl"),
    ("text-markdown", "未登记的 *.md"),
    ("asset-binary", "png/jpg/jpeg/gif/pdf/docx/pptx/xlsx/zip/pyc 等二进制"),
)

_BINARY_EXTS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp",
        ".pdf", ".docx", ".pptx", ".xlsx", ".zip", ".gz", ".tgz", ".7z",
        ".pyc", ".pdb", ".bin", ".woff", ".woff2", ".ttf", ".otf", ".ico",
    }
)
_DATA_TEXT_EXTS = frozenset({".csv", ".tsv", ".txt", ".mgf", ".msp", ".tree", ".newick"})
_CODE_EXTS = frozenset({".py", ".ps1", ".sh", ".bat"})
_WEB_EXTS = frozenset({".html", ".htm", ".css", ".js", ".svg"})

_DOTFILES = frozenset({".gitignore", ".gitattributes", ".gitkeep"})


def _under(rel: str, prefix: str) -> bool:
    return rel == prefix or rel.startswith(prefix + "/")


def _ext(rel: str) -> str:
    return posixpath.splitext(rel)[1].lower()


def _name(rel: str) -> str:
    return posixpath.basename(rel)


def _generic(rel: str) -> str:
    ext = _ext(rel)
    if ext == ".json":
        return "json-document"
    if ext == ".jsonl":
        return "jsonl-document"
    if ext == ".md":
        return "text-markdown"
    if ext in _BINARY_EXTS:
        return "asset-binary"
    if ext in _DATA_TEXT_EXTS:
        return "data-text"
    if ext in _CODE_EXTS:
        return "source-code"
    if ext in _WEB_EXTS:
        return "web-asset"
    if ext == ".ipynb":
        return "notebook"
    return UNKNOWN


def classify(relpath: str, *, schema: str | None = None) -> str:
    """按 v0-inventory §2.2 的形状规则给一个 worktree 相对路径标类型。

    ``schema`` 仅用于两代 ``project.json`` 的区分；其余判定全部按路径。
    """
    rel = relpath.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    name = _name(rel)
    ext = _ext(rel)

    if name in _DOTFILES:
        return "config-dotfile"
    if rel == "project.json":
        return "project-workspace" if schema == "sa.workspace/1" else "project-legacy"
    if rel == "program.json":
        return "program"
    if rel == "RELEASE.json":
        return "release-manifest"
    if rel == ".gitmodules":
        return "gitmodules"
    if rel == "program-index.json":
        return "program-index"

    if rel == "references/index.json":
        return "references-index"
    if rel.startswith("references/ref-") and name == "manifest.json":
        return "reference-manifest"
    if rel.startswith("work-orders/") and name.startswith("wo-") and ext == ".json":
        return "work-order"
    if rel == "brief/provided/manifest.json":
        return "provided-inputs-manifest"
    if _under(rel, "brief/provided"):
        return "provided-input-file"
    if rel.startswith("brief/inbox/") and ext == ".json":
        return "brief-inbox-json"
    if rel == "dialect/dialect.json":
        return "dialect"
    if _under(rel, "dialect"):
        return "dialect-asset" if ext in _BINARY_EXTS else _generic(rel)

    if rel == "search/index.json":
        return "search-index"
    if rel == "search/queries.jsonl":
        return "search-queries"
    if _under(rel, "search"):
        parts = rel.split("/")
        if len(parts) >= 3 and parts[1].startswith("s-"):
            if name == "meta.json" and len(parts) == 3:
                return "source-meta"
            if name == "extracted.md" and len(parts) == 3:
                return "source-extracted"
            if len(parts) >= 4 and parts[2] == "raw":
                return "source-raw"
        return "source-asset"

    if rel == "analysis/findings/claims.json":
        return "findings-claims"
    if rel == "analysis/findings/facts.json":
        return "findings-facts"
    if rel == "analysis/findings/conflicts.json":
        return "findings-conflicts"
    if rel == "analysis/structures/index.json":
        return "structures-index"
    if rel.startswith("analysis/notes/") and ext == ".json":
        return "notes-json"
    if _under(rel, "analysis"):
        if ext == ".md":
            return "project-markdown"
        return "analysis-asset"

    if rel == "research/cycle.json":
        return "record-cycle"
    if _under(rel, "research/artifacts"):
        return "cycle-artifact"
    if _under(rel, "research"):
        return _generic(rel)

    if rel == "synthesis/ledger.json":
        return "record-ledger"
    if rel.startswith("synthesis/snapshots/") and name == "snapshot.json":
        return "snapshot"
    if rel.startswith("synthesis/alignments/") and ext == ".md":
        return "alignment-md"
    if _under(rel, "synthesis"):
        if ext == ".md":
            return "project-markdown"
        return _generic(rel)

    if rel == "work-model/model.json":
        return "work-model"
    if _under(rel, "work-model"):
        return _generic(rel)

    if rel == "outputs/registry.json":
        return "outputs-registry"
    if _under(rel, "outputs") and name.endswith(".record.json"):
        return "output-legacy-record"
    if _under(rel, "outputs") and name.endswith(".review.json"):
        return "output-legacy-record"
    if _under(rel, "outputs"):
        return _generic(rel)

    if rel == "report/document.json":
        return "report-document"
    if rel.startswith("report/rpt-"):
        parts = rel.split("/")
        if len(parts) == 3:
            if name == "plan.json":
                return "report-plan"
            if name == "manifest.json":
                return "report-manifest"
            if name == "document.json":
                return "report-rpt-document"
        if len(parts) >= 4 and parts[2] == "artifacts":
            return "report-artifact"
        if len(parts) >= 4 and parts[2] == "previews":
            return "report-preview"
        if len(parts) >= 4 and parts[2] == "plans" and ext == ".json":
            return "report-aux-plan"
    if _under(rel, "report"):
        if name == "plan.json" and "/deck-core/" in rel:
            return "deck-core-plan"
        if name == "layout.json" and "/deck-core/" in rel:
            return "deck-core-layout"
        if name == "request.json":
            return "output-request"
        if name.endswith("document-plan.json") or name.endswith("experience-plan.json"):
            return "document-plan"
        if name == "preview-manifest.json":
            return "report-preview-manifest"
        if name == "layout.json":
            return "render-layout"
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".pdf"):
            return "report-asset"
        return _generic(rel)

    if rel.startswith("deliverables/report/") and name == "manifest.json":
        return "deliverable-report-manifest"
    if rel.startswith("deliverables/report/") and name == "document.json":
        return "deliverable-report-document"
    if rel.startswith("deliverables/deck/"):
        if name == "manifest.json":
            return "deliverable-deck-manifest"
        if name == "content.json":
            return "deck-content"
        if name == "layout.json":
            return "deck-layout"
        if name == "measurements.json":
            return "deck-measurements"
    if _under(rel, "deliverables"):
        return "deliverable-asset"

    if rel.startswith("publish/") and name == "manifest.json":
        return "publish-manifest"
    if rel.startswith("publish/packed/") and ext == ".zip":
        return "publish-packed-zip"
    if _under(rel, "publish"):
        return "publish-asset"

    if rel.startswith("archive/reports/") and name.endswith("-development.manifest.json"):
        return "report-archive-manifest"
    if _under(rel, "archive"):
        return "archive-asset"

    if rel.startswith("tools/") and ext == ".json" and "/" not in rel[6:]:
        return "tools-json"
    if _under(rel, "tools"):
        return "source-code" if ext in _CODE_EXTS else _generic(rel)

    if ext == ".md":
        return "project-markdown"

    return _generic(rel)
