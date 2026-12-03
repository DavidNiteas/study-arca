# 16 · Synthesis and Output

[中文](../16-复盘对齐与适配输出.md) | English

## Two processes

Synthesis supports:

- **review**: turn raw material into a complete, structured current state;
- **design**: turn constraints and alternatives into an accepted design baseline.

They may run separately or in one mixed loop.

## New-system bridge (P6.1)

The `sa.synthesis/1` records remain the contract for v0 synthesis projects. New projects express the same work as **topic sessions (discussion) + task sessions (`goal/progress/conclusions`) + reasoning network + archive slices**. Stage gates become dependency declarations: a `gap` node plus `suspend/resume` replaces the hard gate state machine; the reverse DAG answers “what is still missing”. The G1–G4 list below remains a review lens for legacy projects and migration reports.

## Work loop

```text
User narration and materials
→ structured work state
→ gaps and focused questions
→ user correction
→ alignment
→ frozen snapshot / archive slice
→ audience-specific output
```

The agent should first reflect what it heard, then ask a small number of high-impact questions. “Unknown” and “skip” are valid answers.

## Stages (v0 lens)

- G1: review complete enough for user inspection.
- G2: terms, scope, causal explanation, and design choices aligned.
- G3: snapshot is immutable and independently readable.
- G4: audience, disclosure scope, format, and release constraints are explicit.

## Records

- `work-model/model.json`: editable current state;
- `synthesis/ledger.json`: append-only cognitive events and design decisions;
- `synthesis/alignments/`: human-readable alignment records;
- `synthesis/snapshots/`: frozen inputs;
- `outputs/registry.json`: output and review provenance.

New-system equivalents: session `index.md` + `files/session.json`, `files/network.json`, `files/archive/vN.json`, `files/manifest.json`.

## Output

Formal multi-audience output uses `sa report`; presentation uses DeckPlan/RenderLayout and visually inspected PPTX. Archive and history cleanup use snapshots, archive slices, GC, and export; `sa report archive` is retired. Packaging remains a separate explicit action.
