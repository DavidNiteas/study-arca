# Study Arca documentation

Study Arca is a **research information engineering** tool: it turns questions, evidence,
conclusions, discussions and deliverables into addressable, citable, verifiable and
versioned records, then derives reports and presentations from the same records.

Each of the seven documents covers one area; read the one that matches your task.

## Seven documents

| Document | Covers | Read when |
|---|---|---|
| [00 · Getting started](00-getting-started.md) | install, doctor, arca/Space/Project, templates, first session, git version chain | first use |
| [01 · Core concepts](01-concepts.md) | arca / Space / Project / entities / templates / networks / **commit versions** / Page-owned blobs / citations | you want the "why" |
| [02 · Project layout](02-project-layout.md) | real on-disk layout (`.git`, `.arca/`, `__files__/objects/`) | finding files / scripting |
| [03 · Workflow](03-workflow.md) | daily loop and command surface by purpose | day-to-day work |
| [04 · Migration](04-migration.md) | importing legacy workspaces (`research/cycle.json` or synthesis) | moving existing work |
| [05 · Blob transport and LFS](05-blob-transport.md) | three blob transport modes, `sa blob switch`, platform prerequisites, diagnostics and out-of-band copy recipes | moving bytes to another machine, choosing a blob mode |

Chinese docs are under `docs/` with the same chapter and command structure.

## Three shortest paths

1. **Start a new study**
   00 → `sa arca init` → `sa space create` → `sa project new` → register templates →
   `sa session new` → `sa network init` → write body → `git commit`.
2. **Take over a running study**
   01 (cards, networks, commit versions) → 03 (status commands) → `sa project view` for
   the entity list → `sa session show` / `sa network show` / `git log`.
3. **Import a legacy workspace**
   04 (source detection + three-stage API + CLI post-actions) → reconcile with
   `sa project check` and `sa migrate verify`.

## Conventions

- Commands are written as `sa` (long name `study-arca`; from source use
  `python -m study_arca`).
- Every command prints a **single-line JSON receipt** by default; `--json` prints the
  machine-readable part on some commands. Human summaries go to stderr or `--help`.
- IDs and directory names in examples are fictional (`demo-` prefix).
- Quote paths containing spaces; examples use PowerShell. In bash, replace the backtick
  continuation with `\`.
- Write only through the CLI. Hand-editing managed JSON (cards, `network.json`,
  `__files__/manifest.json`) breaks hashes; `sa * check` / `sa verify` will report it.
- **A version is every commit of the project's git repository.** There is no other
  version entity. Deliverables and citations pin a commit; archive/release are gone.
