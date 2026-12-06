# 00 · Getting started

This page goes from install to a published session in one pass. Commands can be
copied as written. Example names use a `demo-` prefix and are fictional.

## 1. Requirements

- Python **3.11 or newer**.
- A terminal. Examples use PowerShell; on bash, replace backticks with `\` and use
  forward slashes.
- Optional rendering extras: `docx` for Word, `pptx` for native PowerPoint,
  `preview` for PowerPoint preview on Windows (adds `pywin32`). Core commands work
  without them; a missing extra only disables that output format.

## 2. Install from the Git source

Study Arca is not published on PyPI.

```powershell
python -m pip install "study-arca[docx,pptx,preview] @ git+https://github.com/DavidNiteas/study-arca.git"
```

Core only:

```powershell
python -m pip install "study-arca @ git+https://github.com/DavidNiteas/study-arca.git"
```

Isolated CLI with pipx:

```powershell
pipx install "study-arca @ git+https://github.com/DavidNiteas/study-arca.git"
```

- `study-arca` depends on `study-arca-forge` and `study-arca-wiki`; both must be
  installable from the same source or already importable.
- Source checkout: `python -m pip install -e ".[dev]"`, then replace `sa` with
  `python -m study_arca` if the console entry is not installed.
- The two console entry points `sa` and `study-arca` are the same command.

## 3. Health check

```powershell
sa doctor
```

`doctor` checks the Python version, the two hard dependencies, the console entry
points, packaged resource counts, optional extras, and drift in injected skills. The
last line is a `PASS / WARN / FAIL` summary; `--json` prints a machine receipt. A
WARN for a missing console entry in a source checkout is expected.

```powershell
sa selftest
```

`selftest` runs the built-in regression suite without touching research data.

## 4. Create an arca and a Space

An **arca** is the root container: one directory plus `arca.json`. A **Space** is a
shelf inside it. An arca is a pure container — it predefines no Space, so create a
Space before you create a project.

```powershell
sa arca init .\demo-arca --name demo-arca
sa space create .\demo-arca --name research
```

`arca init` writes `demo-arca\arca.json` (`sa.arca/1`) with an empty member list and
creates no Space; add `--space research` to create the first Space in one step.
`space create` writes `demo-arca\research\` with `.wiki\space.json`, `index.md`, and
`page.json`, then registers the Space in `arca.json`. IDs look like `arca_demo-arca` and
`space_research`.

Arcas created before 1.2.2 may carry a legacy `home` Space. It has no special meaning
and is kept only for compatibility (the resolution fallback still accepts it); new arcas
no longer create it. To retire it completely, remove the entry from the `members` array in
`arca.json` and delete its directory — there is no `sa space delete` command yet.

## 5. Register templates once

A session is instantiated from a registered template; the CLI never guesses a shape
from a name. Print the built-in template directory:

```powershell
python -c "from study_arca.resources_io import resource_path; print(resource_path('templates','builtin'))"
```

It contains ten templates: entry (`stp-topic`, `stp-topic-interactive`,
`stp-topic-survey`, `stp-task-survey-material`, `vtl-view`), feature (`tst-task`,
`ftl-interactive`, `ftl-survey`, `ftl-material`), and component (`cmp-materials`).

```powershell
sa template register .\demo-arca --level arca --file "<builtin>\stp-topic.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\stp-task-survey-material.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\tst-task.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\ftl-survey.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\ftl-material.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\cmp-materials.1.json"
```

An entry names its features in `features[]`; registration may accept a forward
declaration, but **instantiation fails until those features are registered**. For a
project-local template, pass the project directory and omit `--level arca`.

## 6. Create the first project

```powershell
sa project new .\demo-arca\research --title "Demo research" --slug demo-project
```

This creates a minimal directory named `p-<YYYYMMDD>-demo-project` with
`record.json` (`sa.project/1`), `index.md`, and `page.json`. The ID is the date plus
the slug; the same slug on the same day is rejected so identities stay distinct.

```powershell
sa project list .\demo-arca\research
```

## 7. Create the first session

```powershell
sa session new <project> --template stp-topic --title "Demo topic" --slug demo-topic
```

`<project>` is the directory printed by `project new`. The session ID looks like
`ses-<date>-demo-topic`. For a task that carries survey and materials:

```powershell
sa session new <project> --template stp-task-survey-material `
  --title "Demo task" --slug demo-task
```

The composed template lays out `goal`, `progress`, `conclusions`, `survey`, and
`materials` on one page.

## 8. Write a body and mount material

```powershell
sa session write-body <session> --file .\body.md --body-part body
sa session write-body <session> --file .\goal.md --body-part goal
sa session attach <session> .\demo-source.pdf --as demo-source.pdf
```

- Keep anchors in the Markdown, for example `## Goal {#goal}`. The heading text is
  yours; `{#part}` is the contract. A missing anchor is a warning, not a failure.
- `attach` copies bytes into `files/` and returns a `file_id` and `sha256`.
  Re-attaching the same name updates the same record.
- On a template with the material feature, `attach` also registers the file in
  `{#materials}`.

## 9. Build the reasoning network

```powershell
sa network init <session>
sa network add-node <session> --type structured --label "Demo conclusion" --id n-demo-conclusion
sa network add-node <session> --type source --label "Demo source" --props-file .\props.json
sa network link <session> --rel basis --from-node n-demo-conclusion --to-node n-demo-source
sa network lint <session>
```

`props.json` is a JSON object, for example
`{"grade": "E2", "locator": "https://example.invalid/demo"}`.

Node types: `source`, `material`, `structured`, `session`, `dispute`, `gap`.
Edge relations: `basis` (conclusion → support) and `contradiction`. `lint` reports
structural errors and open contradictions separately.

## 10. Publish and cite: the three-step chain

```powershell
sa session archive <session> --note "First release"
sa session versions <session>
sa session new <project> --template stp-topic --title "Demo downstream" --slug demo-downstream
sa network init <downstream>
sa session cite <downstream> --from <session> --version v1
```

The order is fixed: **`session new` → `network init` → `cite`**. `cite` before
`network init` exits with code 2 and reports that the network does not exist. If the
source slice has no nodes, `cite` refuses; add nodes and archive first.

## 11. Skills and docs

```powershell
sa agent init --target <project>
sa skill inject survey-log --from study_arca --target <project>
sa docs export .\arca-docs
sa docs export .\arca-docs-en --lang en
```

`agent init` injects `research-cycle`, `workspace-system`, and
`presentation-design` with content hashes; unchanged skills are skipped and
`--force` overwrites. `docs export --lang en` exports only the English set and
strips the `en/` prefix. Export refuses to overwrite unless `--force` is passed.

## 12. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `sa` is not recognized | Console entry not installed or not on `PATH`; install the package or use `python -m study_arca`. |
| "template not registered" | Register it with `sa template register`; features must be registered before instantiation. |
| `session new` asks for a template | Every entity is instantiated from a registered template. |
| "network does not exist" on `cite` | Run `sa network init` on the target first. |
| "no nodes to cite" | Add nodes to the source network and archive a version. |
| `project view` changed pages | It is a managed write; use `project view --space` for a read-only summary. |
| Hash check fails after a manual edit | Managed JSON must be written by the CLI; restore the file and re-check. |
