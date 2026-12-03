# 09 · Research Loop

[中文](../09-专业调研循环.md) | English

## Work domains

`scope → collect → analyze → discuss → present`

The domains may run concurrently. Discussion can trigger more collection, re-analysis, scope changes, or presentation revisions.

## New-system bridge (P6.1)

New projects use **topic / task sessions + reasoning network + archive slices** instead of `research/cycle.json`:

| Domain | New location | Legacy record |
|---|---|---|
| scope | topic session `goal` part / task abstract | `agreement` |
| collect | `source` / `material` nodes + `files/` materials + `survey` part | `artifact` / `round` |
| analyze | `structured` nodes (claim / fact), `dispute` nodes, `conclusions` part | `question` / `answer` |
| discuss | child `ses-` sessions (`{#participants}`), `contradiction` edges | `discussion` / `action` |
| present | view session or `sa report` / `sa deck` | `presentation` |

There is no closure criterion in the new model: sufficiency becomes the semantics of an archive slice, and unresolved items stay as `gap` nodes. The record fields below remain authoritative for v0 projects and migration interpretation; a full domain rewrite belongs to P6.2.

## Records

For v0 projects, `research/cycle.json` is the append-oriented source for agreements, questions, rounds, evidence actions, discussion feedback, follow-ups, and presentation bindings.

## Inputs

For v0 projects, user-provided materials enter through `brief/inbox/` or an explicit path, then are registered by `sa input add` into `brief/provided/` with role, authority, verification state, and hash.

In the new model, `sa session attach` writes bytes into `files/` and registers sha256 in `manifest.json`.

## Freezing

Research artifacts and Research IR snapshots have stable IDs and hashes. Formal outputs consume frozen snapshots or archive slices, not mutable chat state.

## Quality

A round requires explicit unknowns, traceable claims, conflict handling, and a clear boundary between evidence and inference.
