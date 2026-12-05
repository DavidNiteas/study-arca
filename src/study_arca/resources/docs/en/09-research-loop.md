# 09 · Research Loop

[中文](../09-专业调研循环.md) | English

This document is the authoritative contract for research work: the five domains, where evidence and conclusions live in the v1 system (arca → Space → Project → session tree → reasoning network → archive slice), and what counts as a finished round. Layout and naming are authoritative in [02](02-project-layout.md); evidence grading in [03](03-evidence-and-traceability.md); argument quality in [13](13-analysis-and-argument.md); agent handover in [10](../10-代理工作协议.md).

The v0 record contract (`sa.research/1`, `research/cycle.json`) is kept only for legacy projects and migration interpretation (§10). New projects do not create `cycle.json`.

## 1. Five domains

| Domain | Question | v1 carrier | Minimum record |
|---|---|---|---|
| scope | why, what to answer, boundaries and acceptance | topic session (`ses-`) or task `goal` part | agreement prose + frozen approval material (sha256) |
| collect | which materials answer it, what is missing | task session (`task-`) + `survey` part + network nodes | `source` / `material` nodes + file bytes and hashes |
| analyze | what the evidence supports, conditions and conflicts | `conclusions` part + network | `structured` (claim/fact), `dispute`, `contradiction` |
| discuss | which judgments hold, what to collect next | child `ses-` session (`{#participants}`) or `progress` | feedback, material versions, dispositions, follow-up sessions |
| present | how to convey checked content accurately | view session (`view-`) or report chain | frozen source (archive slice/snapshot) + real visual review |

Domains are not a state machine. Different questions may be in different domains at once; a delivered version may be frozen while the next round still collects evidence. "Evidence is insufficient" is a valid interim answer.

## 2. Shape of one round in the session tree

```text
p-YYYYMMDD-slug/                     Project: Page subtree + record.json
├── ses-YYYYMMDD-agreement/          scope (talk): agreement + approval words
├── task-YYYYMMDD-round-1/           one round (do): goal/progress/conclusions/survey/materials
│   ├── ses-YYYYMMDD-discuss-1/      discussion (business child session, --parent)
│   └── task-YYYYMMDD-followup-1/    follow-up task (business child session)
└── task-YYYYMMDD-round-2/           next round (usually cites the previous archive version)
```

- **One round = one task session** (`task-`), combined entry template `stp-task-survey-material`.
- **A topic = a session** (`ses-`); a topic is not a part inside a session.
- **Business child sessions** are created with `sa session new <project> --parent <session>`: physical directory inside the parent, card `parent.mode=direct`, logically independent (`sa session list` shows them).
- **Component sessions** (`cmp-materials`) use `sa session add-component`; they inherit the host identity and are transparent in business views.

Part contract (a tag implies a part; content may be empty, missing markers are violations):

| part | anchor | answers |
|---|---|---|
| `goal` | `{#goal}` | what this round answers, scope/non-goals, closing conditions |
| `progress` | `{#progress}` | how work advanced, dispositions, decisions |
| `conclusions` | `{#conclusions}` | conclusions, answer degree, limitations, hand-off |
| `survey` | `{#survey}` | search paths, source grade/locator, coverage and gaps |
| `materials` | `{#materials}` | material index (file, sha256, role) |
| `participants` | `{#participants}` | interaction participants |

`abstract` / `body` / `archive` have no anchor: abstract is the human entry, body is free prose, archive is the delivery declaration (§4).

## 3. Reasoning network

The network is a single `files/network.json`, explicitly created (`sa network init`):

| Node type | Research meaning | Conventional `props` |
|---|---|---|
| `source` | source envelope | `evidence_grade` (E1–E4), `locator`, `publisher`, `retrieved_at`, `part` |
| `material` | material bytes (`refs` → file + sha256) | `part`, `as_of`, `role` |
| `structured` | conclusions/facts | `kind` (`finding.claim` / `finding.fact`), `confidence`, `scope`, `status`, `as_of`, `part` |
| `dispute` | unresolved conflict | `resolution`, `rationale`, `part` |
| `gap` | missing piece (seed for a future session) | `part`, `question`, `blocks` |
| `session` | reference to another session | `relation`, `part` |

Edges are only `basis` (`from` = supported conclusion, `to` = basis; reverse DAG, no cycles) and `contradiction` (symmetric conflict, no self-loop).

v0 assertions map as follows: `c-####` → `structured` + `props.kind=finding.claim`; `f-####` → `structured` + `props.kind=finding.fact`; `x-####` → `dispute` + `contradiction`. `props` is a free-form area; the table above is a business convention, while `sa network lint` checks structure only.

**Native work should write edges**; `edges=0` in migration output is a registered degradation (D2), not the target shape.

## 4. Archive: when a round ends

```powershell
sa session archive <session>                       # full: vN + lifecycle=archived
sa session archive <session> --part conclusions    # partial: declares that part usable, lifecycle unchanged
sa session archive <session> --nodes n-c-01
sa session versions <session>                      # version chain; --revert vN appends
sa session cite <target> --from <source> --version v1 --node n-c-01
```

