# 16 · Synthesis and Output

[中文](../16-复盘对齐与适配输出.md) | English

This document defines **summary work** (review / design / alignment / freeze / audience adaptation) in both forms:

- **v1 (new projects)**: task/topic sessions + reasoning network + archive slices, using the same primitives as [09](09-research-loop.md).
- **v0 (`sa.synthesis/1`)**: `synthesis/ledger.json` + `work-model/model.json` + `snapshots/`, for legacy projects and migration interpretation only (§6).

Report orchestration is in [18](18-report-orchestration.md), collaboration roles in [17](17-collaboration-roles.md).

## 1. Position

A report is not the start of the process; it is the expression of completed understanding.

```text
review: existing work, facts and materials -> structured state + knowledge baseline
design: goals, constraints, problems, options -> proposals, decisions + design baseline
both -> alignment -> freeze -> audience adaptation
```

| Workspace | Main object | Main loop | Research role |
|---|---|---|---|
| research | external questions, sources, evidence | scope, collect, analyze, discuss, present | primary |
| synthesis | the principal's ongoing work and design | review, design, align, loop, freeze, adapt | supporting sub-process |

Background research follows [09](09-research-loop.md), but its output must become traceable material of the current workspace; it does not change the workspace identity.

## 2. Invariants

1. Identity comes from metadata: in v1 it is the Project `record.json` plus session tags; in v0 `project.json.workspace_type`. Directory names do not decide identity.
2. Facts belong to the workspace; cross-workspace content is materialised as immutable copies.
3. The principal's first-person statements take priority, but do not upgrade external facts.
4. Understanding precedes expression; a formatted deliverable is not proof of understanding.
5. Outputs consume frozen versions (v1 archive slice / v0 snapshot), never the changing current state.
6. Unknowns are formal content; never fill gaps with polished language.
7. Packaging is a separate explicit action.
8. An accepted design is the currently adopted baseline, not an objective fact.
9. Role separation is recorded, not merged (see [17](17-collaboration-roles.md)).

### 2.1 Collaboration

| Role | Owns | Does not |
|---|---|---|
| principal | experience, goals, judgments, preferences, decisions, access authorisation; accepts/rejects research and design | fill fixed forms; maintain agent context |
| main agent · research assistant | capture narration, reflect understanding, map relations, find high-impact gaps, guide gently, retrieve and archive materials, maintain versions | invent experience, expand research unasked, treat silence as absence |
| main agent · assistant researcher | analyse, propose, compare options, critique contradictions, form research design | accept design for the principal; present proposals as facts |
| advisor / panel | independent research and opinions under a mandate | write workspace facts, decide, outvote evidence |
| specialist | bounded one-stop extraction, review, verification, drafting | decide goals/scope/acceptance; self-review |

Four principles: guide instead of interrogate; record instead of ghost-write; remind instead of rule; keep the choice open ("don't know", "skip", "not now" are valid answers).

### 2.2 Review and design

They are not linear stages and may alternate in one round. Mixed rounds must distinguish fact statements, agent proposals, options, accepted design and execution plans.

Loop: capture narration → reflect → structure → check relations/gaps → ask a few high-impact questions → receive files/paths → give a round receipt → confirm or correct.

Guidance priorities: ask now (changes understanding/conclusions/risk/disclosure), ask next round (structure completeness), keep unknown (detail only). Good guidance reflects first, focuses on one theme group, explains impact, accepts correction, and does not interrogate.

Material intake: v1 uses `sa session attach` (bytes into `files/`, sha256 in `manifest.json`); v0 uses `brief/inbox/` then `sa input add` into `brief/provided/u-NNNN/` with role/authority/verification/hash.

## 3. Where the process lives in v1

