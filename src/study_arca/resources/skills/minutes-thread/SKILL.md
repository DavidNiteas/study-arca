# minutes-thread

**纪要脉络写法**（section 级；A19：纪要**不是标签**，是持有拓扑的自然结果）。
适用：一场会、一轮对齐、一次评审要「留脉络 + 议题 + 推进」时，怎么选 session、怎么放。

- 形式约束（机器执法）：section 卡有 `cites[]`，严格向下（section → session）；
  section **不加** features 字段；
- 语义惯例（本 skill）：主 session 写什么、议题 session 怎么拆、会议变体怎么记。

设计来源：01 §2.10.5（section 透传；「纪要标签」是伪需求；主 session 拆分教训）+
`research/p3-lineage-redesign.md` §五。v0 `stl-minutes` 已解体：骨架语义进本 skill，
`extra.actions` 变推荐、`extra.open_issues` 删（= network gap）。

## 先读哪个 topic

| 你的情形 | 读哪个 |
|---|---|
| 一轮对齐/研讨，要留脉络与结论 | `topics/main-session.md` |
| 正式会议：多发言人、有议程与行动项 | `topics/meeting-variant.md` |
| 只想确认 section 该持有什么 | `main-session.md` 的「推荐拓扑」 |

## 推荐拓扑

```text
section（零自身标签）
├── 主 session（脉络话题：为什么开、怎么走、落在哪）
├── 议题 session × N（各自：单口[无标签] / 对话[⊕互动] / 取证[⊕调查]）
└── （推进）task session（行动项落成任务，goal/progress/conclusions）
```

- **纪要性 = 持有拓扑**：不要给 section 打「纪要」标签（伪需求），也不要建「纪要模板」。
- **主 session 不是杂烩**：见 `main-session.md` 的三角色拆分教训。
- **透传**：下位有什么→上位配什么（持任务 session，就把它的结论与缺口在 section 摘要里点出来）。
