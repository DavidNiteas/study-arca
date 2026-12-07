# 02 · Project layout

This chapter describes the real on-disk layout: which directory contains which, where
text and blobs live, and how template skeletons map to runtime directories.

## 1. arca tree

```text
demo-arca/
├── arca.json                 # sa.arca/1: arca_id, name, members (Space list)
├── research/                 # Space (created by sa space create; init creates none)
│   ├── .wiki/space.json
│   ├── __index__.md
│   └── __page__.json
└── templates/                # arca-level template registry
```

`arca.json`'s `members` is the only registry of Space ownership. `sa arca init` only
writes `arca.json` (`members: []`); `sa space create` appends a member. Legacy arcas
may keep a historical `home` Space; it has no special meaning.

## 2. Space tree

```text
research/
├── .wiki/
│   ├── space.json            # space_id, root_page_id, default content profile
│   ├── page-baseline.json    # page body baseline from the last managed write
│   └── catalog.json          # read cache (derived, rebuildable)
├── __index__.md                  # Space root page: registers which projects exist
└── __page__.json                 # root page metadata
```

- `.wiki/` is internal carrying-layer state: **read-only**. `catalog.json` is a cache;
  `sa project check --deep` bypasses it.
- The Space root page only records carrying facts; business summaries use
  `sa project view --space` (read-only).
- **Space-level objects/ledger/pins/trash no longer exist**: blobs are Page-owned.

## 3. Project tree (independent git repository)

```text
p-20261130-demo-project/
├── .git/                     # project git repository: every commit = a version
├── .gitignore                # ignores **/__files__/objects/, **/__cache__/, **/__temp__/, .arca/logs/, report derived dirs
├── .gitattributes            # * -text (no EOL/encoding conversion)
├── .arca/
│   ├── large-text.json       # sa.large-text/1 registry (in git)
│   ├── hooks/pre-commit      # managed pre-commit hook (in git)
│   ├── hooks/_runner.json    # local interpreter record (gitignored)
│   └── logs/                 # hook skip log (gitignored)
├── __cache__/                # business cache (gitignored; no manifest/integrity)
├── __temp__/                 # temporary intermediates (gitignored; 24h auto-expiry)
├── __record__.json               # sa.project/1: machine identity
├── __index__.md                  # project root page
├── __page__.json
├── .templates/               # project-level template registry
├── __files__/
│   ├── manifest.json         # root page managed-file manifest
│   ├── objects/ab/cd/<sha>   # root page blob area (not in git)
│   ├── report/               # report workspace (see §6)
│   └── outputs/              # output registry
├── ses-20261130-demo-topic/  # entity directories, may nest
└── task-20261130-demo-task/
```

- `__record__.json` is the machine identity; `__index__.md` is the human entry. On conflict,
  `__record__.json` wins and `sa project check` reports it.
- `.templates/` is a managed sidecar; `sa project list` lists it in `sidecar_whitelist`.

## 4. Entity directory

```text
ses-20261130-demo-topic/
├── __index__.md                  # body (parts may share a page section)
├── __page__.json
├── __files__/
│   ├── session.json          # card (schema in §8)
│   ├── manifest.json         # path + file_id + sha256 + size + storage
│   ├── network.json          # network (nodes/edges); absent until init
│   ├── folds.json            # fold anchors (keep/drop + objects_digest); optional
│   ├── objects/ab/cd/<sha>   # this page's blob area (not in git)
│   ├── demo-material.txt     # small text material (in git)
│   └── …
└── ses-20261206-demo-materials/   # child session (owned by parent directory)
```

- A parent session owns child sessions by directory nesting; the card's `parent` records
  `{session_id, mode}`.
- Components (material libraries) are session directories with `card.component = true`.
- Identify entity directories by the level's card filename, not by the directory name.

## 5. Two domains under __files__/

| Domain | Location | In git | Notes |
|---|---|---|---|
| Text | `<page>/__files__/<path>` | yes | cards/network/small text; large text must be registered |
| Blob | `<page>/__files__/objects/ab/cd/<sha>` | **no** | attachment bytes; manifest `storage=objects` |

- Blobs have no materialized copy.
- **Zero deduplication**: the same bytes in Page A and Page B are two objects; within a
  Page the same sha shares one object.
- Material volume tiers:

| Volume | Placement |
|---|---|
| Small (a few) | `attach`; reference them from the `{#materials}` section |
| Medium (dozens) | filename prefixes (temporary) |
| Large (hundreds) | child component session (material library, `cmp-materials`) |

