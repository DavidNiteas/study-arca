# 04 · Research Workflow

[中文](../04-工作流.md) | English

The business contract is [09](09-research-loop.md); the agent entry is [10](../10-代理工作协议.md); layout is authoritative in [02](02-project-layout.md). This file is the **operational view**: which primitive to use and where each part lives.

New-system steps map onto sessions and the reasoning network; v0 `research/cycle.json`, `claims.json` and `sa source` only apply to legacy projects.

## 1. Scope

Keep the principal's own words, then define purpose, audience, questions, boundaries, as-of date and acceptance. Create a topic session (`ses-`) with the agreement in its body and the approval words frozen as a material on the same page (`sa session attach`). Unapproved scope changes stay as drafts or a new topic and do not start a formal round.

## 2. Collect

Create one task session per round (`task-`, `stp-task-survey-material`). Write coverage and search paths in `{#survey}`; register each source as a `source` node (grade, locator, publisher, retrieved_at); attach material bytes into `files/` and reference the sha256 from the network. Keep contrary sources and conflicts.

## 3. Analyze

Check independence, time and statistical definitions; run counter-evidence and recomputation. Put conclusions in `{#conclusions}` and `structured` nodes (claim/fact); conflicts as `dispute` nodes + `contradiction` edges; support relations as `basis` edges (conclusion → basis, reverse DAG). Answers may be sufficient, partial or insufficient; limitations belong in the conclusions part.

## 4. Discuss and route back

Discussions use child topic sessions (`--parent`, `{#participants}`) or the task's `{#progress}`. Cite concrete material hashes or archive versions; discussion is not a source. Dispositions: collect more, re-analyze, revise scope, present, or no change (with a reason). Scope changes go back to the principal; old archives keep binding the old agreement. Follow-ups become child sessions and record outcomes in `progress`.

## 5. Present

Select a checked archive version (or frozen snapshot) and follow [07](07-delivery-and-ppt.md) / [11](11-ppt-design.md): freeze content → design intent → layout → render → actually read the image → revise by element → re-render → re-read. Content problems return to analysis; visual defects close inside presentation.

## 6. Close and hand over

When every question has an answer degree and limitations, discussions have dispositions, follow-ups have outcomes or explicit deferral, and unresolved items are `gap` nodes, publish an archive slice with `sa session archive` (full or `--part conclusions`). Closing is neither publishing nor proof. Hand over session IDs, archive versions, open gaps and capability limits; the next round cites a specific version.

## 7. Legacy

Projects with `project.json.workflow=sa.research/1` keep using the `research/cycle.json` event chain (`sa cycle init|capture|apply|status|lint`): an agreement needs a frozen approval before a formal round, discussion/action/outcome/answer append in order, and `round_close` requires a fresh answer for every question. Fields and closing rules are in [09](09-research-loop.md) §10.
