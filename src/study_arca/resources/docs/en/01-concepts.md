# 01 · Core concepts

This chapter describes the **current model**: container layers, where text and blobs
live, and how versions and citations work. After reading it you can interpret
`sa * show` and `sa verify`.

## 1. Four container layers

```text
arca     root container: a directory + arca.json (members)      → arca_<name>
└── Space        carrying unit: a page tree + .wiki/space.json  → space_<name>
    └── Project  study workspace: root page + __record__.json + .git → p-<date>-<slug>
        └── entities (session / section / chapter / book)        → ses-/task-/view-/app-/sec-/ch-/bk-
```

- **arca** is the on-disk root (`sa arca init`). `arca.json` (`sa.arca/1`) records
  `arca_id`, name and member Spaces; arca is a **pure container** with no default Space.
- **Space** is the carrying unit (`sa space create`). `.wiki/space.json` records
  `space_id`, `root_page_id` and the default content profile.
- **Project** is a study workspace (`sa project new`). Identity lives in `__record__.json`
  (`sa.project/1`); each project is an **independent git repository**.
- **Entities** are nodes of the project page tree; each has a card (`__files__/*.json`) and
  body pages.

Space only understands pages; Project and entities are product concepts. The Space root
page only registers which projects exist; business summaries come from
`sa project view --space` (read-only).

## 2. Machine truth vs human pages

| Form | Location | Role |
|---|---|---|
| Machine truth | `__record__.json`, `__files__/*.json` (cards/network/manifest/citations) | verification, retrieval, citation |
| Human pages | `__index__.md` and part pages (Markdown) | reading, reports, rendering |

Machine truth wins; `sa * check` / `sa verify` report drift. Hand-editing managed JSON
outside the body breaks hashes and aliases.

## 3. Project

Key fields in `__record__.json`:

```json
{
  "schema": "sa.project/1",
  "project_id": "p-20261130-demo-project",
  "name": "Demo study",
  "space_id": "space_research",
  "root_page_id": "page_01M8…",
  "created_at": "2026-11-30T09:00:00+00:00",
  "legacy": false,
  "git": {"large_text_threshold_bytes": 1048576}
}
```

- `project_id` = `p-<YYYYMMDD>-<slug>`; the date can be pinned with `--date`.
  Same-day/same-slug creation is refused.
- Lifecycle has two states: `active` / `suspended` (`suspended_at`; resuming only clears
  the pointer). **There is no archived**: the study is ongoing; versions are git commits.
- Migrated projects carry `legacy: true` and `legacy_status`.
- `git.large_text_threshold_bytes` is the per-project large-text threshold (1 MiB default).

## 4. Entities and IDs

| Entity | Prefix | Typical use |
|---|---|---|
| topic session | `ses-` | one question and its conclusion |
| task session | `task-` | a tracked piece of work |
| view session | `view-` | audience-facing reorganization |
| app session | `app-` | a session used as a program (see §14) |
| section / chapter / book | `sec-` / `ch-` / `bk-` | narrative layers across sessions |

- id = `<prefix>-<YYYYMMDD>-<slug>`; slugs are lowercase ASCII and hyphens.
- IDs are never reused; deleted numbers leave gaps (an audit signal).
- Business sessions directly own child sessions (nested directories); narrative levels
  use `cites[]`, which is a reference, not physical ownership.

## 5. Cards, templates and features

A card is `__files__/session.json` (`arca.session/1`; narrative levels use
`arca.section/1`, `arca.chapter/1`, `arca.book/1`):

```json
{
  "schema": "arca.session/1",
  "session_id": "ses-20261130-demo-topic",
  "title": "Demo topic",
  "template_id": "stp-topic",
  "template_version": "1",
  "template_sha256": "fa96321b0665…",
  "parent": null,
  "parts": {"abstract": {"page_id": "page_…", "section": "abstract"}, "body": {"…": "…"}},
  "lifecycle_inputs": {"suspended_at": null},
  "features": ["topic"],
  "created_at": "2026-11-30T09:00:00+00:00"
}
```

