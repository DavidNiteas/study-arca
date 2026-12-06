# 会议变体（多发言人 + 流程惯例）

正式会议比普通对齐多三样东西：**议程、主持人流程、行动项**。结构上仍是「section +
主 session + 议题 session 集」，差别在记录惯例。

## 推荐布局

```text
section（纪要）
├── 主 session（脉络：议程怎么走、每项落在哪）——⊕ 互动（多方）
├── 议题 session × N（每项议题的实录；⊕ 互动 或 ⊕ 调查）
├── （重档）框架组件 session：参会名册 + 发言索引
└── （推进）task session：行动项执行
```

## 流程惯例

- **议程先进主 session**：`## 目标 {#goal}` 写「本次要定几件事」；一项一行。
- **主持人显式**：名册写「主持人｜角色｜流程」。主持人只做开题/收口/点名，
  见 `skill:interactive-writing` 的多方变体。
- **每项议题一个 session**：主 session 里写「议题 1 → ses-…」；
  议题 session 内部按互动惯例记录，结论写进 `{#conclusions}`（若它是任务）或正文小结。
- **结论与分歧分开**：共识写成结论；没收敛的写成 network `dispute`/`gap`，
  在 section 摘要点出「还有 N 处开放」。

## 行动项

- 行动项**不写成纪要正文清单**（`stl-minutes.extra.actions` 已解体）。
- 落点二选一：
  1. 有明确推进过程 → 建 **task session**（goal=做什么、progress=推进、conclusions=完成证据）；
  2. 只是「待办/待定」→ network `gap` 节点（`props.status=open`），在对应 session 的网络里。
- 纪要里最多一句：「行动项见 task-…（或 gap n-…）」，不复制细节（避免双真相）。

## 重档：框架组件 session

只在三条判据同时满足时启用（量大、需按内容分组、不配业务身份）：

- 参会名单长（几十人）或逐条发言使正文不可读；
- 用自定义 `cmp-` 前缀组件模板铺出「名册 + 发言索引」，挂在主 session 下；
- 主 session 只留脉络与关键发言，组件对业务视图不可见（继承宿主身份）。

轻档（≤ 约 10 人）不要上组件：名册写 `{#participants}`，逐条发言写正文即可。
