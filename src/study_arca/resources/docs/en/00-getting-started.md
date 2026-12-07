# 00 · Getting started

This chapter takes you from install → doctor → containers → first session → git
commit / citation / verification. Commands are copy-pasteable; IDs are fictional.

## 1. Requirements

- Python **3.11+**; optional extras: `docx` (Word), `pptx`/`preview` (native PPTX and
  image reading; `preview` also needs PowerPoint on Windows).
- **git must be available**: the version chain hard-depends on git (a version is every
  project commit). Missing git is a hard error.
- Shell: PowerShell (examples) or any bash-like terminal.

## 2. Install

Releases are not on PyPI; install from the Git source:

```powershell
python -m pip install "study-arca[docx,pptx,preview] @ git+https://github.com/DavidNiteas/study-arca.git"
```

Drop the brackets for core-only; use `pipx install` for an isolated environment.

- `study-arca-forge` and `study-arca-wiki` must be resolvable (install from the same
  channel first, or have them importable).
- Source development: `pip install -e ".[dev]"` in the repo root, then replace `sa`
  with `python -m study_arca`.

## 3. Doctor

```powershell
sa doctor
sa selftest
```

`doctor` checks Python, the two hard dependencies, the `sa` / `study-arca` console
entry, packaged resources (templates / docs / skills), optional extras
`[docx]` `[pptx]` `[preview]`, and agent-skill drift. The last line is
`PASS / WARN / FAIL`; `--json` gives a machine-readable receipt. A WARN about the
console entry in source mode is expected.

`selftest` runs internal checks without touching business data. Both must pass.

## 4. Create arca and Space

**arca** is the root container (a directory + `arca.json`); **Space** is a carrying
unit inside it. arca is a pure container — **you need a Space before creating a
project**. Both are explicit commands:

```powershell
sa arca init .\demo-arca --name demo-arca
```

This writes `demo-arca/arca.json` (`sa.arca/1`, `members: []`) and creates **no Space**.
`arca_id` looks like `arca_demo-arca`. Create the first Space in one step:

```powershell
sa arca init .\demo-arca --name demo-arca --space research
```

Or create it later:

```powershell
sa space create .\demo-arca --name research
```

This creates `demo-arca/research/` (with `.wiki/space.json`, `__index__.md`, `__page__.json`)
and registers the Space in `arca.json`'s `members`. `space_id` looks like
`space_research`.

## 5. Register templates (once)

Entities are instantiated from a **registered** template; an unregistered id is
rejected. Built-in templates ship with the package; get the path and register them:

```powershell
python -c "from study_arca.resources_io import resource_path; print(resource_path('templates','builtin'))"
```

The directory contains `stp-*` (entry), `ftl-*` / `tst-*` (feature), `cmp-*`
(component), `vtl-*` (view). Register at arca level:

```powershell
sa template register .\demo-arca --level arca --file "<builtin>\stp-topic.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\tst-task.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\ftl-survey.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\ftl-material.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\cmp-materials.1.json"
sa template register .\demo-arca --level arca --file "<builtin>\stp-task-survey-material.1.json"
```

Register at project level by passing the project directory and omitting `--level arca`.

```powershell
sa template list .\demo-arca
```

**Order**: composite entries reference feature templates via `features[]`. Register
features (`tst-*` / `ftl-*`) before composite entries; the reverse registers with a
forward-declaration warning and refuses instantiation. `sa template list` shows these
warnings.

## 6. Create the first project (git versioning is automatic)

```powershell
sa project new .\demo-arca\research --title "Demo study" --slug demo-project
```

This creates `p-20261130-demo-project/` with `__record__.json` (`sa.project/1`) and the root
page `__index__.md`. The project is **forced into git**: `sa project new` creates `.git`,
writes `.gitignore` / `.gitattributes`, installs the pre-commit hook, and makes a
baseline commit.

- `.gitignore` ignores `**/__files__/objects/` (blob area), `**/__cache__/`, `**/__temp__/`,
  `.arca/logs/`, report-derived dirs.
- `.gitattributes` contains `* -text`; local `core.autocrlf=false`: no line-ending
  conversion, so large-text registration and hook checks agree.
