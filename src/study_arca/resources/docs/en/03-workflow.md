# 03 · Workflow

This page describes the daily loop: five work domains, how to read the state of a
project you did not create, the full command surface, and the checks that close a
round.

## 1. The five domains

| Domain | Question | Main records | Usual commands |
|---|---|---|---|
| scoping | what are we answering, for whom, by when? | topic session, brief | `session new`, `write-body`, `attach` |
| survey | what is known, and where is it? | `{#survey}`, source nodes | `input add`, `source`, `network add-node` |
| analysis | what follows from the evidence? | `{#conclusions}`, structured/dispute nodes | `network link`, `network trace`, `research-ir` |
| discussion | who disagrees, and why? | child sessions, `{#participants}`, gap nodes | `session new --parent`, `network add-node` |
| presentation | what should this audience see? | view session, report, output registry | `vtl-view`, `report`, `deck` |

## 2. Before you write: read the current state

Read in this order; do not infer state from the number of sessions alone.

1. **Project record** — `record.json`: `legacy`, `legacy_status`, current lifecycle.
   Has the project been closed?
2. **Latest round** — the `{#progress}` of the most recent task session, or its
   latest slice. What was explicitly left open?
3. **Entity state** — `session list`, `project view`, `project coverage`. Many
   `active` sessions are historical carriers, not a to-do list.

```powershell
sa project list <space>
sa project view <project>        # managed write: refreshes the project root page
sa session list <project>
sa session show <session>
sa session versions <session>
sa network show <session>
sa network lint <session>
sa network trace <session> --node <node>
sa project coverage <project>
```

`session show` returns the card, part locations, archive versions, lifecycle, and
drift warnings. `network show` returns counts by node type and edge relation;
`network lint` separates structural errors from open contradictions.

## 3. Scoping

Create a topic session and write purpose, reader, question, scope, cut-off date, and
acceptance criteria into the body. If the owner stated a decision verbatim, freeze
it as attached material instead of paraphrasing.

```powershell
sa session new <project> --template stp-topic --title "Demo question" --slug demo-question
sa session attach <session> .\demo-brief.md --as demo-brief.md
sa session write-body <session> --file .\body.md --body-part body
```

An unapproved draft does not start a formal round. The owner keeps the goal and the
final decision; restate your understanding before asking high-impact questions.

## 4. Survey

Survey work produces a `{#survey}` paragraph, source nodes, and attached bytes.

```powershell
sa input add <project> --file .\demo-input.md --role context --authority contextual
sa source <project> --title "Demo source" --locator "https://example.invalid/demo" --grade E2
sa network add-node <session> --type source --label "Demo source" --props-file .\props.json
sa session attach <session> .\demo-source.pdf --as demo-source.pdf
```

- `input add` registers owner material. `--role` ∈ `constraint|context|evidence|
  hypothesis|work_record`; `--authority` ∈ `binding|contextual|first_person`;
  `--verification` ∈ `document_supported|externally_verified|self_reported|unknown`.
- `source` creates a source envelope. `--grade` is `E1`–`E4`; `--batch` accepts a
  JSON array or `{"sources": [...]}`.
- The path is fixed: capture → bytes with sha256 → survey paragraph → source node →
  `basis` edge. Skipping a step leaves a conclusion without a support closure.

## 5. Analysis

Conclusions go into `{#conclusions}` and `structured` nodes; conflicts become
`dispute` nodes plus `contradiction` edges; support becomes `basis` edges from
conclusion to evidence.

```powershell
sa network add-node <session> --type structured --label "Demo conclusion" --id n-demo-conclusion
sa network add-node <session> --type dispute --label "Demo conflict" --id n-demo-conflict
sa network link <session> --rel basis --from-node n-demo-conclusion --to-node n-demo-source
sa network link <session> --rel contradiction --from-node n-demo-conflict --to-node n-demo-conclusion
sa network trace <session> --node n-demo-conclusion
```

- `trace` walks the support chain; a missing link is a real gap.
- `retract` withdraws a node without deleting it; slices exclude it.
- `sa research-ir build|validate|snapshot <project>` creates and freezes the
  structured reasoning intermediate; `--check-sources` also verifies hashes.
- Quality still depends on evidence grade, consistent definitions, counter-evidence,
  recomputation, and explicit argument bridges; machine checks do not cover those.

## 6. Discussion

A discussion is a child session. Keep the roster in `{#participants}`, one utterance
per entry, and do not merge two speakers. A position that did not converge stays in
the body; the tension becomes a `dispute` or `gap` node.

