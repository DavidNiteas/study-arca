# 04 · Importing an old-format workspace

This page is about bringing an existing **old-format workspace** (also called a
**source workspace**) into an arca Space. It covers what the import preserves, how
to read the import result, and the three `sa migrate` post-import commands.

## 1. What counts as a source workspace

A source workspace is a directory with these markers:

- `project.json` at the root (the older project descriptor, not a `record.json` card);
- `research/cycle.json` for a research workspace, or `work-model/model.json` plus
  `synthesis/` for a synthesis workspace;
- working directories such as `brief/`, `analysis/`, `search/`, `report/`,
  `outputs/`, `references/`, `publish/`, and `dialect/`;
- material files with hashes recorded in sidecar JSON.

If the directory already has an `arca.json` and Space pages, it is not a source
workspace; use the normal `sa project new` path instead.

## 2. What the import preserves

The import maps a source workspace onto the current model. It preserves:

| Source content | Destination |
|---|---|
| project identity and status | `record.json` (`sa.project/1`) with `legacy: true` and `legacy_status` |
| questions, rounds, actions, discussions | topic and task sessions, with parent/child containment |
| material bytes | `files/` plus `manifest.json` plus `material` / `source` network nodes |
| narrative documents | material library component under the project |
| references between projects | materialized copies under `references/` |
| source trees that cannot be mapped | preserved zip plus manifest (`sa.preserved-tree/1`) |
| old IDs | alias entries (`sa.legacy-alias/1`) in `files/legacy-aliases.json` |

The import never rewrites source bytes; every mapped byte keeps its sha256. When
semantics have no machine representation, the report records the degradation and the
bytes stay in a preserved tree; some relations stay readable but not queryable.

## 3. Identity and aliases

Old IDs are not copied into entity cards; cards reject unknown fields. Instead, the
project keeps a lookup table:

```json
{
  "schema": "sa.legacy-alias/1",
  "project_id": "p-<YYYYMMDD>-demo-project",
  "aliases": [
    {
      "domain": "sources",
      "legacy_id": "demo-0001",
      "new_ref": "file_01M8X48TFEAJQR1796BS24Q7TF"
    }
  ]
}
```

- The key is `domain` plus `legacy_id`; one prefix can appear in two domains.
- The table is append-only. Registering the same pair with the same `new_ref` is an
  idempotent no-op; registering a different `new_ref` is a conflict.
- Resolution goes through this table. Never guess a mapping from a directory name.

## 4. Import pipeline stages

The import has four stages:

1. **scan** — read-only enumeration of project identity, files, hashes, and
   record-level content; produces a snapshot JSON.
2. **plan** — turns the snapshot into a reviewable plan (`sa.migration-plan/1`)
   with groups, templates, confidence, rationale, and known degradations.
3. **apply** — executes the plan into the target Space and produces a migration
   report (`sa.migration-report/1`) of what was created, attached, aliased,
   degraded, or left at low confidence.
4. **verify** — re-checks the report and target Space across four layers.

The scan, plan, and apply stages are provided by the `study_arca.migrate` package.
`sa migrate` exposes only the **post-import** actions (verify, fold,
repair-aliases); it does not scan or import by itself.

```python
from study_arca import refs
from study_arca.migrate import apply, plan, scan

snapshot = scan(source)  # read-only; source is the parent of the workspace dirs
scheme = plan(snapshot)                 # groups, confidence, rationale
result = apply(scheme, source, refs.resolve_space(r".\demo-arca\research"))
```

`scan` and `plan` accept `project_ids=...`; `apply` accepts `include_preserved=False`
for a semantic-only trial. A second `apply` is idempotent: it reuses existing
entities and only appends aliases.

## 5. `sa migrate verify`

Verify a migration report without writing anything:

```powershell
sa migrate verify .\demo-migration-report.json
sa migrate verify .\demo-migration-report.json --sample 10 --fixtures .\demo-fixtures --json
```

Four layers:

