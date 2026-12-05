# 07 · Delivery and Presentations

[中文](../07-交付与PPT.md) | English

> Principle: **delivery = a citable archive declaration; presentation = a projection of the view lineage.**
>
> One source, three renders still holds, but the source moves up from a single `document.json` to **archive slices + knowledge IR**. DOCX, HTML, and PPTX are projections of the same settled content and may not silently change facts, unknowns, or boundaries.

## Delivery: archive declaration, not closure

- Delivery is publishing an immutable slice at `files/archive/vN.json`, appending to the card's `archive.versions`, and taking a subtree snapshot.
- Archive means “this content can be used”, not “the lifecycle ended”. A published session may remain active or suspended.
- Partial archive (`sa session archive --part conclusions`) publishes only the conclusion slice; goal and progress keep evolving without forcing consumers to update.
- Publishers and consumers are decoupled: consumers cite a concrete version with `sa session cite --version vN` and decide when to follow.
- A view session cites its upstream sessions, so the coverage matrix and network record which conclusions a deliverable rests on.

## View lineage (view-, presentation)

A view is an audience-facing **reorganisation** of settled knowledge: goals, audience, emphasis, selection, partial disclosure, and re-orderable structure.

| Element | Content |
|---|---|
| View definition | goal / audience / message / emphasis / selection |
| Reasoning structure | IR (the PPT content ⊕ layout split is an implementation detail) |
| Output tags | PPT / HTML / Word, a compositional feature set |
| Versions | a versioned materials library (component session) holding one version session per release |

```text
view session (full business identity)
└── versioned materials library (component)
    ├── version session v7.0  ── files/: pptx + previews/
    ├── version session v9.0
    └── version session v11.1 ── current release
archive slice ──→ links the current release
```

- Same audience iteration = one view session with multiple outputs; a changed audience or goal = a new view session.
- Version cards record `previous` for explicit lineage; layout-only changes can be checked against unchanged content.
- **Entry (1.1.0 / P8.1)**: `sa session new <project> --template vtl-view --title "…" --slug "…"`
  creates a `view-` session (at the project root, or directly under `--parent <session>`).
  `view-` is the third session lineage prefix, sharing the same metaclass as `ses-`/`task-`.
- **Basis chain**: `sa session cite <view> --from <upstream session> --version vN` (node-level
  fork); a narrative section / chapter / book may point at a view through card-level `cites[]`
  (`section→view` is within the rank table).
- **Mounting boundary**: physical carrier support for a view session is currently "project root /
  under a parent session"; physically placing the view directory under a section / chapter / book
  is not a CLI capability (not implemented in P8.1; see DEVIATIONS D-108). "A release section
  holding all views" is expressed with `section.cites[]`, not physical nesting.
- **Implementation boundary (P8.1)**: the view entry template, `view-` prefix and output-format
  tag family have landed; the "report projection spec" still belongs to a later P6.2 batch —
  **a view template is not a report template**. The runnable chain is below.

## Render chain (current implementation)

```text
Frozen sources / knowledge IR
  → ReportPlan (brief / ContentMap / NarrativePlan)
  → ReportDocument
  ├─ DocumentPlan   → DOCX
  ├─ ExperiencePlan → HTML
  └─ DeckPlan + RenderLayout → native PPTX
  → actual preview and review
  → outputs/registry.json
```

`sa` and `study-arca` are the same console entry; `python -m study_arca` is equivalent. `scripts/sa.py` is a deprecated shell.

```powershell
sa report init|validate|document|build|register|status <project> …
sa deck convert|validate|build|preview <project> …
sa document|experience convert|validate|build <project> …
sa render build|html|docx <project>        # compatibility shortcuts
```

- `sa render pptx` is retired: it fails immediately and points to `sa deck build`.
- Optional extras: `study-arca[docx]`, `[pptx]`, `[preview]`. Missing dependencies produce a one-line hint and exit code 2, never a traceback.
- `[preview]` adds pywin32 for PowerPoint-driven PNG/PDF/measurement/contact sheets; core PPTX compilation does not require COM.

## Output registry

All formal outputs register in `outputs/registry.json` (`sa.outputs/1`, append-only).

```powershell
sa output init|apply|status|lint <project>
```

An `output` binds the report ID, frozen sources, ReportDocument, format plan, final artifact, and optional preview. A `review` records `pending | passed | failed` after actual reading or image inspection and must reference the frozen preview. Reviews are appended; failed/repaired/re-verified runs never overwrite history. Machine measurement does not replace visual review.

## Deliverables, release, packaging

| Layer | Location / action | Note |
|---|---|---|
| Archive slice | `files/archive/vN.json` | immutable conclusion slice |
| Delivery snapshot | `deliverables/` (legacy projects) | frozen internal deliverables with manifest |
| External release | `publish/vX.Y/` + `publish/release/` | immutable version; exact copy for `release/` |
| Packaging | `sa pack <project> --version vX.Y` | only on explicit request |
| Product release | three wheels + skills (`build.py release`, dev repo) | separate from project release |

- `sa report archive` and `sa report archive --verify` are retired: version closure uses snapshots + archive slices, cleanup uses snapshot chains, `aw gc`, and export. Git history rewriting remains a separate explicit action.
- Generating, packaging, releasing, and history cleanup are four different authorization boundaries.

## Visual acceptance

Read the final preview page by page. Check hierarchy, reading order, edge direction, density, cropping, and contrast. Every figure and number must trace to a source or frozen snapshot. Reviewers mark `self` or `independent`. Successful export and zero overflow do not mean “looked at”.

## Delivery checklist

- [ ] Archive slice hash verifiable; cited version equals consumed version
- [ ] Conclusions, numbers, and definitions agree across formats
- [ ] Every key figure traces to a source / fact / conclusion node
- [ ] No directional “should / recommend / must / go-no-go” language
- [ ] Options are symmetric with conditions, cost, time, risk, counter-evidence
- [ ] HTML is self-contained; Word TOC/notes correct; PPT visually inspected
- [ ] Output and review registered with the final preview
- [ ] Classification and citation permissions confirmed before external delivery
