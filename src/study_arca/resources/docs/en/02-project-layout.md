# 02 · Project layout

This page maps the model onto disk: which directories exist, which files are
authoritative, how the `files/` area grows, and how the packaged template skeleton
corresponds to a real project. Paths below assume an arca named `demo-arca` with a
Space named `research`.

## 1. The arca tree

```text
demo-arca/
├── arca.json                       sa.arca/1: arca_id, name, members
├── research/                       a Space created by space create
│   ├── .wiki/
│   │   ├── space.json              space_id, root_page_id, content profile
│   │   ├── catalog.json            page index cache (rebuildable)
│   │   ├── page-baseline.json      last endorsed page baseline
│   │   ├── ledger.jsonl            append-only operation ledger
│   │   └── objects/                content-addressed snapshot objects
│   ├── index.md                    Space root page (the project index)
│   ├── page.json
│   └── p-<YYYYMMDD>-demo-project/  one project
└── templates/                      arca-level template registry
```

`arca.json` only lists members. `arca init` writes just that file (a pure container with
no Space); `space create` appends members (`arca init --space <short>` creates the first
one in a single step). Arcas created before 1.2.2 may keep a legacy `home` Space; it has
no special meaning and is kept only for compatibility.

Everything below a Space is pages or project content. Do not add business facts to the
arca level.

## 2. A project root

A project created by `sa project new` is deliberately minimal:

```text
p-<YYYYMMDD>-demo-project/
├── record.json      sa.project/1: project_id, name, space_id, root_page_id, legacy
├── index.md         project root page (human entry; project entity list)
├── page.json        page descriptor
└── .templates/      project-level template registry (managed sidecar)
```

The Space root page is refreshed by `sa project index`; a project's root page is
refreshed by `sa project view`. Both are managed writes: they update the page body
and its revision. Use `sa project view --space` when you only want a read-only Space
summary.

## 3. A session directory

Every session is a directory inside the project. Its ID is the directory name.

```text
ses-20261130-demo-topic/
├── index.md                 body page; parts are marked with {#anchor}
├── page.json                page descriptor
└── files/
    ├── session.json         arca.session/1: card
    ├── manifest.json        attached-byte manifest (file_id, path, sha256, size)
    ├── network.json         arca.network/1 (after network init)
    ├── legacy-aliases.json  sa.legacy-alias/1 (imported projects only)
    ├── archive/
    │   └── v1.json          arca.archive/1: immutable release slice
    └── <attached files>     original bytes, one flat level
```

Narrative entities use the same shape with a different card name and schema:
`section.json` (`arca.section/1`), `chapter.json` (`arca.chapter/1`), and
`book.json` (`arca.book/1`).

Child sessions are real subdirectories of the parent session. The parent card does
not list them in a separate index; the tree itself is the containment. Narrative
entities instead keep `cites[]` in their card. A `cites[]` entry is a citation, not
a child directory.

## 4. The `files/` area has three tiers

`files/` is a flat directory by design. The storage backend matches file names at
the top level; **true subdirectories under `files/` are not supported** (the single
exception is the managed `archive/` directory). Choose a tier by volume:

| Volume | Shape | What to do |
|---|---|---|
| a handful | flat `files/` | attach files directly; list each one in the `{#materials}` paragraph |
| tens | flat + prefix naming | give names a stable prefix so they stay readable; this is a temporary measure |
| hundreds | component session | create a material library with `sa session add-component <host> --template cmp-materials` |

A material library component is itself a session:

```text
<cmp-session>/  (for example ses-<date>-demo-library/)
├── index.md            library index and per-file notes
├── page.json
└── files/
    ├── manifest.json
    ├── network.json    relations between materials (supersedes / contradiction)
    └── <material bytes>
```

The host page points at the library with a FileId. When you need a directory tree,
the tree is the session tree: attach child component sessions instead of nesting
directories under `files/`.

## 5. Project-level working directories

The packaged project skeleton (`templates/project/`) defines the fuller shape used
by stocked projects. A fresh project only has the minimal root; these directories
appear when the work needs them:

| Directory | Contents | Purpose |
|---|---|---|
| `brief/` | `brief.md`, `inbox/`, `provided/manifest.json` | request-side input; `inbox/` is a staging area, `provided/` is the registered copy |
| `analysis/` | `coverage.md`, `findings/facts.json`, `findings/claims.json`, `findings/conflicts.json`, `research-ir/` | analysis ledger and gap register |
| `references/` | `index.json` (`sa.references/1`) plus immutable copies | materialized copies of facts from another workspace |
| `report/` | `document.json` (`sa.document/1`), generated HTML/DOCX/PPTX | report workspace; regenerable |
| `outputs/` | `registry.json` (`sa.outputs/1`) and output records | registry of rendered outputs and reviews |
| `publish/` | `v<X.Y>/`, `release/`, `packed/` | external delivery; `packed/` appears only after `sa pack` |
| `search/` | `index.json`, per-source directories | source search workspace in stocked projects |
| `tools/` | project-specific scripts | automation that only calls public CLI commands |
| `dialect/` | `dialect.json` (`sa.dialect/1`) | project-local vocabulary |

Stock projects may also contain additional historical directories. Treat those as
read-only context, not as part of the current write model. New work should use
sessions, cards, networks, and archive slices.

## 6. Template skeleton correspondence

The package ships skeleton data, not live project data:

| Resource path | What it provides |
|---|---|
| `templates/project/` | the fuller project skeleton mapped in section 5 |
| `templates/builtin/` | the ten session templates: `stp-*`, `vtl-*`, `tst-*`, `ftl-*`, `cmp-*` |
| `templates/report/` | report plan and Markdown draft skeleton |
| `templates/output/` | request, document plan, deck plan, experience plan, render layout, output/review records |
| `templates/ppt/` | outline, design intent, and design case skeletons |
| `templates/dialect/` | a starting local dialect manifest |
| `templates/program/` | Program index skeleton for Git-linked nodes |

These are copied or read by the CLI. Do not edit the packaged copies to change a
project; register a project-level template or write through commands instead.
`sa docs export` exports documentation only, not the template set.

## 7. Naming and placement rules

- Project directory: `p-<YYYYMMDD>-<slug>`; session directory: the session ID.
- External material: attach through the CLI, keep the original file name or pass
  `--as`. The manifest records `file_id`, `path`, and `sha256`.
- Long-term material libraries: one component session, not one directory per
  material.
- A fact copied from another workspace: put it under `references/` through
  `sa ref add`, not directly under the session's `files/`.
- Generated reports: keep them under `report/` or the report workspace; do not
  overwrite source pages.

## 8. What not to edit by hand

Do not hand-edit any of these:

- `record.json`;
- `files/session.json`, `section.json`, `chapter.json`, `book.json`;
- `files/network.json`;
- `files/manifest.json`;
- `files/archive/vN.json`;
- `files/legacy-aliases.json`;
- `.wiki/*.json`.

They carry managed hashes and aliases. The CLI writes them atomically and updates
the manifest. A manual edit usually produces a hash mismatch, a broken alias, or a
page-baseline drift report.

## 9. Verifying the shape

```powershell
sa project check <project>          # card/parts/cites/network/template/archive checks
sa project view <project>           # refresh and print the entity list
sa project list <space>             # list projects
sa project coverage <project>       # read-only: which sessions are cited by narrative layers
sa project reconcile <project>      # page-baseline drift; dry-run by default
```

`project check --deep` forces a full re-hash instead of trusting the catalog's stat
cache. Use it after copying a project between machines or after any suspicious
change.
