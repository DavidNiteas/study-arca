# 18 · Report Orchestration

[中文](../18-报告编排与输出.md) | English

> How an independent report selects material from **settled archive/session content**, forms a
> narrative, and outputs DOCX, HTML and PPT.
>
> Status (P6.2b): the **native v1** chain is implemented. Reports run in a v1 Project
> (`record.json`, session-network) with **archive slices / session cards / session materials** as
> pinned sources, land in `files/report/rpt-NNNN/`, and register in
> `files/outputs/registry.json`. The v0 synthesis frozen-source chain (snapshots, etc.) is kept as
> a legacy path (§12). `sa report archive` is retired (snapshots + GC + export replace it).

## 1. Position

A report is neither a rendering of a snapshot nor a copy of session body text. It is an
independent orchestration: settled content is selected, compressed, reordered and redacted for one
audience.

```text
session / archive slice / material (settled content)
  ≠ report

session / archive slice / material
  → selectable, compressible, re-orderable report material
  → report
```

Delivery means **declaring an archive**: `files/archive/vN.json` is an immutable slice saying
"these conclusions may be used". A report re-composes those slices for an audience. It never
rewrites the archive, and never mixes live, unarchived state into the body: every source is a
frozen slice, a card on disk, or a material whose hash is registered.

## 2. Hosts and the report workspace

Two hosts are recognised automatically; the runner never guesses.

| Host | Detection | Report workspace | Output registry |
|---|---|---|---|
| **v1 Project** (native) | `record.json` (`sa.project/1`) | `files/report/rpt-NNNN/` | `files/outputs/registry.json` |
| v0 synthesis workspace (legacy) | `project.json` with `workspace_type=synthesis` | `report/rpt-NNNN/` | `outputs/registry.json` |

Why v1 lives under `files/`: the carrier scans every **visible** project subdirectory as a Page
(missing `page.json` → `missing_page_meta`), so a top-level `report/` makes the whole Space model
FAIL. Subdirectories of `files/` are explicitly skipped (same rule as archive slices). They are
not managed Files, never enter `files/manifest.json`, and are never pruned.

```text
<project>/files/report/<report-id>/
├── plan.json          # sa.report-plan/1 (single source of orchestration truth)
├── document.json      # sa.document/1 (format-neutral; records plan sha256)
├── plans/             # docx.json / html.json / pptx.json / pptx-layout.json
├── artifacts/         # report.docx / report.html / report.pptx
├── previews/          # optional, registered previews
└── manifest.json      # sa.report-artifacts/1 (ID / path / SHA-256 index)
```

## 3. Sources and the basis chain (v1)

Every adopted source needs a stable ID, a kind and verification data.

| `kind` | `ref` | Resolution and check |
|---|---|---|
| `archive` | `<session_id>@<vN>` | read `files/archive/vN.json`, validate the slice structure; source hash = slice file sha256 |
| `session` | `<session_id>` | read `files/session.json`; source hash = card file sha256 |
| `material` | `<session_id>#<filename>` | read the session's `files/manifest.json`; hash must match the registered entry |

- A session can be a top-level entity or a directly held business child session (looked up by id).
- An archive source pins **the version the report used**, not the source's live state. Later
  `vN+1` publications do not change the report's bound hash; to upgrade, change `ref` and re-run
  validate/build.
- Live working state (mutable network, edited body) must not be read while rendering; v1 pins the
  slice hash.
- v0 synthesis sources (`snapshot` / `material` / `reference` / `design_artifact` / `alignment`)
  remain available **only in v0 workspaces**. Mixing kinds across hosts fails validation instead
  of silently degrading.

Citations inside the report use `s-NNNN`, described in `footnotes`; body citations use
`[^s-0001]`; `content_map[].source_ref` points at `s-NNNN`, never a raw file path.

## 4. Pipeline

```text
v1: archive slice / session card / material File
v0: frozen snapshot / provided material / reference / design_artifact / alignment
  → ReportPlan (brief / sources / ContentMap / NarrativePlan)
  → ReportDocument (sa.document/1, format-neutral)
  ├─ DocumentPlan   → DOCX (python-docx, [docx])
  ├─ ExperiencePlan → HTML (stdlib, self-contained)
  └─ DeckPlan + RenderLayout → PPTX (python-pptx, [pptx])
  → actual preview and visual review (PPT preview needs [preview] / local PowerPoint)
  → outputs registry (append-only output + review records)
```

- ReportPlan is the only orchestration truth. ReportDocument is derived and records
  `report_plan_sha256`; after the plan changes, `sa report validate` reports the document stale.
- Format plans derive from the document; artifacts derive from format plans. `report build`
  rebuilds document + requested formats; artifact IDs are stable (`rpt-NNNN-<format>`) and the
  manifest updates their hashes in place.