- **Templates** (`arca.session-template/1`) are data JSON registered with
  `sa template register`: `entry` (`stp-*` / `vtl-*`), `feature` (`ftl-*` / `tst-*`),
  `component` (`cmp-*`).
- **Features** are labels: `topic` / `task` / `interactive` / `survey` / `material` /
  `view`. Entry templates compose features via `features[]`.
- **Components** have no independent lifecycle; they live and derive from their host.
- `template_sha256` fixes the semantics an instance received; overwriting a same-version
  template reports template drift.
- Legacy `archive{}` / `archived_at` in old cards are tolerated on read and dropped on
  the next managed write; `sa * check` warns about them.

## 6. Parts and anchors

`parts` slices the body (`abstract` / `body` / `goal` / `progress` / `conclusions` /
`survey` / `materials` / `participants` / `view-definition` / `view-outputs` …), each
pointing at a page or a section inside a page.

- Write with `sa session write-body <session> --file <md> --body-part <part>`.
- Declare anchors like `## Body {#body}`. Titles may change; anchors may not. Missing
  anchors produce `sa session check` warnings.
- Conditional write: `--expect-revision <rev>` refuses with `revision_conflict` if the
  page changed.

## 7. Networks

Each entity may have one network (`__files__/network.json`, `arca.network/1`): nodes + edges.

```text
node types: source | material | structured | session | dispute | gap
edges:      basis (conclusion → evidence, reverse DAG) | contradiction
```

- Nodes: `{node_id, type, label, props, refs, created_at}`; `refs[]` items are
  `{kind, value, note?}`. Files use `refs.kind=file` + sha256.
- `network retract --node` marks a retraction (no deletion); retracted nodes do not
  propagate outward.
- `network trace --node` walks `basis`; `network lint` reports structural errors and
  open contradictions.
- `network fork` copies nodes only: by default it writes
  `ref={project,page,sha256,commit}` and bytes stay in the source Page; `--deepcopy`
  copies bytes to the local object area.

## 8. Versions are git commits

- Each Project is its own git repository; **a version is every commit**. There is no
  archive/release entity.
- Text (pages, cards, networks, manifests, citation records, `.arca/large-text.json`)
  enters git.
- A tag is just a native git tag with extra information; it carries no delivery
  semantics.
- Compare/inspect/rollback with standard git (`git log`, `git show`, `git checkout`).
- Projects are forced into git: `sa project new` initializes and makes a baseline
  commit; missing git is a hard error.

## 9. Text and blob domains

| Domain | Contents | Location | In git |
|---|---|---|---|
| Text | pages, cards, network, manifest, citation records, large-text registry | `<page>/__files__/<path>` / root JSON | yes |
| Blob | attachment bytes (pdf/images/archives/docx/pptx…) | `<page>/__files__/objects/ab/cd/<sha>` | **no** |

- Blobs are **Page-owned**: bytes exist only in the owning Page's object area; the
  manifest records `sha256`/`size`/`storage=objects` and there is no materialized copy.
- **Zero deduplication**: the same bytes used by two Pages are two objects; within one
  Page the same sha shares one object.
- `.gitignore` excludes `**/__files__/objects/`; `sa verify` checks that objects are not
  tracked.
- Restore a damaged object with `sa file restore <project> --page <id> --file <id>
  --input <bytes>`; input bytes must match the manifest declaration.

Bytes kept out of git are further split by lifecycle into three classes:
**`__files__/objects/`** (resident blob, in manifest and integrity),
**`__cache__/`** (business cache, business-owned clean), and **`__temp__/`** (temporary,
24h auto-expiry). **`__src__/`** is the only versioned side area: source text enters git,
not the manifest, and feeds `text_tree_hash`. Any `__*__` under a page root is inherent
structure and is skipped by scans.

## 10. Large text

- Classification order: known blob extension → content sniffing (NUL/invalid UTF-8) →
  size threshold.
