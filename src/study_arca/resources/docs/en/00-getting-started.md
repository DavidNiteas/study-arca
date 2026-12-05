# 00 · Getting Started

[中文](../00-使用指南.md) | English

This guide is the first entry point for Study Arca users. It explains the system shape, common commands, and where detailed authority lives.

## System model

```text
arca (root container, created explicitly)
  └─ Space (bookshelf, root page is the index)
       └─ Project (Page subtree + record.json)
            ├─ ses-*   topic session (discuss)
            ├─ task-*  task session (do; goal/progress/conclusions)
            ├─ view-*  view session (present)
            ├─ files/  material bytes + manifest (sha256)
            └─ network reasoning network (basis / contradiction / fork)
```

arca only lists members; Space is the bookshelf; Project owns facts, materials, conclusions, and delivery. A session is the business atom: abstract + body + optional archive. An archive slice is a delivery declaration, not project closure.

## Two ways of working

| Purpose | Main lineages | Authority |
|---|---|---|
| Investigate external questions | topic + task sessions, survey skill | [09](09-research-loop.md), [03](03-evidence-and-traceability.md) |
| Review, design, align, adapt output | topic + task + view sessions | [16](16-synthesis-and-output.md), [17](17-collaboration-roles.md) |

Identity is no longer a `workspace_type`: differences come from templates and feature tags. Layout: [02](02-project-layout.md); identity and work-order mapping: [15](15-workspaces-and-programs.md).

## First use

```powershell
# not distributed via PyPI: install from the Git source (extras as needed)
python -m pip install "study-arca[docx,pptx,preview] @ git+https://github.com/DavidNiteas/study-arca.git"
# or install the CLI in isolation without touching the current environment
pipx install "study-arca[preview] @ git+https://github.com/DavidNiteas/study-arca.git"
sa doctor                                               # Python / deps / entry / resources / skill drift

sa arca init my-arca --name my-research
sa space create my-arca --name research
sa project new my-arca/research --title "Market scan" --slug market-scan

sa template register my-arca --file src/study_arca/resources/templates/builtin/stp-topic.1.json
sa session new <project> --template stp-topic --title "First question" --slug first-question
sa session attach <session> ./materials/brief.pdf
sa session write-body <session> --file draft.md
sa network init <session>
sa session check <session>
```

`sa` and `study-arca` are the same entry; `python -m study_arca` is equivalent. After install, run `sa doctor` first: no FAIL means the core is ready; missing extras only warn for their formats. `study-arca` depends on the sibling distributions `study-arca-forge` / `study-arca-wiki`, which must be resolvable from the same channel (or already installed) when installing from source. `sa docs export`, `sa agent init`, and `sa skill inject` handle documentation export and skill injection. Archive with `sa session archive --part conclusions`; cite with `sa session cite --version vN`.

## Reports and presentations

```powershell
sa report init|validate|document|build|register|status <project> …
sa deck validate|build|preview <project> …
sa output lint <project>
```

The seed → plan → document → render → review → registry chain is defined in [18](18-report-orchestration.md); presentation semantics and the view lineage are in [07](07-delivery-and-ppt.md).

## Release lifecycle

| Location/action | Purpose |
|---|---|
| `files/archive/vN.json` | Immutable, citable archive slice |
| `publish/vX.Y/` + `publish/release/` | Legacy project release directories |
| `sa pack` | Explicit external delivery archive only |
| three wheels + skills (`build.py release`) | Product release, separate from project release |

`sa report archive` is retired. Generating, packaging, releasing, and history cleanup are separate authorized actions.

## Recommended reading

- Container and layout: [02](02-project-layout.md), [15](15-workspaces-and-programs.md)
- Research: [09](09-research-loop.md), [03](03-evidence-and-traceability.md)
- Review/design: [16](16-synthesis-and-output.md), [17](17-collaboration-roles.md)
- Reports/PPT: [18](18-report-orchestration.md), [11](11-ppt-design.md), [07](07-delivery-and-ppt.md)