## 5. Minimal ReportPlan

```json
{
  "schema": "sa.report-plan/1",
  "id": "rpt-0001",
  "project": "p-20261204-mini",
  "title": "Report title",
  "as_of": "2026-12-04",
  "version": "v0.1",
  "formats": ["docx", "html", "pptx"],
  "brief": {},
  "sources": [],
  "content_map": [],
  "narrative": {"core_question": "", "central_message": "", "angles": [], "sections": []},
  "footnotes": {},
  "assumptions": [],
  "open_issues": []
}
```

- `project` must equal the host identity (v1 `record.json.project_id`; v0 `project.json.id`).
- `formats` is the actual target set; `report build --format` may only use declared formats.
- `brief` fields are chosen per report; nothing is fabricated. `narrative.sections[].id` is the
  stable ContentMap target.
- Validation covers ID/date shapes, unique sources, existing target sections, mandatory
  `rationale` for `omit/redact/defer`, citations resolving to declared sources or footnotes, and
  figure `src` files existing inside the workspace.

## 6. ContentMap

ContentMap records how material was selected, transformed and released:

```text
source_ref        s-NNNN in sources[]
source_item       locator inside the source (v1: node id / filename; v0: record id)
disposition       include | compress | omit | redact | defer
target_sections   non-empty when adopted; must be existing section ids
release_level     project/format defined; no universal scale
detail_level      idem
rationale         required for omit/redact/defer
```

Significant omissions, important counter-evidence, unknowns and key limits need reasons.

## 7. NarrativePlan

Before writing or layout: core question, narrative angles, central message, section-level
structure, each section's explanatory job (`purpose`), what may and may not be released
(`release_level` / `detail_level`), which evidence must accompany a claim, and which unknowns,
counter-evidence and limits must never be optimised away by layout.

One ReportDocument may derive HTML, DOCX and PPT. Media may adjust length, order, visual rhythm
and interaction; facts, unknowns, boundaries and disclosure constraints may not change.

## 8. ReportDocument

Reuses `sa.document/1`: sections and blocks, content layer
(`fact / inference / option / unknown / material / user_statement`), sources and footnotes,
unknowns and limits (callout/unknown), `report_plan`, `report_plan_sha256`,
`source_digests` (kind/ref/sha256/title/locator for each resolved source) and `content_map`.

Block types: `heading / paragraph / callout / list / table / figure / code`. All three renderers
follow the same block model; no renderer may silently drop blocks.

## 9. Format adapters

### 9.1 DOCX

`ReportDocument → sa.document-plan/1 → DOCX`. Title page, version/as-of, three-layer notice, TOC
field, section headings, superscript citation numbers, "sources and citations" appendix, figure
numbering and keep-with-next. `python-docx` has no native footnotes, so superscript numbers plus
an end appendix are used.

### 9.2 HTML

`ReportDocument → sa.experience-plan/1 → HTML`. Self-contained single file: images become data
URIs, no CDN, no external scripts/links; TOC, layer filters, citation links and a source list.
`report build --format html` prints a structure receipt and checks `self_contained`.

### 9.3 PPTX

`ReportDocument → sa.deck-plan/1 + sa.render-layout/1 → native PPTX`.

- `sa report build --format pptx` deterministically derives DeckPlan/RenderLayout from the
  document: cover + one slide per ~1400 characters of a section (continued slides labelled),
  1600×900 canvas, stable element IDs. Mechanical derivation keeps **text only**: tables become
  row text and figures become a "图：caption" placeholder; use the explicit chain below for
  diagrams and original composition.
- For original layouts use the explicit chain: plan + layout → `sa deck validate` →
  `sa deck build` → `sa deck preview` (local PowerPoint exports per-slide PNG / PDF /
  measurements) → read the images → revise. `sa deck build` consumes frozen plan/layout text only;
  it never reads a network or a session directly.
- `sa render pptx` is retired: it errors and points at `sa deck build`; no silent forwarding.
- When space is short, cut text or split pages; never remove required comparison, evidence
  boundaries or limits.

## 10. Output registration

All formal outputs register in an append-only `sa.outputs/1` registry: v1 at
`files/outputs/registry.json`, v0 at `outputs/registry.json`.
`sa report register --format … [--preview <path>]` requires a built report and a manifest holding
plan / document / format plan / artifact, then:

- artifact resolution follows the host: report hosts (v1 / synthesis) use the report manifest; v0
  research workspaces still use cycle artifacts;
- the output record binds report, format plan, artifact, optional preview and renderer, and writes
  `source_snapshots` (v0) plus **`source_basis`** (`kind:ref` list — the v1 basis chain);
- review records `pending | passed | failed` after actual reading/viewing; passed or failed must
  reference a frozen preview;
