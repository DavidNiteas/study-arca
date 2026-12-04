# 02 · Project Layout

[中文](../02-项目布局.md) | English

> This file is the authoritative contract for the **arca / Space / Project / session** layout. Change this file before changing code, templates, or scaffolding.
>
> v1 uses business vocabulary: **arca (root container) → Space (bookshelf) → Project (Page subtree) → session (Page subtree) → Page / File**. The v0 `Program / Workspace / brief / search / analysis / report` tree is no longer generated; paths in [09](09-research-loop.md) and [16](16-synthesis-and-output.md) only explain legacy projects.

## Product tree vs. data tree

```text
study-arca/
├── src/study_arca/
│   ├── resources/            # docs / templates / skills shipped in the wheel
│   ├── arca.py · project.py  # root container and Project records
│   ├── session/ entity/      # session meta-class and template instantiation
│   ├── narrative/ network/   # section/chapter/book and reasoning networks
│   ├── templates/            # template registry, versions, composition
│   ├── migrate/              # v0 read, plan, apply, verify
│   └── cli.py                # `sa` / `study-arca` entry points
├── tests/
└── pyproject.toml            # extras [docx] / [pptx] / [preview]
```

The product has no default data root and no repo-root `docs/`, `templates/`, or `.agents/` copies; `src/study_arca/resources/` is the single source (P5.3). `scripts/` keeps only a deprecation shell and demo scripts.

## arca root

```text
my-arca/
├── arca.json                 # sa.arca/1: arca_id + explicit members
├── home/                     # default Space
└── research/                 # a business Space
```

```json
{
  "schema": "sa.arca/1",
  "arca_id": "arca_example",
  "name": "example",
  "members": [
    { "name": "home", "path": "home" },
    { "name": "research", "path": "research" }
  ]
}
```

```powershell
sa arca init my-arca --name example
sa space create my-arca --name research
```

Members list Spaces only. Discovery is explicit argument or nearest ancestor `arca.json`; paths are never guessed.

## Space: the bookshelf

```text
research/
├── .wiki/space.json          # carrier-layer Space identity
├── .wiki/catalog.json        # derived verification cache (safe to delete; --deep rehashes all)
├── .wiki/page-baseline.json  # page-body baseline endorsed by managed writes (1.0.1)
├── page.json                 # Space root page
├── index.md                  # human-readable index
└── p-YYYYMMDD-slug/          # a Project Page subtree
```

`sa space create` creates the directory, writes carrier metadata, and registers the member. `sa project index` refreshes the Space index. Spaces do not nest.

`.wiki/catalog.json` is a **derived cache**: it records each file's last computed sha256 and `(size, mtime)`. Verification compares `(size, mtime)` first and skips re-reading unchanged bytes, so `sa project check` is stat-level by default (`file_verify: catalog` plus a `hash_at` window). That is not a lossless proof (mtimes can be forged); use `sa project check --deep` or `SA_DEEP_VERIFY=1` when you need hashes computed right now. Deleting the file is safe — the next full verification rebuilds it.

`.wiki/page-baseline.json` is the **page-body baseline** (1.0.1): one digest per Page, updated only after a managed write (such as `sa project view`) succeeds. It answers "what bodies did the last managed write endorse". After a hand edit of `index.md` (an allowed editing style) `sa project check` reports a WARN "differs from the last managed-write endorsement"; the next managed write re-endorses the current state. `--deep` does not change this item (bodies are always read in full when loading). It is not a cache: deleting it only suspends drift detection until the next managed write.

## Project: Page subtree + record.json

```text
p-YYYYMMDD-slug/
├── record.json               # sa.project/1
├── page.json · index.md
├── files/manifest.json       # project-level File hashes
├── .templates/               # optional project-level template registry
├── ses-YYYYMMDD-slug/        # topic session
├── task-YYYYMMDD-slug/       # task session
└── view-YYYYMMDD-slug/       # view session (delivery)
```

```json
{
  "schema": "sa.project/1",
  "project_id": "p-20261020-ag-fungicide",
  "name": "…",
  "space_id": "space_research",
  "root_page_id": "page_01M8XTV…",
  "created_at": "2026-12-03T11:32:43+00:00",
  "legacy": false,
  "legacy_status": "delivered",
  "lifecycle": "archived"
}
```