```powershell
sa session new <project> --parent <topic-session> --template stp-topic-interactive `
  --title "Demo discussion" --slug demo-discussion
sa network add-node <topic-session> --type gap --label "Demo open gap"
```

A section is a narrative holder, not a "minutes tag": create one when several
sessions must be read together, then cite them with `cite-add`. Do not add a feature
tag to a section.

## 7. Presentation

A view is a re-composition for a specific audience. State the goal, audience,
one-sentence message, must-see points, and what is deliberately not disclosed.

```powershell
sa session new <project> --template vtl-view --title "Demo view" --slug demo-view
sa network init <view>
sa session cite <view> --from <analysis-session> --version v1
sa session write-body <view> --file .\view-definition.md --body-part view-definition
sa session write-body <view> --file .\view-outputs.md --body-part view-outputs
sa session archive <view> --note "Demo release"
```

Rendering paths are covered in the command table below. Freeze content before design;
fix content in analysis and visual problems in presentation. Always look at the
rendered pages; measurements do not replace reading the images.

## 8. Command surface by purpose

All 34 subcommands, grouped. A group is a working area, not a permission boundary.

| Group | Commands | Use |
|---|---|---|
| containers | `arca init`; `space create` | root container and shelf |
| projects | `project new/list/index/view/check/coverage/reconcile` | create, list, refresh, inspect, reconcile |
| templates | `template register/list` | register and list session templates |
| deprecated | `new` | forwards to `project new`; do not use in new scripts |
| sessions | `session new/add-component/list/show/archive/versions/cite/suspend/resume/check/attach/write-body` | business session lifecycle |
| narrative | `section`, `chapter`, `book` | same lifecycle plus `cite-add` / `cite-remove` |
| networks | `network init/add-node/link/retract/show/lint/trace/fork` | reasoning network |
| inputs | `input add`; `source` | owner material and source envelopes |
| cross-refs | `ref add/check/verify` | cross-workspace references and copies |
| checks | `lint`; `status` | evidence checks and project counts |
| loop | `cycle init/capture/apply/status/lint` | research cycle for stock projects |
| synthesis | `synthesis init/validate/status/apply/snapshot/alignment/decision/build` | review, design, alignment, baseline |
| IR | `research-ir build/validate/snapshot` | structured reasoning intermediate |
| render | `render build/html/docx/pptx` | document model and render paths |
| reports | `report init/validate/document/build/register/status` | report orchestration |
| outputs | `output init/apply/status/lint` | output registry |
| decks | `deck convert/validate/build/preview` | plans, layouts, PPTX, preview |
| DOCX/HTML | `document`, `experience` (convert/validate/build) | format-specific flows |
| packing | `pack` | explicit zip of one version into `publish/packed/` |
| operations | `doctor`; `selftest`; `agent init`; `skill inject`; `docs export` | health, skills, docs |
| local | `dialect init/status/import/promote` | local vocabulary |
| Program | `program` | stock Program index; most subactions are retired |
| work items | `work new/list/status` | project-local work items in stock projects |
| import | `migrate verify/fold/repair-aliases` | post-import checks |

## 9. A complete small round

```powershell
sa session new <project> --template stp-task-survey-material --title "Demo round" --slug demo-round
sa network init <round>
sa session attach <round> .\demo-source.pdf --as demo-source.pdf
sa network add-node <round> --type source --label "Demo source" --props-file .\props.json
sa network add-node <round> --type structured --label "Demo finding" --id n-demo-finding
sa network link <round> --rel basis --from-node n-demo-finding --to-node n-demo-source
sa session write-body <round> --file .\conclusions.md --body-part conclusions
sa session check <round>
sa session archive <round> --part conclusions --note "Demo partial release"
```

`--part conclusions` publishes only that slice. The session stays active and the
slice is immediately citable with `--version v1`.

## 10. Checks and completion

```powershell
sa session check <session>     # card, hashes, parts, cites, network, template drift, archive chain
sa network lint <session>      # structural errors; open contradictions are reported
sa project check <project>     # project-level check
sa project reconcile <project> # page-baseline drift; add --apply to endorse current pages
sa lint <project>              # stock projects only
```

A check pass is a machine statement. It does not prove the evidence is strong, the
definitions are consistent, or the argument is sound.

## 11. Delivery boundaries

- Archive ≠ publish ≠ package. `session archive` declares a slice usable;
  `publish/` holds external deliverables; `sa pack` creates a zip only when the
  owner asks.
- Do not send, push, or package automatically; remote sync is an explicit decision.
- Keep generated outputs bound to a frozen snapshot or archive version.
