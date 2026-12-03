# 15 · Identity, Work Orders, and Dialects

[中文](../15-工作区身份工单与方言.md) | English

> This file defines the four-level identity **arca → Space → Project → session**, how task sessions absorb local work orders, material/reference boundaries, and the three-level dialect contract.
>
> The v0 `Program / Workspace / project.json / work-orders/` physical form is retired: Program becomes a derived Space membership, and Workspace is replaced by Project. See the mapping in §“Compatibility”.

## Four levels

| Level | Physical form | Identity file | Machine reading |
|---|---|---|---|
| arca | root directory | `arca.json` (`sa.arca/1`) | `arca_id` + `members[]` |
| Space | bookshelf | `.wiki/space.json` + root page | Space identity + Project list |
| Project | Page subtree | `record.json` (`sa.project/1`) | `project_id` / `space_id` / `root_page_id` / `lifecycle` |
| session | Page subtree | `files/session.json` (`arca.session/1`) | `session_id` / `template_id` / `parts` / `archive` |

Identity comes from records, not directory names. Discovery uses an explicit argument or the nearest ancestor `arca.json` / Space / `record.json`. There is no fifth container level.

## arca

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
sa arca init <dir> --name example
```

arca is created explicitly and only lists members. `--force` allows initialising a non-empty directory without changing `arca_id`. arca stores no facts, work orders, outputs, or version copies.

## Space

```powershell
sa space create <arca> --name research
sa project index <arca>/research
```

The Space root page is its index. Short names are unique inside an arca. One Space is one carrier unit (`.wiki/space.json`) and does not nest another Space. `sa project view --space <space>` gives a read-only Space-level summary.

## Project

```json
{
  "schema": "sa.project/1",
  "project_id": "p-20261202-fungicide",
  "name": "…",
  "space_id": "space_research",
  "root_page_id": "page_…",
  "created_at": "…",
  "legacy": false,
  "legacy_status": null,
  "lifecycle": "active"
}
```

```powershell
sa project new <space> --title "…" --slug fungicide
sa project list|view|check|coverage ...
```

`lifecycle` is `active | suspended | archived`; there is no delivered/closed research state. `legacy_status` carries a migrated v0 status separately.

## Work orders become task sessions

`sa.work-order/1` is no longer created as an independent object; the task lineage session (`task-`) absorbs it.

| v0 work order | New location |
|---|---|
| `id` / `title` | `session_id` / card `title` |
| `goal` / `scope` / `non_goals` | `goal` normalised part; scope written in prose |
| `status` | lifecycle three states (`done` ≈ archived) |
| `acceptance` | `conclusions` part / archive declaration |
| `references` | `cites` or network `basis` edges / source node `props.relation` |
| `owner_workspace` | the containing Project |
| `created` | card `created_at` |

```powershell
sa session new <project> --template stp-task-survey-material --title "…" --slug mechanism-survey
sa session new <project> --template tst-task --title "…" --slug baseline-freeze
sa session check <session>
```

Dependencies are not a gate state machine: add a `gap` node, link it with `basis`, `suspend` the task with a note, and let `check` remind when the dependency archives. Legacy projects may keep using `sa work`; new work should not create work-order files.

## Materials and references

- Material: `sa session attach <session> <path> [--as name]` writes bytes into `files/`, returns sha256 / FileId, and registers them in `manifest.json`.
- Reference: `sa session cite <target> --from <source> --version vN` cites an archive slice and forks nodes into your own network; source annotations are preserved.
- Network coordinates: `refs` point to page / session / section / chapter / book / file / url; sources must resolve, not hide in free-form props.
- Legacy `brief/provided/`, `references/index.json`, `sa input add`, and `sa ref` remain for existing projects.

## Dialects

| Level | Location | Git |
|---|---|---|
| Core | product source and builtin templates | tracked and released |
| User dialect | user-level `dialect/` | untracked, not released |
| Project dialect | `<project>/dialect/` or `.templates/` overrides | tracked with the project |

Priority: Core hard constraints > Project dialect > User dialect > Core defaults.

```powershell
sa dialect init|status|import|promote ...
```

User dialect that affects formal content must be materialised at project level. `core` promotion only exports a hashed proposal; it never edits the product automatically. The current implementation manages, isolates, imports, and proposes dialects; **runtime loading and multi-dialect conflict resolution are not implemented**.

## Compatibility

| v0 | v1 |
|---|---|
| `work-root` / program root | arca (`sa arca init`) |
| work directories under a program | Space (`sa space create`) |
| `nodes/p-*` workspace | Project (`sa project new`) |
| `project.json` (`sa.workspace/1`) | `record.json` (`sa.project/1`) |
| `work-orders/wo-NNNN.json` | `task-` session |
| `references/index.json` | `cites` / network `basis` / fork |
| `brief/provided/` | `files/` + `manifest.json` |

Deprecated entries are split in two. `sa new` forwards with a warning to `sa project new` (removed in 1.1). `program init/attach/set-distribution/clone/bundle`, `report archive`, `report archive --verify`, and `render pptx` fail immediately with an explanation; they never silently forward.

## Minimal start

```powershell
sa arca init my-arca --name example
sa space create my-arca --name research
sa project new my-arca/research --title "Demo" --slug demo
sa template register my-arca --file src/study_arca/resources/templates/builtin/stp-topic.1.json
sa session new <project> --template stp-topic --title "First topic" --slug first-topic
sa session attach <session> ./material.pdf
sa network init <session>
sa session check <session>
sa session archive <session> --part conclusions --note "conclusion slice"
```

`sa project view <project>` should then show the business session; component sessions (materials library) stay invisible to business views and coverage matrices.