## 6. Report and derived area

```text
__files__/report/rpt-0001/
├── plan.json                 # report plan (text, in git)
├── manifest.json             # report manifest (text, in git)
├── document.json             # report document (text, in git)
├── plans/                    # format plans/layout caches (gitignored)
├── previews/                 # previews (gitignored)
└── artifacts/                # HTML and other derived renders (gitignored)
```

- docx/pptx binaries are **blobs** in the project root Page object area; the report
  manifest records `file_id` + logical name, not a materialized path.
- `__files__/outputs/registry.json` is the output registry (text).
- Report history is expressed by the project git commit; `sa report archive` is
  removed. Legacy `__files__/report/<id>/archives/` and `archive/reports/` directories are
  kept but no longer written, and are ignored on load.

## 7. Template skeletons and runtime directories

Packaged `resources/templates/` is the skeleton source; `sa project new` /
`sa session new` lay out pages from templates:

| Skeleton | Contents | Relation to runtime |
|---|---|---|
| `project/` | legacy project skeleton (brief/ search/ analysis/ outputs/ report/ publish/ references/ work-orders/ tools/ archive/) | migrated legacy projects use it; v1 projects use root page + __record__.json |
| `report/` | report plan, Markdown draft | used by `sa report init` |
| `output/` | output requests, Output Plans, Render Layout, registry samples | `sa output init` / `sa deck` / `sa document` |
| `ppt/` | deck outline, design intent, design case records | copied into projects when designing presentations |
| `research/` | paper analysis skeletons, research-loop samples | writing templates |
| `synthesis/` | retrospective/decision/design samples | writing templates |
| `dialect/` | local vocabulary starter | `sa dialect init` |
| `program/` | legacy Program skeleton (compatibility) | new work uses arca / Space |
| `builtin/` | entity templates (`stp-*` / `vtl-*` / `tst-*` / `ftl-*` / `cmp-*`) | register before instantiation |

Built-in templates only provide skeleton pages, part placeholders and skill hooks.

## 8. File/schema reference

| File | Schema | Notes |
|---|---|---|
| `arca.json` | `sa.arca/1` | root container and members |
| Space `.wiki/space.json` | `wiki-space/v2` | carrying unit |
| Project `__record__.json` | `sa.project/1` | identity + git threshold |
| `<page>/__files__/manifest.json` | `wiki-files/v1` or `/v2` | managed file list; v2 when objects/ref exist |
| `__files__/session.json` | `arca.session/1` | session card |
| `__files__/section.json` | `arca.section/1` | section card |
| `__files__/chapter.json` | `arca.chapter/1` | chapter card |
| `__files__/book.json` | `arca.book/1` | book card |
| `__files__/network.json` | `arca.network/1` | network |
| `__files__/folds.json` | `arca-wiki/folds/v1` | fold anchors |
| `.arca/large-text.json` | `sa.large-text/1` | large-text registry |
| `__files__/citations.json` | `sa.citations/1` | commit citation records |
| `.templates/<id>.<ver>.json` | `arca.session-template/1` | registered template |
| `__files__/legacy-aliases.json` | `sa.legacy-alias/1` | legacy ID → new reference |

## 9. IDs

| Object | Rule | Example |
|---|---|---|
| arca | directory + `arca_<slug>` | `demo-arca` / `arca_demo-arca` |
| Space | lowercase short name, unique in arca | `research` |
| Project | `p-<YYYYMMDD>-<slug>` | `p-20261130-demo-project` |
| topic/task/view | `ses-` / `task-` / `view-` + date + slug | `ses-20261130-demo-topic` |
| narrative | `sec-` / `ch-` / `bk-` + date + slug | `sec-20261130-demo-section` |
| Page/File/network/node | `page_` / `file_` / `net-` / `n-` | `net-20261130-demo-topic` |

Slugs are `^[a-z][a-z0-9-]{0,63}$`; use `--date YYYY-MM-DD` to pin the date for tests.

## 10. Do not hand-edit

- `.wiki/**`: Space metadata, cache, baseline.
- `__files__/session.json`, `__files__/network.json`, `__files__/manifest.json`,
  `__files__/folds.json`: managed structures; one changed byte breaks hashes and aliases.
- `__files__/objects/**`: written by the product; use `sa file restore` if damaged.
- `__record__.json`: project identity; create via CLI.
- Correct via commands (`write-body`, `network retract`, `file restore`,
  `project reconcile --apply`), which refresh the baseline after a managed write.