Machine truth is `record.json`; `index.md` is the human entry. `legacy_status` carries the v0 status separately from `lifecycle` (`active / suspended / archived`).

## session: the smallest business unit

```text
task-YYYYMMDD-slug/
├── page.json                 # root page (abstract)
├── index.md                  # abstract / body / archive + block anchors
├── files/
│   ├── session.json          # arca.session/1 card
│   ├── network.json          # arca.network/1 (explicit creation)
│   ├── manifest.json         # wiki-files/v1
│   ├── archive/v1.json       # immutable archive slice
│   └── <materials>           # File bytes registered with sha256
└── <child sessions>/         # business child or component session
```

- `parts` records the Page and section for each structural part. Anchors are `{#goal}`, `{#progress}`, `{#conclusions}`, `{#survey}`, `{#materials}`, `{#participants}`.
- Single-page entities point every part at one Page; multi-page entities (for example a section body) create a `body/` sub-page.
- Component sessions (`cmp-*`, template `component: true`) sit beside business sessions and have no own lifecycle field; status derives from the parent chain.
- Business child sessions use `sa session new <project> --parent <session>` (card `parent.mode=direct`, directory inside the parent); components use `sa session add-component <host>`. Do not mix the two.
- Body text only goes to `index.md`; structured state only goes to `files/*.json`; status changes go through the CLI.

## Real shape after P4.3 migration

```text
p-20261020-ag-fungicide/
├── record.json · page.json · index.md
├── task-20261026-cycle-round-r-mvp-001/
│   ├── files/{session.json,network.json,manifest.json}
│   ├── ses-20261026-cycle-discussion-d-mvp-001/
│   ├── ses-20261026-cycle-question-q-mvp-coverage/
│   └── task-20261026-cycle-action-t-mvp-coverage/
├── task-20261026-v0-materials-host/
│   └── ses-20261026-v0-materials/    # materials-library component
└── task-20261102-v0-outputs/
```

v0 rounds become `task-` sessions; questions/discussions/actions become child sessions; sources become `source` nodes plus Files; findings become `structured` nodes; conflicts become `dispute` nodes with `contradiction` edges; `_dev` and old report bytes are preserved as read-only archives; old IDs and paths are registered as aliases. Archive slices live at `files/archive/vN.json`, not in a visible `archive/` directory.

## Naming

| Object | Rule |
|---|---|
| Project | `p-<YYYYMMDD>-<slug>` |
| Topic / task / view session | `ses-` / `task-` / `view-` + date + slug |
| section / chapter / book | `sec-` / `ch-` / `bk-` + date + slug |
| Page / File / network | `page_` / `file_` / `net-` prefixes |

Slugs are lowercase ASCII with hyphens; titles stay in their original language. IDs are never reused. Query by ID or path; do not infer identity from a directory name.

## Lifecycle and archive

```text
active ──suspend──► suspended ──resume──► active
   │                                         │
   └────────────── archive ──────────────────┘
```

There is no closure criterion. Archive publishes an immutable conclusion slice (`files/archive/vN.json`), updates the card index, and triggers a subtree snapshot. Partial archive (`--part`) does not change lifecycle. Publishers publish versions; consumers cite a version and decide when to follow. Project lifecycle follows the same three states.

## Placement rules

| Content | Location | Forbidden |
|---|---|---|
| Body text | `index.md` with block anchors | structured fields pretending to be cards |
| Structure / state | `files/session.json` and other cards | hand-editing lifecycle or archive |
| Reasoning network | one `files/network.json` | one file per node, duplicate source ledgers |
| Material bytes | `files/<name>` + `manifest.json` | path-only references without hash |
| Archive slice | `files/archive/vN.json` | overwriting a version |
| Templates | `<arca>/templates/` or project `.templates/` | instantiating an unregistered template |

Large materials use a component session (materials library) instead of prefix naming or a second directory convention. Regenerable render artifacts do not enter session body text.

## Compatibility

v0 directory trees are not generated by new projects. After `sa migrate`, semantic content lives in sessions, networks, and Files; old bytes are preserved; old IDs are aliases. The v0 `work-orders/` and `references/` commands remain for legacy projects, but new work uses task sessions and `cite` / `fork`.
