# 01 · Core concepts

This page describes the current model only: container layers, record storage, what
"publishing" means, and how a citation becomes valid.

## 1. Four container layers

```text
arca        root: one directory + arca.json (member list)        -> arca_<name>
└── Space       shelf: one page tree + .wiki/space.json           -> space_<name>
    └── Project research unit: root page + record.json           -> p-<date>-<slug>
        └── Entity (session / section / chapter / book)           -> ses-/task-/view-/sec-/ch-/bk-
```

- **arca** is the root on disk (`sa arca init`). `arca.json` (`sa.arca/1`) stores
  `arca_id`, name, and member Spaces. An arca is a pure container and predefines no
  Space: run `sa space create` (or `arca init --space <short>`) before creating a project.
  Arcas created before 1.2.2 may keep a legacy `home` Space; it exists only for
  compatibility.
- **Space** is a shelf (`sa space create`). `.wiki/space.json` stores `space_id`,
  `root_page_id`, and the content profile. The Space root page is its index.
- **Project** is the research unit (`sa project new`). Identity is in `record.json`
  (`sa.project/1`); the human entry is the root `index.md`.
- **Entity** is a page node in a project. Each level has a machine card under
  `files/` and a human body page.

Space only understands pages; project and entity are business concepts on top. The
Space root page lists projects; aggregate statistics come from
`sa project view --space`, which is read-only.

## 2. Machine truth vs human page

| Expression | Where it lives | Role |
|---|---|---|
| machine truth | `record.json`; `files/*.json` cards, networks, slices | the only basis for validation, lookup, citation |
| human page | `index.md` and its part sections | what people read; rendering and export read here |

When they disagree, machine truth wins and `sa * check` reports the drift. **Editing
JSON by hand is destructive**: hashes stop matching and aliases stop resolving.

## 3. Project record

Key fields of `record.json`:

```json
{
  "schema": "sa.project/1",
  "project_id": "p-<YYYYMMDD>-<slug>",
  "name": "Demo research",
  "space_id": "space_research",
  "root_page_id": "page_01M8...",
  "created_at": "2026-11-30T09:00:00+00:00",
  "legacy": false
}
```

`project_id` is `p-<YYYYMMDD>-<slug>`; the same slug on the same day is rejected.
`legacy` is `true` only for a project imported from an old-format workspace; it may
also carry `legacy_status` (the original status). Import status and lifecycle are
stored separately.

## 4. Entities and IDs

| Entity | Prefix | Typical use |
|---|---|---|
| topic session | `ses-` | one question and its conclusions |
| task session | `task-` | tracked work |
| view session | `view-` | re-composition for an audience |
| section / chapter / book | `sec-` / `ch-` / `bk-` | narrative layers above sessions |

An ID is `<prefix>-<YYYYMMDD>-<slug>`, with a lowercase ASCII slug. **IDs are never
reused**: a deleted number stays a gap and the gap is an audit trace. Business
sessions hold child sessions directly; section, chapter, and book point at lower
entities through `cites[]`, which is a citation, not containment.

## 5. Cards, templates, and features

An entity card is `files/session.json` (`arca.session/1`; narrative kinds use
`arca.section/1`, `arca.chapter/1`, `arca.book/1` and `section.json`,
`chapter.json`, `book.json`).

```json
{
  "schema": "arca.session/1",
  "session_id": "ses-20261130-demo-topic",
  "title": "Demo topic",
  "template_id": "stp-topic",
  "template_version": "1",
  "template_sha256": "fa96321b0665...",
  "parts": {"abstract": {"page_id": "page_...", "section": "abstract"}},
  "archive": {"current": null, "versions": []},
  "lifecycle_inputs": {"suspended_at": null, "archived_at": null},
  "created_at": "2026-11-30T09:00:00+00:00"
}
```

- A **template** is data JSON (`arca.session-template/1`), usable only after
  `sa template register`. Roles: `entry` (instantiable `stp-*` / `vtl-*`),
  `feature` (paragraph contracts `ftl-*` / `tst-*`), and `component` (attachable
  `cmp-*`).
- A **feature** is a tag from the controlled vocabulary `topic`, `task`, `view`,
  `interactive`, `survey`, `material`. An entry combines features in `features[]`
  (task ⊕ survey ⊕ material = `stp-task-survey-material`). Dependencies are
  enforced: `interactive` requires `topic`; `survey` requires `topic` or `task`.
