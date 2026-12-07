# 03 · Workflow

This chapter gives the **five-domain loop** (what to produce at each step and where it
lands) and the command surface grouped by purpose.

## 1. Five-domain loop

| Domain | Produce | Location |
|---|---|---|
| Framing | question, audience, scope, deadline, acceptance; principal investigator approval | topic session body and materials |
| Survey | search paths, source registry, raw materials | `{#survey}` + `source` nodes + `__files__/` (blobs in objects) |
| Analysis | conclusions, evidence, conflicts, gaps | `{#conclusions}` + `structured`/`dispute`/`gap` nodes + `basis`/`contradiction` edges |
| Discussion | multi-party transcripts, feedback handling | child session (`{#participants}`) or `{#progress}` |
| Presentation | view definition, output formats, versioned material | `view-` session + `sa report` / `sa deck` |

The loop is not a pipeline: discussion can send work back to analysis, gaps become the
next round's questions, and presentation can send work back to content. Every step must
land in records, and `git commit` turns the current state into a version.

## 2. Command surface

All commands are `sa <group> <action>`; `sa --version` prints the version,
`sa <group> --help` prints parameters.

### Containers and start

| Command | Purpose |
|---|---|
| `sa arca init <dir> [--name] [--space <short>]` | create arca (pure container; `--space` creates the first Space) |
| `sa space create <arca> --name <short>` | create a Space and register the member |
| `sa project new <space> --title --slug` | create a project (root page + `__record__.json` + `.git` baseline) |
| `sa project list <space>` | list projects (with structure errors/orphans) |
| `sa project view <project>` / `--space <space>` | project entity list (managed write) / read-only Space summary |
| `sa project check <project>` | project health check |
| `sa project coverage <project>` | coverage matrix: sessions claimed by narrative layers |
| `sa project reconcile <project> [--apply]` | page body reconciliation |
| `sa project large-text <path> --reason "…"` | register text above the threshold |
| `sa project index <space>` | refresh the Space root registration block |
| `sa verify <project>` | version-chain inspection: text/blob separation + object integrity + project check |

### Content (four entity levels)

| Command | Purpose |
|---|---|
| `sa session new <project> --template … --title --slug [--parent]` | create a session |
| `sa section new` / `sa chapter new` / `sa book new` | create narrative entities |
| `sa session add-component <session> --template cmp-materials …` | attach a component (material library) |
| `sa session write-body <ref> --file <md> [--body-part] [--stdin]` | write a body part |
| `sa session attach <ref> <file> [--as] [--page]` | mount a material (blobs go to objects) |
| `sa session list <project>` / `show` / `check` | list / show / single-entity check |
| `sa session suspend` / `resume <ref> --note` | suspend / resume |
| `sa session cite <target> --from <project>@<commit> [--node]` | cite a commit's nodes |
| `sa session cite <target> --verify` | verify citation records (`ok/drifted/broken`) |
| `sa file restore <project> --page <id> --file <id> --input <bytes>` | restore an object from declared bytes |

(`section` / `chapter` / `book` also have `cite-add` / `cite-remove` and `--cite <kind>:<id>`.)

### Networks and structure

| Command | Purpose |
|---|---|
| `sa network init <ref>` | create an empty network (required before linking/cite) |
| `sa network add-node <ref> --type … --label … [--props|--props-file] [--refs]` | add a node |
| `sa network link <ref> --rel basis\|contradiction --from-node --to-node` | add an edge |
| `sa network retract <ref> --node` | retract a node (mark only) |
| `sa network show` / `lint` / `trace` | counts / structural check / evidence walk |
| `sa network fork <target> --from <source> --node [--deepcopy]` | copy a node; default ref, `--deepcopy` copies bytes |

### Checks and status

| Command | Purpose |
|---|---|
| `sa network lint` / `sa session check` / `sa project check` | structure / entity / project checks |
| `sa verify <project>` | text/blob separation + object integrity + project check |
| `sa lint <project>` | legacy evidence/citation checks (`--strict` makes warnings non-zero) |
| `sa status <project>` | count summary |
| `sa temp clean [--older-than Nd]` | clean expired `__temp__` in a project (default 24h) |
| `sa doctor` / `sa selftest` | environment check / self test |

### Presentation and output

| Command | Purpose |
|---|---|
| `sa report init <project> --id rpt-0001 --title … [--from <project>@<commit>]` | create a report (optional commit source) |
| `sa report validate` / `document` / `build` / `register` / `status` | report chain |
| `sa deck convert` / `validate` / `build` / `preview` | native PPTX chain |
| `sa document convert` / `validate` / `build` | Markdown/Document → DOCX / HTML |
| `sa experience convert` / `validate` / `build` | experience outputs |
| `sa render build\|html\|docx\|pptx <project>` | render directly from Markdown |
| `sa output init` / `apply` / `status` / `lint` | output registry |
| `sa pack <project> --version <v>` | pack into `publish/packed/` |

### view portal and SVG export (`sa view`)

| Command | Purpose |
|---|---|
| `sa view portal build <session> [--strict] [--verify-citations] [--json]` | build the portal static site (reads the session only, writes derived files only) |
| `sa view portal open <session>` | build, then open `index.html` in the system browser |
| `sa view portal clean <session>` | remove that session's portal directory (idempotent, refuses symlinks) |
| `sa view export <session> --format svg [--out <path>] [--json]` | network graph → SVG bytes → the session's Page object area |

