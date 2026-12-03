# 18 · Report Orchestration

[中文](../18-报告编排与输出.md) | English

## Position

A report is an independent narrative product derived from frozen content. Audience, purpose, disclosure scope, and format shape selection and order, not facts.

New-system bridge: the **view lineage (view-)** carries the deliverable-to-evidence relation. A view session records view definition, IR structure, and output tags, and cites upstream sessions; see [07](07-delivery-and-ppt.md). The projection specification will be rebuilt in P6.2; the chain below is the currently runnable contract.

## Pipeline

```text
Frozen sources
→ ReportBrief
→ ContentMap
→ NarrativePlan
→ ReportDocument
→ DOCX / HTML / PPTX
→ preview and review
→ output registry
```

## Components

- **ContentMap**: what is used, omitted, compressed, deferred, or redacted and why.
- **NarrativePlan**: perspective, claims, structure, release level, detail level.
- **ReportDocument**: format-neutral structured content.
- Format plans and renderers: target-specific implementation.

## Consistency

HTML, DOCX, and PPTX may differ in structure and density, but must agree on facts, scope, uncertainty, and release constraints.

## CLI

```powershell
sa report init|validate|document|build|register|status ...
sa deck validate|build|preview ...
sa output apply|status|lint ...
```

## Release boundary

Output registration is not publication. Packaging into `publish/packed/` requires an explicit user request. `sa report archive` is retired; cleanup uses snapshots, archive slices, GC, and export.