- Text above the threshold (default 1 MiB, configurable) must be registered in
  `.arca/large-text.json` (`sa.large-text/1`); otherwise managed writes and the
  pre-commit hook refuse.
- Registration keys are project-relative path + sha256 + size; a sha change requires
  re-registration.
- It is not a blob: the file stays in `__files__/` and enters git.

## 11. Citations, fork and integrity

- **Cross-level citations** (narrative): `sa section|chapter|book cite/add --cite
  <kind>:<id>`, strictly downward (book → chapter → section → session), stored in the
  card's `cites[]`.
- **Same-level citations** (session): `sa session cite <target> --from
  <project>@<commit>` imports that commit's nodes and writes a citation record
  `{source_project, commit, text_tree_hash, node_ids, blobs[], created_at}`.
  `cite --verify` returns `ok / drifted / broken / unreadable` (commits from the pre-1.4.0
  layout are `unreadable`: not broken, not repaired); folded blobs are `history-only`.
- **fork** works on network nodes only. Default is a ref (bytes are not yours);
  `--deepcopy` copies bytes, allocates a new FileId and records it in the target
  manifest. A ref shows as `reference-only` in verify and is not broken.
- **Integrity**: `complete / history-only / broken`. Fold anchors live in
  `__files__/folds.json`; only a missing sha listed in `drop` is `history-only`; a missing
  `keep` is still broken.

## 12. Reports

- Report workspace: `__files__/report/rpt-NNNN/`.
  - **Derived** files (`plans/`, `previews/`, HTML under `artifacts/`) are reproducible
    and gitignored.
  - **Deliverables** (docx/pptx binaries) are blobs in the project root Page object
    area; the report manifest records `file_id` + logical name, never a materialized
    path.
- Report sources use `<project>@<commit>` (`sa report init --from …`); the old
  `kind=archive` source is gone.
- `sa report build` / `register` / `status` share one report manifest; report history
  is expressed by the project git commit, and `sa report archive` is removed.

## 13. Write discipline

- Use the CLI: create/write/attach/link/cite/suspend/resume all have commands.
- One action at a time: `new` → `network init` → write body → link → `git commit`.
- Verification layers: `sa network lint` (structure) / `sa session check` /
  `sa project check` / `sa verify` (text/blob separation + object integrity).
  Passing machine checks is not professional review.

## 14. app-session (the fourth lineage)

research produces records, view produces presentation, app produces a **process**: a session
used as a program—fixed entry point, its own code and build, its own cache, and **no write
access to session content**.

| | research | view | app |
|---|---|---|---|
| Product | knowledge records | static presentation + portal | a running process |
| Write access | people via `sa` | reads upstream | only `__cache__/<app_id>/` |
| Entry | none | `sa view portal build/open` | `sa app run` / launcher |
| Can publish | — | reports / deliverables | optional (`sa app publish` writes files) |

- The card's `features` includes `app`; the `app-` prefix is only instantiated from the
  entry template `stp-app` (composing feature `ftl-app`), never from a feature template.
- Dedicated cache `__cache__/<app_id>/`: build artifacts, `run.log`, `runtime.json`,
  `trust.json` and the launchers all live there. It is gitignored, rebuildable, and
  reclaimed wholesale by `sa app clean-cache`.
- Read-only is a **contract + documentation convention**: `write_scope` may only be
  `cache-only`, and `sa` does not detect out-of-bounds writes before/after a run.
  `publish` is the only write performed by `sa`, and only through managed writes.
- Missing toolchains (`node` / `tsc` / `cargo`…) are reported plainly; dependencies are
  not managed.

### 14.1 Entry contract `__src__/app.json` (`sa.app/1`)

| Field | Constraint |
|---|---|
| `schema` | exactly `sa.app/1` |
| `app_id` | `app-YYYYMMDD-<lowercase slug>` and **must equal the host `session_id`** |
| `capabilities` | subset of the controlled vocabulary `build` / `publish` |
| `entry` | required: non-empty `command` argv array, relative `cwd` without `..`; optional `kind` (`python`/`node`/`compiled`/`cli`, descriptive only) |
| `build` | present **iff** `capabilities` contains `build`; shaped `{command: [...]}` |
| `artifacts[]` | `path` relative to `__cache__/<app_id>/`, no escape; boolean `publish`; optional `media_type`; flat `publish_as` |
| `write_scope` | only `cache-only` |
| `notes` | optional string |