- An archive is an immutable **slice** at `files/archive/vN.json` with `snapshot_id`, `selection` (full/parts/nodes), semantic hash and nodes/edges.
- Archive ≠ publish ≠ close. A new round is a new task session that `cite`s a specific version of the previous one; history is never rewritten.
- Minimum for closing a round: every question has an answer degree with limitations; discussions have dispositions; follow-ups have outcomes or explicit deferral; unresolved items are `gap` nodes.
- `cite` reads the frozen slice (later source changes do not affect the citation); `network fork` reads the source's current network.

### 4.1 Reading three layers of state on takeover

The project card, session count, and latest round often give contradictory signals. Always read from the highest layer down, never infer from the number of sessions:

1. **Read the project card** (`record.json` `lifecycle` / `legacy_status`): is the project closed? `lifecycle=archived` + `legacy_status=delivered` means delivered.
2. **Read the latest round's `round_close`** (the `{#progress}` part of that round's `index.md`, or the `{vN}` archive): was the last round finished, and what unresolved items does it list?
3. **Then look at session state**: `sa project view` `by_lifecycle` often shows many `active` sessions — these are historical carriers, not a to-do list.

Real case: `p-20261020-ag-fungicide` has `lifecycle=archived` / `legacy_status=delivered` yet `active=61`; the latest round `task-20261101-cycle-round-r-user-pdf-cases-v1` already records `round_close rc-user-pdf-cases`. The project is closed and the 61 `active` sessions are historical; takeover means interpreting "done / unresolved" and waiting for the lead researcher's authorisation, not opening a round or choosing a loop exit on your own. See the agent handover protocol in [10](../10-代理工作协议.md).

## 5. Operating protocol

```powershell
sa doctor
sa agent init --target <workspace>
sa arca init my-arca --name example
sa space create my-arca --name research
sa project new my-arca/research --title "Research topic" --slug topic-1
sa template register my-arca --file <package>/resources/templates/builtin/stp-task-survey-material.1.json
sa session new <project> --template stp-topic --title "Scope" --slug agreement-v1
sa session attach <ses-agreement> brief/approval.md --as approval.md
sa session write-body <ses-agreement> --file agreement.md
sa session new <project> --template stp-task-survey-material --title "Round 1" --slug round-1
sa session attach <task-round-1> source.md --as source-note.md
sa network init <task-round-1>
sa network add-node <task-round-1> --type source --label "Source" --props-file props.json
sa network add-node <task-round-1> --type structured --label "Claim" --id n-c-01 --props '{"kind":"finding.claim"}'
sa network link <task-round-1> --rel basis --from-node n-c-01 --to-node <source-node>
sa session check <task-round-1>
sa session archive <task-round-1> --note "Round 1 delivery"
sa session new <project> --parent <task-round-1> --template stp-task-survey-material --title "Round 2" --slug round-2
sa network init <task-round-2>
sa session cite <task-round-2> --from <task-round-1> --version v1 --node n-c-01
```

All writes go through the CLI (`write-body` / `attach` / `add-node` / `link` / `archive`). Do not hand-edit cards, networks or slices. Templates must be registered before instantiation; combined entries also need their `tst-*` / `ftl-*` features registered (register all ten builtins per `templates/builtin/README.md`).

## 6. Scope, approval and change

v1 has no `agreement` record type. The agreement is the scope topic session's prose plus the frozen approval material (user's own words); machines do not verify identity, and silence is not approval. A scope change creates a new topic (or a new `goal`) that explicitly carries the change forward; old archive slices keep binding the old agreement.

## 7. Quality

Evidence grades and confidence follow [03](03-evidence-and-traceability.md): E4 is a lead only, conflicts are never averaged, and high/medium claims need E1 or two independent E2 sources. Key findings must follow [13](13-analysis-and-argument.md) — problem, design/controls, observations, inference bridge, support range — so the argument stands even with citation IDs removed. Discussion agreement is not evidence; machine checks and page counts do not replace evidence quality.

## 8. Concurrency, suspension and dependencies

Domains run in parallel. When a dependency is unmet, `sa session suspend <session> --note "waiting for X"` and record a `gap` node pointing at the dependency; `sa session resume` after the dependency is archived. Tracing `basis` backwards answers "what is still missing". Unresolved items stay explicit.

## 9. Migration (v0 → v1)

Mapping is authoritative in [02](02-project-layout.md) §6. Migration output often has `edges=0` (D2): evidence relations live in props and prose. This is an accepted degradation; add `basis`/`contradiction` edges later when traceability is needed. Legacy `cycle.json` explains history and is not current state.

## 10. v0 record contract (legacy only)

For `project.json.workflow=sa.research/1` projects, `research/cycle.json` is an append-only record file (`artifact / agreement / question / round / discussion / action / outcome / answer / round_close / presentation`), written only through `sa cycle init|capture|apply|status|lint`; materials are frozen under `research/artifacts/` with sha256. `approved` agreements need `approval {actor: "user", statement, artifact}`; `visual_review` requires a real viewed/preview record for passed/failed; `round_close` requires a fresh answer for every question and an `unresolved` list when work is partial. Research IR (`sa research-ir`) materialises sources/assertions; formal outputs consume frozen snapshots. See [18](18-report-orchestration.md) for output registration.