- A **component** card has no independent lifecycle: it lives and syncs with its
  host and is not archived alone. Decide from the card, not the directory name.
- `template_sha256` pins the semantics an instance received. Overwriting a
  same-version template makes old instances report template drift, as intended.

## 6. Parts and paragraph anchors

`parts` splits the body into `abstract`, `body`, `goal`, `progress`, `conclusions`,
`survey`, `materials`, `participants`, `view-definition`, `view-outputs`, and
`archive`. Each part points at a page or a section inside a page.

- Write with `sa session write-body <session> --file <md> --body-part <part>`;
  the default is `body`.
- Declare position with an anchor such as `## Goal {#goal}`. The heading may change;
  the anchor may not. A missing anchor is a `sa session check` warning, not a hard
  failure.
- Conditional write: `--expect-revision <rev>`. If the page moved on, the write is
  rejected with `revision_conflict` instead of overwriting.

## 7. Network

Every entity may have one network (`files/network.json`, `arca.network/1`).

```text
node types: source | material | structured | session | dispute | gap
edge types: basis (conclusion -> support) | contradiction
```

- A node is `{node_id, type, label, props, refs, created_at}`; each `refs[]` item is
  `{kind, value, note?}`. A file reference uses `refs.kind=file` plus `sha256`.
- A conclusion needs a support closure. Archiving walks `basis` downward; missing
  support becomes a `gap` node or an open edge.
- `retract --node` marks a node withdrawn without deleting it; slices exclude it.
- `trace --node` walks `basis` upward; `lint` reports structural errors and open
  contradictions. `fork --from <source>` copies a mini-network with provenance.

## 8. Archive and publication

"Publishing" means writing an **immutable slice** `files/archive/vN.json`
(`arca.archive/1`).

```json
{
  "schema": "arca.archive/1",
  "session_id": "ses-20261130-demo-topic",
  "version": "v1",
  "note": "First release",
  "template": {"id": "stp-topic", "version": "1", "sha256": "fa96..."},
  "selection": {
    "parts": null,
    "node_count": 1,
    "edge_count": 0,
    "closure_node_ids": [],
    "node_ids": null
  },
  "nodes": ["...node snapshots..."],
  "edges": [],
  "snapshot_id": "snap_7c1b00caedc4d92e",
  "snapshot_semantic_hash": "87d2903c..."
}
```

- A slice is immutable: `vN` never changes; a new version is `vN+1`.
- `selection` records coverage: `parts: null` = full archive;
  `parts: ["conclusions"]` = partial; `node_ids` selects nodes. A partial archive
  does not advance the lifecycle.
- `archive.current` points at the usable version; `sa session versions` shows the
  chain.
- `versions --revert vN` is append-style: it writes a new version copied from the
  old one and reuses its snapshot receipt. No historical byte changes.
- Archiving declares a slice usable; external delivery still needs `sa pack`.

## 9. Citations and aliases

- **Cross-level citation**: `sa section|chapter|book cite` or
  `cite-add --cite <kind>:<id>[:<project_id>]`. Direction is strictly downward
  (book → chapter → section → session) and is written to the current `cites[]`.
- **Peer citation**: `sa session cite <target> --from <source> --version vN` copies
  the source slice in; `forked_from` records where that version came from.
- **Aliases**: old IDs are registered in `files/legacy-aliases.json`
  (`sa.legacy-alias/1`). Look up `domain` plus `legacy_id` to get `new_ref`;
  resolve only through the table, never from a directory name.
- Citations decouple both sides: a new version on the cited side changes no byte on
  the citing side.

## 10. Lifecycle

Projects and sessions share `active`, `suspended` (via `sa session suspend --note`),
and `archived` (a full archive sets `archived_at`). Resuming only clears the
pointer; history is never deleted. A partial archive does not change the lifecycle.

## 11. Write-path discipline

- Use the CLI for every write: create, write, attach, link, archive, cite, suspend,
  and resume all have commands. If a change has no command, do not hand-edit JSON.
- One action at a time: `new` → `network init` → write body → nodes and edges →
  `archive`.
- Validation is layered: `session check`, `project check`, `network lint`, `lint`
  (stock projects). Machine checks do not replace professional review.