| Process | Carrier | Records | Freeze |
|---|---|---|---|
| review | task session; `goal` = review scope, `progress` = this round's work and model changes, `conclusions` = current work state | `structured` nodes (business `props.kind`); gaps as `gap` nodes | `sa session archive` → vN |
| design | topic session (discussion) + task session (progress) | proposals/options/trade-offs in prose; status via `structured` `props.nature` (proposal/option/decision) and `props.lifecycle` (proposed/accepted/rejected/deferred/superseded) | same round archive; superseded proposals remain in history |
| alignment | `conclusions` / `progress` | alignment items (confirmed / disputed / unknown / out of scope); disputes as `dispute`; gaps as `gap`; archive only after alignment | archive declaration means "this version is usable" |
| freeze | — | — | `files/archive/vN.json` (immutable; `snapshot_id`, `selection`, nodes/edges, subtree semantic hash) |
| adaptation | view session (`view-`) or report chain | see [18](18-report-orchestration.md) | outputs cite a concrete archive version |

- **There is no separate `alignment` record type in v1.** Alignment is the concentrated confirmation before archiving; the archive slice is the aligned frozen version.
- **Baseline kind**: v0 uses `snapshot.baseline_kind` (knowledge/design/mixed). v1 adds no field; when machine-readable distinction is needed, write `props.baseline_kind` on the archived round's nodes (business convention; `props` is free-form).
- **Loop exit**: v1 writes no `decision` record. The principal states the exit (finish / continue / drill down / park) in `conclusions`/`progress`; the agent then creates the next task or child session and `cite`s the archived version. The agent never chooses the exit.
- **Sub-topics**: only after the parent round is archived and an exit is decided; create a child task session (`--parent` + `cite` the parent version).

Minimum per round: round ID, date, goal; materials with hashes; what changed; what is aligned vs disputed; new gaps/follow-ups; closing reason and limitations; next entry or stop condition.

## 4. Stage gates (v0 lens)

- **G1 review complete**: themes/goals/status/progress/results/blockers/dependencies/next steps known within scope; every substantive item has a source layer; conflicts, gaps and sensitivity registered.
- **G2 alignment and design acceptance**: terms/scope/causal explanations aligned or explicitly disputed; high-impact gaps asked once; inferences bounded; role provenance recorded; no unaccepted design presented as accepted.
- **G3 snapshot usable**: bound to work version, material hashes and `as_of`; offline-readable; fact/inference/unknown/dispute layers complete; design constraints/options/decisions/rejection reasons/TBD complete; later work does not silently rewrite it.
- **G4 output releasable**: audience, purpose, channel, scope, sensitivity and format stated; bound to ReportPlan and frozen sources; facts consistent across formats; visual outputs actually inspected; packaging still explicit.

## 5. Mapping

| v1 location | Role | v0 counterpart |
|---|---|---|
| `record.json` | project identity/lifecycle | `project.json` (workspace_type) |
| `task-*/index.md` `{#goal}/{#progress}/{#conclusions}` | review/design/alignment prose | `work-model/model.json` + ledger records |
| `files/network.json` | judgments, conflicts, gaps, basis chains | ledger alignment/design records + snapshot content |
| `files/archive/vN.json` | frozen usable slice | `synthesis/snapshots/<id>/snapshot.json` |
| `files/manifest.json` | materials and hashes | `brief/provided/manifest.json` |
| `view-*` / `sa report` | adaptation and delivery | `report/`, `outputs/registry.json`, `deliverables/` |

## 6. v0 `sa.synthesis/1` contract (legacy)

Applies only to workspaces with `project.json`. v1 arca projects have no `project.json`, so **the `sa synthesis` command family runs only on v0 workspaces**; new projects use §3.

### 6.1 Ledger

`synthesis/ledger.json` is the append-only cognitive-event ledger and the machine truth for rounds, questions, answers, corrections, design, alignment and snapshot history. Record types: `round` (goal, optional `process`, `topic`/`topic_title`/`related_work_items`, child `parent_topic`/`parent_snapshot`), `review`, `question`, `answer`, `correction`, `design_proposal`, `design_decision`, `design_artifact`, `advisory_panel`, `specialist_task`, `alignment` (with `model_sha256`), `snapshot`, `decision` (route exit).

