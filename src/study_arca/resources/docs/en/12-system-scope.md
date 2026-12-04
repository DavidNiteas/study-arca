# 12 · System Scope

[中文](../12-系统定位与能力管理.md) | English

Study Arca is a human-agent research collaboration system. Its unit of value is a self-contained, migratable **arca + Space + Project** data tree that another agent can understand and continue.

## Product form: the agent application is the frontend

Study Arca adopts a new software form. It does not require a dedicated desktop, web IDE, or chat interface as its frontend. Instead, it uses general-purpose agent applications such as Codex or Claude Code for natural-language interaction, file access, command execution, and tool use.

```text
Human ↔ general-purpose agent ↔ Study Arca protocols, skills, and sa control plane ↔ arca / Space / Project / outputs
```

- humans define goals, authorize scope, and review results;
- the general-purpose agent is the interaction frontend and execution environment;
- Study Arca supplies checkable protocols, deterministic tools, state, and validation;
- arca / Space / Project preserve portable ownership, facts, and outputs;
- skills are one agent entry form, not the definition of Study Arca.

## Three libraries

| Layer | Responsibility | Boundary |
|---|---|---|
| arca (semantics) | session / network / archive / template / migrate / report / deck | must not import forge; status changes only through the CLI |
| wiki (carrier) | Space / Page / File / Relation / CAS snapshot chain / GC | reached only at the `_substrate` boundary |
| forge (form) | packaging / injection / CLI hints / MCP | reached through the `af` process/protocol surface |

## Division of responsibility

- Workflow specifications define research behavior.
- Agent skills route tasks and enforce minimum checks; they are not evidence.
- CLI and code provide repeatable operations.
- Environment records capture actual renderer, font, model, and image-reading capability.
- Installation commands (`sa doctor`, `sa agent init`, `sa docs export`, `sa skill inject`) verify and materialise packaged resources.

## Capability states

Distinguish integrated public tool, project-level validated adaptation, and unavailable/unverified capability. Record dependencies, validation time, entry point, failure mode, and fallback. A single successful run does not prove universal support.

Space content checks run through `sa project check` (entities + Space model). The default is **stat-level verification**: `.wiki/catalog.json` records each file's last computed sha256 with `(size, mtime)`; unchanged files are not re-read, and the receipt reports `file_verify: catalog` with a `hash_at` window. The consistency level stays `mixed` — it is not upgraded by the cache. Use `sa project check --deep` (or `project list --deep`, or `SA_DEEP_VERIFY=1`) when you need hashes computed right now. Hand edits change mtime/size and are always re-hashed.

Page bodies have a separate `page_baseline` item (1.0.1): `.wiki/page-baseline.json` holds the digest of each body as endorsed by the **last managed write** (an expectation, not an observation cache). A body that differs from it yields a WARN "hand edit or tampering" — hand edits are allowed, and the next managed write (for example `sa project view`) re-endorses the current state. A missing or corrupt baseline never blocks reading; the next managed write rebuilds it. `--deep` does not affect this item (bodies are always read in full when loading).

`sa doctor` (`sa.doctor/1`) checks Python, forge/wiki importability, console entry points, packaged resource counts (templates/docs/skills), optional extras (`[docx]` `[pptx]` `[preview]`), and injected skill drift. It exits 1 on FAIL; a source checkout without an installed distribution is only a WARN.

## Boundary

The product ships no default arca. Research data remains outside product Git history. HTML/DOCX use ExperiencePlan/DocumentPlan; PPT uses DeckPlan/RenderLayout with optional PowerPoint preview. `sa render pptx` is retired in favour of `sa deck`. Core PPTX compilation does not depend on PowerPoint COM; actual visual acceptance still depends on a target renderer.
