# 14 · Product Components

[中文](../14-产品组件与资产.md) | English

This file defines the four asset classes (specifications / skills / templates / code), their authority relations, and their packaged form. The goal is to keep agent methods, normative knowledge, skeletons, and current research facts distinct.

## Four assets, three libraries

| Asset | Question | Form |
|---|---|---|
| `docs/` | Why and where is the boundary? | Markdown authority |
| `skills/` | How should an agent run this kind of task? | `SKILL.md` + `topics/` + `skill-index.json`, injected by forge |
| `templates/` | What skeleton and parts does a new entity start with? | `arca.session-template/1` JSON, registry-based |
| `src/study_arca/` | How to validate, record, render, execute deterministically? | Python package + `sa` CLI |

```text
arca (semantics: session / network / archive / template / migrate)
  └── wiki (carrier: Space / Page / File / Relation / CAS snapshot chain / GC)
        └── forge (form: packaging / injection / CLI hints / MCP)
```

- `study_arca` must not import `arca_forge` (architecture guard). Install-time commands reach forge through the `af` process/protocol surface.
- `study_arca` may depend on `arca_wiki`; carrier details stay behind `_substrate`.
- Product commands are written as `sa` (long name `study-arca`); `python -m study_arca` is equivalent, and `scripts/sa.py` is deprecated.

## Packaged resources (since P5.1)

```text
src/study_arca/resources/
├── docs/          # 47 Markdown files (including en/, legacy/, presentation/)
├── templates/     # 78 files: builtin 10, archive 7, project/program/output/report/ppt/…
└── skills/        # 19 files, 7 business skills
```

- Read through `importlib.resources` (`study_arca.resources_io`), never through the current directory; the wheel contains only `src/study_arca`.
- Repo-root `docs/`, `templates/`, `.agents/` copies were removed in P5.3; `resources/` is the single source.
- `sa doctor` reconciles resource counts (templates 78, docs 47, skills 19, total 144).
- After changing resources, re-check `sa docs export`, `sa doctor`, and `tests/test_resources.py`.

### Install-time commands

```powershell
sa docs export <dest>                 # --lang en exports the English set only
sa agent init --target <workspace>    # inject bundled agent skills
sa skill inject <name> --from study_arca --target <workspace>
```

Export is all-or-nothing on conflicts (`--force` to overwrite). `sa agent init` injects `presentation-design`, `research-cycle`, `workspace-system`; a second run skips by `content_sha256` (idempotent).

## Skills: semantic norm carriers

Skills carry the recommend-style conventions that schemas cannot formalise (the schema=form / skill=semantics split).

- Business skills: `interactive-writing`, `survey-log`, `material-mount`, `minutes-thread`, `research-cycle`, `presentation-design`, `workspace-system`.
- `content_sha256` covers the topic tree and index manifest; `af skill verify <name>` detects drift.
- `af skill list --from study_arca` lists 7 business skills; forge (2) and wiki (1) list their own.
- Skills never copy the full specifications and are never evidence.

## Templates: data skeletons, registry-based

| Prefix | Role | Use |
|---|---|---|
| `stp-` | entry | compositional entry for topic / task |
| `vtl-` | entry | entry template for view sessions (`view-`), declaring `view-definition` / `view-outputs` |
| `tst-` / `ftl-` | feature | task three-part, interactive, survey, material |
| `cmp-` | component | materials library and other component sessions |
| `stl-` / `ntl-` | legacy | retired or mechanism-only templates |

- Composition = one entry template + `features[]` expansion, not inheritance; the instantiated card records the expanded `features`.
- Registries exist at arca level (`<arca>/templates/`) and project level (`.templates/`). Unregistered references fail hard.
- Cards pin `template_id` + `version` + `template_sha256`; overriding the same version can drift semantics and is detected by `content_drift`.
- Templates are thin: skeleton pages plus skill hooks. Skills are thick.

## Specifications: `docs/` authority

- Start from [00](00-getting-started.md) and the [documentation center](README.md); the authority table there decides conflicts.
- Directory contract: [02](02-project-layout.md); identity, work orders, dialects: [15](15-workspaces-and-programs.md).
- Research records: [09](09-research-loop.md); review/design: [16](16-synthesis-and-output.md).
- Delivery and presentation: [07](07-delivery-and-ppt.md), [18](18-report-orchestration.md), [11](11-ppt-design.md).
- Chinese is the canonical text; `en/` is a companion translation. `AGENTS.md`, the [agent work protocol](../10-代理工作协议.md), and skills are Chinese-only and agent-facing.

## Code: deterministic capability

Key modules: `arca.py` / `project.py` (container, Space, Project), `refs.py` (ID/path resolution), `session/`, `entity/`, `narrative/`, `network/`, `templates/`, `migrate/`, `views.py`, `reporting.py` / `report_outputs.py` / `output_registry.py`, `deck.py` / `preview.py`, `install.py`, plus legacy `program.py` / `workspace.py` / `pack.py` / `dialect.py`.

Optional extras: `docx` (python-docx, pillow), `pptx` (python-pptx, pillow), `preview` (both plus pywin32 on Windows). They match `pyproject.toml` and `install.EXTRAS`.

## Composition

1. Install and run `sa doctor`.
2. `sa arca init` → `sa space create` → `sa project new`.
3. Register templates at arca or project level.
4. `sa session new`, `sa session attach`, `sa session write-body`.
5. `sa network init`, then `sa network add-node` / `link`; `sa session check`.
6. `sa session archive`; `sa session cite` / `fork` for reuse.
7. `sa report` / `sa deck` / `sa output` for presentation; `sa pack` only on request.

## Change responsibilities

| Change | Location | Check |
|---|---|---|
| Task routing / handoff | `resources/skills/<name>/` | corresponding `docs/` |
| Principles / fields / quality | `resources/docs/` | skills, templates, CLI |
| Entity skeleton / anchors | `resources/templates/` | session/entity tests, `docs/02` |
| Validation / state / render | `src/study_arca/` | CLI help, tests, specs |
| Install / export / inject | `install.py` | `pyproject.toml` extras, `sa doctor` |

## Prohibitions

Do not turn skills into a project template library, copy full specs into skills, treat placeholders as evidence, write project data into templates, import forge in the business layer, bypass `resources_io`, or commit arca data into product Git history.