Rules: all questions need answers/unknown/skip/deferral before closing; at least one review or design record before alignment; `process` must match the records; `alignment.items[]` carry `statement` + `status`; order is `alignment` → `snapshot` → `decision` (once per round).

### 6.2 Alignment file

`sa synthesis alignment --round <id>` renders `synthesis/alignments/<round>.md` from the ledger. It is human-readable and citable, never a source of truth in reverse; the header says it is generated.

### 6.3 Snapshot

`sa synthesis snapshot --round <id> --id <snap> --label <label> [--baseline knowledge|design|mixed]` writes `synthesis/snapshots/<snap>/snapshot.json` (`sa.work-snapshot/1`) containing the full work model + `model_sha256`, `source_manifest_sha256`, round/topic/as_of, `baseline_kind`, and for design/mixed a derived `sa.design-baseline/1`. If the model changed after alignment, the snapshot is refused: start a new round and re-align. `sa synthesis build --snapshot` only consumes snapshots.

### 6.4 CLI

```powershell
sa synthesis init|validate|status|apply <project>
sa synthesis alignment <project> --round r-0001
sa synthesis snapshot <project> --round r-0001 --id snap-0001 --label "Round 1 alignment"
sa synthesis decision <project> --round r-0001 --id d-0001 --decision drill_down --rationale "…" --target-topic method --target-title "Method"
sa synthesis build <project> --snapshot snap-0001 [--docx]
```

`sa synthesis build` is a compatibility work summary, not a formal multi-audience report; use [18](18-report-orchestration.md) for that.

### 6.5 Snapshot vs archive vN

Both are immutable vN freezes consumed by outputs, but they freeze different objects and are not interchangeable:

| | v0 snapshot | v1 archive vN |
|---|---|---|
| Location | `synthesis/snapshots/<id>/snapshot.json` | `files/archive/vN.json` |
| Frozen object | work model + material manifest hash + design baseline | session subtree semantic hash + network nodes/edges (selection) |
| Version chain | directory + ledger; one per round | card `archive.versions` + `parts`; vN immutable |
| Consumers | `sa synthesis build`, ReportPlan sources | ReportPlan sources, `sa session cite` |

## 7. Adaptation

See [18](18-report-orchestration.md). Three boundaries: reports are independent narratives (sources are optional); outputs bind frozen sources with stable IDs and hashes; audience, disclosure, length and format follow the report's nature, while external release remains a principal decision.

## 8. Implementation status

v1 has: session tree (including `--parent` child sessions and components), part contract and tag checks, six node types and two edge types, archive vN / partial archive / version chain / versioned cite, project view and coverage, and `session/network/project check`.

v0 has: the full `sa.synthesis` chain, the four-layer work model, design state and role provenance, knowledge/design/mixed snapshots and `sa.design-baseline/1`, and the ReportPlan/ReportDocument output chain (see [18](18-report-orchestration.md)).

Not yet: finer automated gate checks; machine checks for selection/redaction/audience boundaries in output requests; one-click synthesis-to-report orchestration; independent end-to-end verification with real cross-topic materials (D7 acceptance is P6.2b). An automatic v1→ReportPlan bridge is also report-orchestration work.

## 9. Minimum acceptance

1. Scattered natural-language input still yields a sourced work state, statuses and unknowns without interrogation.
2. Every substantive item is traceable; agent summaries do not impersonate the principal.
3. High-impact gaps are asked once; unprovided information stays unknown.
4. Corrections produce new records/versions instead of overwriting history.
5. Formal outputs bind frozen versions and state `as_of`, coverage, audience and scope.
6. Changing format does not change facts, unknowns or limitations.
7. Cross-workspace references are locally readable and hash-checkable; authority stays at the origin.
8. No archive is produced without an explicit request.
9. Accepted design, proposals, advisor opinions and specialist outputs remain distinguishable.
10. Rejected/deferred designs keep reasons and replacements; later design never silently rewrites an old baseline.