**Portal** (`sa view portal`):

- Lands in `<session>/__cache__/portal/`: `index.html` + `pages/<part>.html` + `assets/<sha>` +
  `data/portal.json` + `style.css`. Everything is **derived**: gitignored, rebuildable at any
  time, reclaimable with `clean` (only exception: the first build may append `**/__cache__/`
  to the Space root `.gitignore`).
- The page header shows **based on `<commit>`**—a static site never follows commits on its own,
  so use that version to tell whether it reflects the current state.
- It reads this session only; upstream content appears as `<project>@<commit>` coordinates,
  never copied body text.
- Citation entries are **not verified live by default** (`not_checked` is just the recorded
  static summary); `--verify-citations` verifies in place. Warnings (missing objects, ambiguous
  slices, …) still exit 0 by default; `--strict` exits 1.
- **The portal is not a release artifact**: artifacts meant for outsiders are the report chain's
  docx/pptx/html (`sa report` / `sa deck` / `sa render`); the portal is the author's working-area
  viewer of the **current working tree**.

**SVG export** (`sa view export`):

- The network graph is rendered to SVG bytes and, via `managed_write`, lands in the **Page object
  area** of the session root page (`storage=objects`, registered in the manifest); SVG is still a
  blob: not diffable, not in git.
- `--out` writes an extra copy: inside the project only under `__cache__/`; outside the project
  it must be a plain directory—paths inside another git repo or a v1 project (`__record__.json`)
  are refused, as are existing symlink/hard-link targets (no write-through). An empty network is
  refused, so no empty SVG is produced.
- Re-exporting the same name is idempotent: same FileId, one manifest entry, objects overwritten
  by the new sha (old objects are never GC'd).

**Difference from `sa project view`**: `sa project view` refreshes the entity list on the
**project root page** (a managed write; `--space` is a read-only summary). `sa view` presents a
**single session**—the portal writes `__cache__/portal/` (derived, rebuildable) and `export`
writes the Page object area. Different command groups, different write surfaces.

### Templates, skills and assets

| Command | Purpose |
|---|---|
| `sa template register <target> --file <json> [--level project\|arca] [--force]` | register a template |
| `sa template list <target>` | list registered templates |
| `sa agent init [--target] [--force]` | inject packaged agent skills |
| `sa skill inject <name> [--from] [--target] [--all-workspaces]` | inject any packaged skill |
| `sa docs export <dest> [--lang all\|en] [--force]` | export docs |
| `sa dialect init` / `status` / `import` / `promote` | local vocabulary |

### Legacy workspaces

| Command | Purpose |
|---|---|
| `sa cycle init` / `capture` / `apply` / `status` / `lint` | research-loop records |
| `sa synthesis init` / `apply` / `alignment` / `decision` / `snapshot` / `build` … | retrospective-alignment-decision |
| `sa work new` / `list` / `status` | work items |
| `sa input add <project> --file` | record principal-investigator material |
| `sa source <project> [--batch] …` | source registry (E1–E4) |
| `sa ref add` / `check` / `verify` | cross-workspace reference materialization |
| `sa research-ir build` / `validate` / `snapshot` | research IR |
| `sa migrate verify` / `fold` / `repair-aliases` | migration verify / preserved fold / alias repair |
| `sa migrate layout-v2 <project> [--dry-run]` | legacy page layout → `__xxx__` thin converter (in-place renames + embedded path replace + single commit) |

## 3. Daily loop

```powershell
# 1) inspect state (read-only)
sa session list .\demo-arca\research\p-20261130-demo-project
sa network show <session>; git -C <project> log --oneline

# 2) open a sub-question (write)
sa session new <project> --parent <round task> --template stp-topic `
  --title "Demo sub-question" --slug demo-subquestion
sa network init <sub-session>
sa session write-body <sub-session> --file goal.md --body-part goal

# 3) evidence: register source + attach material + link
sa session attach <sub-session> .\demo-source.pdf --as demo-source.pdf
sa network add-node <sub-session> --type source --label "Demo source"
sa network add-node <sub-session> --type structured --label "Demo conclusion"
sa network link <sub-session> --rel basis --from-node <conclusion> --to-node <evidence>

# 4) close: check → commit (version)
sa session check <sub-session>
sa network lint <sub-session>
git -C <project> add -A; git -C <project> commit -m "round conclusions"

# 5) deliver: cite into a view or report
sa session cite <view session> --from <project-id>@<commit>
sa report status <project>
```

## 4. Check order (smallest to largest)

```text
sa network lint <session>     # structure: broken edges, open contradictions
sa session check <session>    # entity: card/manifest/parts/cites/template/features
sa project check <project>    # project: all entities + Space model
sa verify <project>           # text/blob separation + object integrity + project check
sa lint <project>             # legacy projects only: evidence and citations
```

Exit codes: `0` pass; `1` failure or deprecated entry; `2` semantic refusal (valid
arguments but not allowed in this state, e.g. unregistered template, missing network).

## 5. Boundaries

- Write only through the CLI; hand-editing managed JSON shows up in checks.
- **Versions use git**: `git commit` is a version; there are no `sa versions` or
  `sa * archive` commands.
- `sa pack`, remote sync and push never happen automatically.
- Most `sa program` actions are deprecated and print guidance; use `sa arca init` /
  `sa space create`.
- Passing machine checks is not professional review.