fail-closed essentials: unknown keys are rejected everywhere (top level / `entry` / `build` /
each artifact has a whitelist); a missing file, bad JSON or wrong shape is an error—never an
empty contract, never a guess; one validation pass **aggregates all errors**; declaring
`publish` requires at least one artifact with `publish=true` and a valid `publish_as`;
`publish_as` must not collide with reserved names (`session.json` / `network.json` /
`citations.json` / `manifest.json`) and is deduplicated by casefold. `sa session check` adds
an `app_contract` item for app cards (WARN when invalid, so legacy sessions are not blocked).

### 14.2 Trust gate (by code digest)

Commands that execute `__src__` code (`run` / `start` / `build`) pass the gate; `publish`
does not execute a command (it only promotes cached build artifacts into Files), but it is
gated too because those artifacts come from code:

- The digest covers git-visible files of the `__src__` **working tree** (tracked plus
  untracked-but-not-ignored): `sha256(path\0blob_sha)` over sorted entries; non-git projects
  fall back to a directory walk with a fixed ignore set.
- `trust.json` lands in `__cache__/<app_id>/` with `{digest, confirmed_at}`.
- First run, or any digest change, requires an explicit `--allow-exec`; passing records the
  new digest—**change the code, confirm again**.
- `status` / `launcher` / `clean-cache` do not execute code and skip the gate;
  `publish --dry-run` executes nothing and writes nothing, so it is exempt.
- Refusal paths **write nothing** (no trust record, no stale-runtime cleanup) and exit 3.

`__src__/.gitignore` is authored by the app author and should at least exclude
`node_modules/`, `dist/`, `target/`—dependencies and build output must not enter the digest,
otherwise every build would invalidate it and force re-confirmation.

### 14.3 Runtime and single instance

`__cache__/<app_id>/runtime.json` (`sa.app-runtime/1`) records `pid` / `port` / `token` /
`started_at` / `host`.

- `host` is fixed to `127.0.0.1`: local HTTP binds loopback only; `token` is mandatory for
  any write entry point.
- **Single instance** covers both `run` and `start`: a live instance is refused (exit 3; run
  `sa app stop` first).
- A stale runtime (pid not alive) needs `--force` to take over; `--force` only takes over a
  dead pid and **never kills a live one**. When identity cannot be verified (insufficient
  permission) the pid is treated as alive—refusing is safer than taking over wrongly.
- `stop` is polite first: graceful terminate, then force-kill on timeout; `not_running` only
  clears the stale record.
- Injected SDK environment: `SA_APP_ID` / `SA_APP_SESSION` (read-only root) /
  `SA_APP_CACHE` (the only writable path) / `SA_APP_READONLY=1` / `SA_APP_TOKEN` (plus
  `SA_APP_PORT` with `--port`); bytecode caches go to `__cache__/<app_id>/pycache`, never
  `__pycache__` inside `__src__`.

### 14.4 Launcher and publish

- `sa app launcher` writes `launch.cmd` / `launch.sh` whose body is a single line
  `sa app run <session> --force`—semantics live in `app.json`, the launcher is just a shell.
  Double-click launching has three prerequisites: a **v2 project** (with `__record__.json`),
  the session **inside a Space**, and `sa` **on PATH**.
- `sa app publish` handles only `artifacts[].publish=true` and always targets **the app
  session's own root page**:
  - binary / `.svg` → the Page object area (`storage=objects`, bytes stay out of git);
  - text (`.md` / `.json` / `.csv` …) → `__files__/`, becoming a **pending change** (normal);
  - `sa` **never commits**; partial failures report `status=partial` and never roll back
    already-published items.

