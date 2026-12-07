# 04 · Migration

A **source workspace** is a legacy workspace from before the migration. This chapter
covers detection, import, verification, folding, and entering the git version chain.

Migration is **one-way**: the source is read-only, the target Space is append-only.

## 1. What can be imported

| Form | Detection | Result |
|---|---|---|
| Legacy research workspace | `research/cycle.json`; `project.json` has no `sa.workspace/1` schema | project + topic/task sessions + claim records + material library + preserved package |
| Legacy synthesis workspace | `project.json` has `sa.workspace/1` (`workspace_type` e.g. `synthesis`) | project + retrospective rounds/questions/alignment/decisions/snapshots + work model + report chain |
| Other | has `project.json` but matches neither | generic import (few records, mostly preserved bytes) |

Three kinds of source content take three paths:

- **Records** (JSON entries) → entities, body payloads and network nodes;
- **Semantic documents** (Markdown/structures under brief/analysis/synthesis) → project
  material library;
- **Raw byte trees** (report/deliverables/publish/notes/governance/old output fragments)
  → preserved package (bytes only, no semantic interpretation).

## 2. Flow

```text
scan (enumerate + hash only)
  → plan (groups + destinations + confidence; human review)
    → apply (create entities, attach materials, register aliases, build preserved package)
      → verify (manifest / identity / business / bytes)
        → fold (optional: move preserved bytes to external fixtures, record fold state)
          → git adoption (M4: objects in place + baseline commit + integrity report)
```

The first three stages are library APIs (`study_arca.migrate`); the last two are CLI.
The split exists because the plan needs human review.

## 3. scan → plan → apply (Python API)

```python
from pathlib import Path

from study_arca.migrate import apply, plan, scan
from study_arca import refs

source = Path(r"D:\demo\source-workspace")     # parent of workspaces (one per child)
target = Path(r"D:\demo\arca\research")        # target Space (must have .wiki/space.json)

snapshot = scan(source)                        # read-only: paths + sha256 + records
print(snapshot["totals"])                      # projects / files / bytes / records

scheme = plan(snapshot)                        # grouping plan
Path("plan.json").write_text(scheme.to_json(), encoding="utf-8")

space = refs.resolve_space(str(target))
result = apply(scheme, source, space)          # write, returns a migration report
Path("report.json").write_text(result.to_json(), encoding="utf-8")
```

Notes:

- `scan(root, project_ids=None)` reads only; `project_ids` limits the scan.
- `plan(...)` produces `groups[]`, `preserved[]`, `documents[]`, `low_confidence[]`,
  `degradations[]` and `coverage` (total / covered / low-confidence must add up).
- `apply(plan, source_root, space, include_preserved=True)` writes. `include_preserved=False`
  skips large preserved packaging for a trial run; skipped records are counted separately
  in `records_excluded_preserved`.
- Idempotent: a second `apply` creates no duplicate entities (`entities_created=0`);
  aliases are append-only.
- Interrupted work can resume; existing entities are deduplicated by alias and location.
- The report totals include `totals.version_chain` (blobs / object bytes / large-text
  registrations / rejected; `rejected=0` means no gate rejection).

## 4. Verify: `sa migrate verify`

```powershell
sa migrate verify .\report.json --fixtures .\source-workspace --sample 5
```

Four layers:

| Layer | Checks |
|---|---|
| L0 manifest | declared file/record counts match the source |
| L1 identity | project/entity ids and aliases resolve (old id → new reference) |
| L2 business | parent chains, body payloads, network nodes/edges match the plan |
| L3 bytes | preserved package and material bytes match sha256 (`--sample` controls sampling) |

`--fixtures` points at the source root (anchor for L3 and fold registration). Exit code
is 0 only when all layers pass.

## 5. Fold/restore: `sa migrate fold`

Preserved bytes can be large. Folding moves them into external fixtures and records the
fold state; restoring reads them back from the source.

```powershell
sa migrate fold .\demo-arca\research --fixtures .\source-workspace --dry-run
sa migrate fold .\demo-arca\research --fixtures .\source-workspace
sa migrate fold .\demo-arca\research --fixtures .\source-workspace --restore
```

- `--dry-run` lists actions without writing.
- After folding, the project sidecar records `sa.preserved-fold/1`: which tree, which
  package, sha256.
- `--restore` refills bytes from `--fixtures` and clears the fold record.
- `--report <report.json>` marks `folded=true` by `group_id`.
- `--project <id>` limits processing.

## 6. Alias repair: `sa migrate repair-aliases`

After a second import or fold/restore, preserved aliases may point at stale file ids.
Repair aligns them with the current preserved tree by domain:

```powershell
sa migrate repair-aliases .\demo-arca\research --dry-run
sa migrate repair-aliases .\demo-arca\research --project demo-project
```

`--json` prints only the machine-readable list.

## 7. After import: git adoption and blob placement (M4)

After apply, the project is not yet a git repository and legacy blobs are still
materialized. M4 completes adoption:

1. remove empty legacy `archive{}` fields (non-empty ones are reported, not deleted) and
   update manifest sha/size;
2. stream manifest-declared blobs into the Page object area, set `storage=objects`, and
   delete materialized copies;
3. register text above the threshold in `.arca/large-text.json`;
4. `ensure_project_git`: write `.gitignore` / `.gitattributes`, install hooks, make a
   baseline commit;
5. `sa verify` gate: text/blob separation, object integrity, `integrity=complete`.

Objects are gitignored; text and manifests enter git.

## 8. Reading the migration report

The report is an **honest record** of apply (`sa.migration-report/1`), not the plan:

1. `projects[].reconciliation`: totals / covered / excluded preserved / closure, plus
   created entities, appends, materials, documents, aliases; non-empty `unmapped` means
   records did not land.
2. `projects[].low_confidence`: unresolved ownership/references; a human must decide.
3. `degradations[]`: structured information that was downgraded, with reasons.
4. `projects[].materials` / `documents` / `preserved`: byte locations and
   `path_on_disk`.

## 9. Discipline

- **Source read-only**: scan/apply never modify the source.
- **Target append-only**: do not overwrite existing projects; rely on idempotency.
- **Small first**: trial with `project_ids=[...]` or `include_preserved=False`.
- **Review the plan**: `groups[]` and `low_confidence[]` are for humans.
- Migration is not data laundering: keep old expression habits; record degradations.
- Versions come from the target project's git commits; migration creates no
  archive/release entities.

## 10. FAQ

| Symptom | Fix |
|---|---|
| `scan` says fixture root missing | Point at the parent containing workspace children |
| `coverage.complete=false` | Some records are neither grouped nor low-confidence |
| Non-empty `unmapped` | Some old ids did not land; inspect `low_confidence` |
| Preserved package too large | Use `include_preserved=False` first, fold bytes separately |
| Alias does not resolve | Run `sa migrate repair-aliases --dry-run` |

## 11. Page layout migration (layout-v2, from 1.4.0)

1.4.0 renames the page-root inherent structure to `__xxx__`: `page.json` → `__page__.json`,
`index.md` → `__index__.md`, `content.json` → `__content__.json`, project-root
`record.json` → `__record__.json`, and `files/` → `__files__/`. A legacy-layout project is
**unreadable by the tools until migrated**, so run the thin converter in place first:

```powershell
sa migrate layout-v2 <project> --dry-run   # list renames / embedded-path edits / unknown / conflicts; zero writes
sa migrate layout-v2 <project>             # per-page atomic rename → per-page check → project-root rename → embedded path replace → .gitignore → single commit
```

- **Detection**: any of `page.json` / `record.json` / `files/manifest.json` means legacy;
  an existing `__page__.json` makes it an idempotent no-op.
- **dry-run output** (`sa.layout-migration-plan/1`): `renames[]` / `edits[]` / `unknown[]` /
  `conflicts[]` plus faithful stats (pages / files / objects / bytes / renames / edits /
  unknown / conflicts). `--json` prints the machine-readable part.
- **Safety valves**: a dirty worktree → `conflict/worktree_dirty` (zero changes); unrelated
  changes are never bundled into the migration commit. `--strict` blocks when `unknown[]`
  is non-empty.
- **Embedded old paths** (report plan `source_page`, legacy alias `files/...`, etc.) are
  replaced only in known path shapes; prose is untouched; undecidable references go to
  `unknown[]` (printed, non-blocking by default).
- **Rollback on failure**: an edit-stage failure rolls back the **whole project** per page
  (reverse renames, restore original bytes of already-written files) and reports
  `rollback_problems` truthfully.

**Old commits are unreadable (intentional breaking change)**: from 1.4.0,
`commit_reader` / `cite --verify` only understand the new layout. Citations pointing at
pre-1.4.0 commits are marked `unreadable` (`reason=legacy_layout`)—never `broken`, never
repaired. Migration does **not** rewrite history; old commits remain in git but are no
longer interpreted. The user accepted this breaking change ("retire it early, lose less").
Reading the new layout uses `__page__.json` / `__files__/manifest.json` as positive markers
restricted to page-root/project-root positions (avoiding a false negative when an old tree
happens to contain a material named `__page__.json`).