- Every later managed write can be committed with `git add -A && git commit`;
  **the version is the commit**.

## 7. First session

```powershell
sa session new .\demo-arca\research\p-20261130-demo-project `
  --template stp-topic --title "Demo topic" --slug demo-topic
```

The session id looks like `ses-20261130-demo-topic`. Body and materials:

```powershell
sa session write-body <session> --file body.md --body-part body
sa session write-body <session> --file goal.md --body-part goal
sa session attach <session> .\demo-source.pdf --as demo-source.pdf
```

- Keep part anchors in the Markdown (e.g. `## 正文 {#body}`, `## 目标 {#goal}`); titles
  may change, anchors may not. Missing anchors produce `sa session check` warnings.
- `attach` mounts the file under the page's `__files__/` and returns `file_id` + `sha256`.
  Binaries (pdf/images/archives…) go to the Page object area
  `<page>/__files__/objects/ab/cd/<sha>` and **never enter git**; small text stays in
  `__files__/` and enters git.
- Text above the threshold (default 1 MiB, per-project configurable) must be registered
  with `sa project large-text <path> --reason "…"`; otherwise writes/commits are refused.

Network (conclusions and evidence):

```powershell
sa network init <session>
sa network add-node <session> --type structured --label "Demo conclusion"
sa network add-node <session> --type source --label "Demo source" --props-file props.json
sa network link <session> --rel basis --from-node <conclusion> --to-node <source>
sa network lint <session>
```

Node types: `source` / `material` / `structured` / `session` / `dispute` / `gap`;
edge semantics: `basis` / `contradiction`.

## 8. Commit, cite and verify

Commit the current state (a version):

```powershell
git -C .\demo-arca\research\p-20261130-demo-project add -A
git -C .\demo-arca\research\p-20261130-demo-project commit -m "demo: first analysis"
```

Cite another project's commit (the record stores text-tree hash + blob list):

```powershell
sa session new <project> --template stp-topic --title "Demo downstream" --slug demo-downstream
sa network init <downstream session>
sa session cite <downstream session> --from <project-id>@<commit> [--node <id> ...]
sa session cite <downstream session> --verify
```

- `--from` is `<project-id>@<commit>` (project id or directory).
- `cite --verify` prints `ok / drifted / broken`; folded blobs are `history-only`.
- Order matters: **`network init` before `cite`**; a commit with no nodes refuses with
  "no nodes to cite".

`network fork` only works on nodes: by default it records a **ref** (bytes stay in the
source Page); `--deepcopy` copies bytes into your own object area.

## 9. Version-chain verification

```powershell
sa verify .\demo-arca\research\p-20261130-demo-project
```

In addition to the existing project check, `sa verify` inspects text/blob separation:

- tracked blobs / `__files__/objects/` tracked by git / unregistered large text;
- every objects entry exists and matches its sha (reuses integrity judgement);
- a non-blocking warn for `core.autocrlf` and `.gitattributes * -text`.

Exit code is non-zero only on errors; warns do not block.

## 10. Agent skills and docs export

```powershell
sa agent init --target .\demo-arca\research\p-20261130-demo-project
sa docs export .\arca-docs
sa docs export .\arca-docs-en --lang en
```

`agent init` writes packaged skills to `<target>/.agents/skills/<name>/` with content
hashes; re-running is idempotent, drift is reported rather than silently overwritten
(`--force` overwrites). `docs export` exports packaged docs; existing files cause a full
refusal unless `--force`.

## 11. FAQ

| Symptom | Cause / fix |
|---|---|
| `sa new` says deprecated | Legacy alias; use `sa project new` |
| `session new` asks for `--template` | Entities must be pinned to a registered template |
| "template not registered" | Register it first (`sa template register`) |
| `project view` changed a page | It is a managed write (refreshes the root entity list); use `project view --space` for a read-only summary |
| `cite` says network missing / no nodes | Run `network init`; the source commit must contain nodes |
| pre-commit rejects a commit | Follow the message: blobs go through `attach` (objects); large text needs `sa project large-text` |
| `doctor` WARN | Usually the source-mode console entry or an optional extra; follow the hint |