| Layer | What it checks |
|---|---|
| L0 | inventory: every entity listed in the report exists in the physical tree |
| L1 | identity: project identity, entity IDs, alias mappings |
| L2 | business: parts, attachments, preserved trees, and reconciliation totals |
| L3 | bytes: preserved zip sha256 plus manifest samples; material bytes compared with `path_on_disk` |

- `--sample N` sets entries sampled per preserved tree (default 5); `--fixtures`
  points at the external fixture root.
- If the source tree is gone, that sample is `skipped`, not failed; `--json` prints
  only the machine receipt.

## 6. `sa migrate fold`

A preserved tree is original-byte insurance during and after import. Keeping every
zip inside the Space is expensive, so it can be folded out to an external fixture
store:

```powershell
sa migrate fold <space> --report .\demo-migration-report.json --fixtures .\demo-fixtures --dry-run
sa migrate fold <space> --report .\demo-migration-report.json --fixtures .\demo-fixtures
```

- It removes the managed `preserved-*.zip` and `preserved-*.manifest.json` bytes and
  File records, but keeps the preserved entity, alias mapping, and report entry.
  The ledger `files/preserved-folded.json` (`sa.preserved-fold/1`) becomes the sole
  authority for the folded state.
- `--project <id>` limits the action (repeatable); `--dry-run` lists without writing.
  An already folded, consistent tree means zero actions.

Restore the bytes deterministically:

```powershell
sa migrate fold <space> --fixtures .\demo-fixtures --restore
```

`--restore` rebuilds the zips from fixtures, verifies the sha256, and only then
removes the fold ledger. A mismatch keeps the ledger and is reported; bad bytes are
never silently accepted. Successful restore updates alias `new_ref` when the hash
matches.

## 7. `sa migrate repair-aliases`

After a second apply, a preserved alias can point at a file ID that no longer
exists. Repair maps the dangling alias onto the domain-named preserved tree:

```powershell
sa migrate repair-aliases <space> --fixtures .\demo-fixtures --dry-run
sa migrate repair-aliases <space> --fixtures .\demo-fixtures
sa migrate repair-aliases <project> --fixtures .\demo-fixtures --project <project-id>
```

- The target may be a Space or a single project; `--project` filters (repeatable).
- `--dry-run` lists actions without writing. Only the mapping fields `domain`,
  `legacy_id`, `new_ref`, and `kind` change; history is not rewritten.

## 8. Reading an imported project

An imported project often has a network with zero edges. Do not walk `basis`; use
alias → manifest → bytes. The path is read-only:

1. Look up the old ID in `<project>/files/legacy-aliases.json` by `domain` plus
   `legacy_id`; take `new_ref` (a file ID).
2. Look up that file ID in the page's `files/manifest.json`; take `path` and `sha256`.
3. Read the physical file and compare its sha256 with the manifest.

Example shape:

```text
demo-0001
  -> legacy-aliases.json (domain=sources): new_ref = file_01M8...
  -> manifest.json: path = demo-0001-extracted.md, sha256 = a4c3...
  -> files/demo-0001-extracted.md: bytes match
```

If traceability is required, add new `basis` or `contradiction` edges to the
network. Do not rewrite migrated bytes; append new nodes and edges instead.

## 9. Verifying an import

```powershell
sa migrate verify .\demo-migration-report.json --json
sa project check <project>; sa session check <session>; sa network lint <session>
sa project view <project>; sa project coverage <project>
```

A migrated project with `archive.versions = []` has no release slice yet. Record the
historical deliverable by its manifest `file_id` and `sha256`, not by an invented
version number; a later release slice starts at `v1`.

## 10. What to do after import

1. Run `migrate verify`; fix real failures only. A skipped L3 sample is not a failure.
2. Run `project check` and `session check`; fix errors through the CLI, not by editing JSON.
3. Read the latest round's `{#progress}` and unfinished items before new sessions.
4. Fold preserved trees only after verification; keep the fixture store backed up.
5. Continue in new sessions; archive or fork instead of changing historical bytes.
