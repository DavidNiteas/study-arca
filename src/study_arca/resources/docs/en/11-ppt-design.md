# 11 · PPT Design Method

[中文](../11-PPT设计方法与模式.md) | English

## Start with relationships

Identify the main relationship before choosing a visual form: comparison, composition, process, hierarchy, state, matrix, network, spatial relation, or evidence difference. Use a table when exact lookup is clearer.

## Long-deck structure

```text
Cover → Contents → Main sessions → Necessary sub-sessions
→ Content → Summary → Closing
```

Generate page references from actual slide order. Do not force a sub-session into every section.

## Text roles

- title: object, component, decision, or concise claim;
- page claim: one independent insight, optional on image-heavy pages;
- evidence labels: objects, units, states, relationships;
- closing statement: compression only, no new argument;
- navigation: page and section metadata only.

## Layout

- Identify one visual center and one reading path.
- Use alignment and spacing before containers.
- If space is empty, enlarge the primary object; if crowded, split or remove.
- Preserve image aspect ratios.
- Use color and line style consistently.
- Do not imply similarity, causality, or priority through decoration.

## Delivery chain content source (v1)

Pin the content source before designing layout. PPT always draws from the settled ReportDocument
(or equivalent DeckPlan `texts`), never from a live network or session body — otherwise the object
being reviewed keeps changing and the review is not reproducible.

```text
archive slice / session / material (pinned hashes)
  → ReportDocument (sa.document/1, format-neutral)
  ├─ sa report build --format pptx: deterministically derive DeckPlan + RenderLayout
  │    cover + per-section length-based slides, 1600×900 canvas, stable element IDs
  └─ original layout: hand-written DeckPlan + RenderLayout
       → sa deck validate → sa deck build (native editable PPTX)
       → sa deck preview (local PowerPoint PNG / PDF / measurements)
       → inspect images → change layout or content → rebuild and re-inspect
```

- Both entries share `sa.deck-plan/1` + `sa.render-layout/1`; `deck build` consumes plan/layout text
  only and never touches networks or sessions.
- Document→DeckPlan pagination is mechanical (section + length): it prevents content loss, it does
  not design diagrams. For diagrams, comparison or spatial relations, pick a pattern from above and
  write the layout by hand.
- Content layers (fact / inference / option / unknown) must not be dropped for layout; text roles
  follow the section above.
- Artifacts and previews enter the unified output registry via
  `sa report register --format pptx --preview <path>`. A successful render is not a visual review.
- The v1 business identity of the presentation chain is the view session (`view-`): audience, goal
  and a versioned material library. The current runner generates the deck from the ReportDocument
  directly; a view entry template will reuse the same source chain (see
  [18](18-report-orchestration.md) §11).

## Review loop

```text
Source → design intent → DeckPlan + RenderLayout → native PPTX
→ target renderer → inspect images → classify issue
→ revise source / intent / layout / renderer → rebuild
```

Classify issues as source, semantic, layout, rendering, or release. Read the images; a zero-overflow report is not visual acceptance.
