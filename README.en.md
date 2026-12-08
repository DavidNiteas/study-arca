# Study Arca

Study Arca is a research information engineering CLI. It turns questions, sources,
evidence, conclusions, discussion, and deliverables into addressable, citable,
verifiable records. Reports and presentations are derived from the same records.

- Python 3.11+.
- Not published on PyPI; install from the Git source.
- One arca root contains Spaces; a Space contains Projects; a Project contains
  sessions. Every object is a Markdown page plus a machine-readable card.

## Install

```powershell
python -m pip install "study-arca[docx,pptx,preview] @ git+https://github.com/DavidNiteas/study-arca.git"
```

Core only:

```powershell
python -m pip install "study-arca @ git+https://github.com/DavidNiteas/study-arca.git"
```

Installed as `sa` and `study-arca`; a source checkout can use `python -m study_arca`.

## Check

```powershell
sa doctor
sa selftest
```

`doctor` covers Python, dependencies, console entries, packaged resources, optional
extras, and skill drift. `selftest` runs the built-in regression suite.

## Minimal example

```powershell
sa arca init .\demo-arca --name demo-arca
sa space create .\demo-arca --name research
sa project new .\demo-arca\research --title "Demo research" --slug demo-project
sa session new .\demo-arca\research\p-<YYYYMMDD>-demo-project `
  --template stp-topic --title "Demo topic" --slug demo-topic
sa network init <session>
sa network add-node <session> --type structured --label "core takeaway (demo)"
sa session write-body <session> --file body.md --body-part body
sa session archive <session> --note "first release"
```

Register templates once before instantiation; the getting started guide covers the
full chain, including registration, material mounting, and archiving.

## Documentation

| Document | What it covers |
|---|---|
| [src/study_arca/resources/docs/en/README.md](src/study_arca/resources/docs/en/README.md) | documentation index and reading paths |
| [src/study_arca/resources/docs/en/00-getting-started.md](src/study_arca/resources/docs/en/00-getting-started.md) | install, health check, first project and session |
| [src/study_arca/resources/docs/en/01-concepts.md](src/study_arca/resources/docs/en/01-concepts.md) | containers, entities, templates, networks, archives |
| [src/study_arca/resources/docs/en/02-project-layout.md](src/study_arca/resources/docs/en/02-project-layout.md) | on-disk layout, `files/` tiers, template skeletons |
| [src/study_arca/resources/docs/en/03-workflow.md](src/study_arca/resources/docs/en/03-workflow.md) | five work domains and the full command surface |
| [src/study_arca/resources/docs/en/04-migration.md](src/study_arca/resources/docs/en/04-migration.md) | importing an old-format source workspace |
| [src/study_arca/resources/docs/en/05-blob-transport.md](src/study_arca/resources/docs/en/05-blob-transport.md) | blob transport modes, `sa blob switch`, platform prerequisites, diagnostics |

MIT licensed.
