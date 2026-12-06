# Study Arca documentation

Study Arca is a research information engineering tool. It turns the questions,
evidence, conclusions, discussion, and deliverables of a research effort into
records that can be addressed, cited, verified, and versioned. Reports and
presentations are derived from those records.

This directory ships with the package. Six documents each cover one area; read the
one that matches your task.

## The six documents

| Document | What it covers | Read it when |
|---|---|---|
| [00 · Getting started](00-getting-started.md) | install, health check, arca/Space/Project, first session, template registration, skill injection | first time using the tool |
| [01 · Core concepts](01-concepts.md) | arca, Space, Project, entities, templates, networks, archives, citations | you want to know why the model is shaped this way |
| [02 · Project layout](02-project-layout.md) | on-disk directories, every important file, template skeleton correspondence | you are looking for a file, writing a script, or checking a shape |
| [03 · Workflow](03-workflow.md) | five work domains and the common command surface, grouped by purpose | daily research work |
| [04 · Importing an old-format workspace](04-migration.md) | identifying a source workspace, the import pipeline, and the `sa migrate` commands | moving an existing workspace into an arca |
| [README](README.md) | this index | you are deciding where to start |

A Chinese edition of the same set lives one level up.

## If you read only one page

Start with **00 · Getting started** if the tool is new to you. It contains the only
sequence you must follow exactly: register templates before instantiating, and call
`network init` before `cite`. Everything else can be looked up when needed.

The English set can be exported on its own; the `en/` prefix is stripped:

```powershell
sa docs export .\arca-docs-en --lang en
```

## Three shortest paths

1. **Start a new research project**
   00 → `sa arca init` → `sa space create` → `sa project new` → register templates →
   `sa session new` → `sa network init` → write the body → `sa session archive`.
2. **Take over work in progress**
   01 (cards and networks) → 03 (state-reading commands) → `sa project view` for the
   entity list → `sa session show` / `sa network show` / `sa session versions` for
   the current state.
3. **Move an old workspace in**
   04 (identify the source workspace, understand the pipeline, run the three
   post-import commands) → after import, use `sa project check` and
   `sa migrate verify` to reconcile.

## Reading conventions

- Commands are written as `sa`. The long name is `study-arca`; in a source checkout
  you can also use `python -m study_arca`.
- Most commands print a single-line JSON receipt. `--json` restricts output to the
  machine-readable part on commands that support it. Human summaries go to stderr,
  or read the field descriptions in `--help`.
- All example IDs and directory names are fictional and use a `demo-` prefix (for
  example `demo-project`, `ses-20261130-demo-topic`). They do not refer to real data.
- Quote paths that contain spaces. Examples use PowerShell; on bash, replace a
  trailing backtick with `\`.
- Writes go through the CLI only. Hand-editing a card (`files/session.json`), a
  network (`files/network.json`), or an archive slice breaks hashes and aliases, and
  the `sa * check` commands will report it.

## Where data lives

| Data | Location |
|---|---|
| container membership | `arca.json` (`sa.arca/1`) |
| Space identity and page tree | `.wiki/space.json`, `index.md`, `page.json` |
| project identity | `record.json` (`sa.project/1`) |
| entity card | `files/session.json`, `files/section.json`, `files/chapter.json`, `files/book.json` |
| body text | `index.md` with `{#part}` anchors |
| attached bytes | `files/` plus `files/manifest.json` |
| reasoning network | `files/network.json` (`arca.network/1`) |
| release slice | `files/archive/vN.json` (`arca.archive/1`) |
| old-ID lookup | `files/legacy-aliases.json` (`sa.legacy-alias/1`) |
| output registry | `outputs/registry.json` (`sa.outputs/1`) |
| external delivery | `publish/` and `publish/packed/` |
| packaged resources | `src/study_arca/resources/` (templates, skills, docs) |

## Boundaries

These documents describe installation, creation, use, and import. They do not
contain internal development history, design authority claims, or promises about
unimplemented features. Every command and schema name in them can be checked on the
local installation with `sa --help` and by reading the files under a project.