- history is append-only: failures, reworks and re-checks add reviews; new versions add new output
  IDs.

Machine measurements only prove completeness, text overflow and similar facts. **Actually viewing
the artifact is a precondition for visual approval.**

## 11. The view session's role (cites basis chain)

A view (`view-`) is an audience-facing recomposition: view definition (goal / audience / message /
focus / excerpt scope), IR structure, output tags (PPT / HTML / Word), and a versioned material
library holding each version's artifacts. A report is one projection of a view; the view is the
business identity that answers "which conclusions is this delivery built on".

Basis-chain landing points in v1 orchestration:

- knowledge conclusions are first frozen as archive slices (`files/archive/vN.json`);
- a view session records its basis via cited slices
  (`sa session cite <view> --from <knowledge session> --version vN`, node-level `forked_from`) or,
  for narrative entities, card-level `cites[]`;
- the report writes those slices as `sources[]` (`kind=archive`), ContentMap records the adopted
  scope, and `manifest.sources` plus the output's `source_basis` pin
  artifact → delivery → basis as one chain;
- the coverage matrix (`sa project coverage`) reports three parallel signals — `cites`, network
  `refs`, `forks`; "structurally cited" and "actually used in content" stay separate and are never
  merged into a score.

**Implementation boundary (P8.1 / 1.1.0)**: the `view-` prefix and the `vtl-view` entry
template are now in the builtin set (view definition + IR body + output tag family + versioned
materials-library guidance); card-level `cites[]` from sectional entities to a view is legal.
Physically mounting a view directory under a section/chapter/book is still not provided (carrier
boundary in [07](07-delivery-and-ppt.md) §2, D-108). The report projection spec still belongs to
a later P6.2 batch — **a view template is not a report template**. Reports currently take
archive / session / material sources directly; a view's `cites`/`forks` feed the same source
mechanism, so no second source model is needed.

## 12. Legacy v0 chain

- `sa synthesis build --snapshot` remains compatible (fixed work summary); formal reports must not
  depend on it as their only content.
- v0 synthesis source resolution still reads `synthesis/ledger.json`,
  `brief/provided/manifest.json` and `references/index.json`; the `report/` location and
  `outputs/` registry are unchanged.
- A report may use several frozen sources; a single snapshot is not required.
- `sa report archive` / `--verify` are retired (hard error): history cleanup uses snapshots,
  archive slices, GC and export; Git history rewriting stays an explicit maintenance action.

## 13. CLI

```powershell
sa report init <project> --id rpt-0001 --title "Report title" [--format docx --format html --format pptx]
sa report validate <project> --id rpt-0001
sa report document <project> --id rpt-0001
sa report build <project> --id rpt-0001 --format docx|html|pptx
sa report register <project> --id rpt-0001 --format docx|html|pptx [--preview <path>]
sa report status <project> [--json]

sa output init|apply|status|lint <project>
sa deck convert|validate|build|preview <project> …
sa document convert|validate|build <project> …
sa experience convert|validate|build <project> …
```

`--format` is repeatable. Dependencies are optional extras:
`pip install "study-arca[docx]"` / `[pptx]` / `[preview]`; a missing extra prints one install hint
and exits 2 (no traceback). Core HTML rendering has no third-party dependency.

v0 **research** workspaces (neither `record.json` nor synthesis) do not provide `sa report`; the old
`sa render build|html|docx <project>` shortcut remains for them, reading
`deliverables/report/v*/report.md` and writing `report/document.json`. The two chains never
impersonate each other.

## 14. Boundaries

- Packaging stays a separate user action; finishing a report never packages it. Archives go to
  `publish/packed/` only.
- A successful render is not a visual review; machine checks are not visual acceptance.
- An unspecified audience or disclosure field does not license arbitrary disclosure; report
  nature, organisational authorisation and the principal researcher still govern.
- Documentation never runs ahead of implementation (D-54): every command and field here has code
  and behaviour tests; landed `view-` capabilities are documented as existing commands, while
  unimplemented parts (such as physical mounting) are stated as boundaries in §11.
- External material follows the neutrality rules of [01](01-research-principles.md): no decisions
  for the client, symmetric options with conditions.

## 15. Acceptance

- Behaviour tests: `tests/test_reporting.py` (v0 chain), `tests/test_report_outputs.py` (format
  plans and DOCX/HTML content), `tests/test_report_v1.py` (native sources / location / registry),
  `tests/test_render_behavior.py` (content-level DOCX/HTML/PPTX assertions).
- End to end: `_dev/ark-refoundation/tools/p62b_accept.py` runs a mini v1 project
  (session tree + material + network with edges → archive slice → report orchestration →
  DOCX/HTML/PPTX → registry → actual viewing), log `acceptance/p62b-e2e.log`.
