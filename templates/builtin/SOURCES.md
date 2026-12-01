# 首批内置模板 · 来源对照表（P3.1）

> 本文件是 P3.1「首批模板定义」的来源分析交付物：逐个模板写清 **来源 → sections 映射 → 取舍**。
> 权威口径：`_dev/ark-refoundation/03-开发状态.md` 施工期进度表 P3.1 行（用户裁定 2026-12-01：
> 直接从三份纪要 + v0 现有设计抽取，不另起炉灶）。
> 模板有效性由 `tests/test_builtin_templates.py` 直接读取本目录 JSON 校验（防文档漂移）。

## 0. 来源与解读

### 0.1 「三份纪要」的落点

任务书括注的「三份纪要」= `_dev/ark-refoundation/` 下的 `01-目标与设计.md`、`02-施工路线图.md`、
`03-开发状态.md` **本身**（三份文档就是纪要体的工单文档）：每条以「轮次名 · 日期 ·（用户主导 /
拍板 A#）」为标题，正文记录讨论要点、拍板结论与下一步。例如 `03` §决策记录
`#8 发布与仓拓扑轮 · 2026-11-29（四项 A 层开放项全部闭合，A16 拍板）` 即一场会议的完整纪要
（议题 / 讨论 / 决议 / 下一步）。

因此本批取材直接落在三份文档上：`03` §「决策记录」各轮次 + `01` §2.x 的裁定段 / §3 A 表——
**不是**「独立纪要文件缺失后的替代物」。

### 0.2 v0 现有设计的落点

- **活动结构**取自 `_dev/ark-refoundation/research/v0-inventory.md`：
  §1.9 `cycle`（调研循环命令面）、§1.11 `report`、§1.5 `synthesis`、§2.2-C（cycle 记录类）、
  §2.2-D（synthesis 记录类）、§2.2-E（report plan / document 结构）。
- 两个 golden 工作区（`workspace_backup_v0/`）**只读**：活动结构以盘点文档为权威；终修时仅对
  报告 `sections[]` 的层级分布做了定点复核（`report/document.json` 实测，见 §2.6），未重扫项目。
- v0 记录字段名（`agreement`/`round`/`review`/`alignment`/`content_map` 等）只作为**结构来源标注**，
  不进入模板 schema——模板 schema 只有 `sections[].part/page_policy/...`（P3.0 机器定的键白名单）。

### 0.3 覆盖范围

| entity_kind | 模板 | 依据 |
|---|---|---|
| `session` | `stl-base`（继承基线）、`stl-minutes`、`stl-research-round`、`stl-consolidation` | 纪要体例 + v0 三类活动（cycle 轮次 / synthesis 对齐） |
| `section` | `ntl-report-section` | v0 `document.json` 的 `sections[]` 与脚注 |
| `chapter` | `ntl-report-chapter` | v0 `report/document.json` 的 `sections[]` 层级分布（L1 章 / L2 节） |
| `book` | `ntl-report-book` | v0 `plan.json`（brief/content_map/narrative/assumptions）+ `document.json` |

四个 `entity_kind` 各至少一个模板，满足 P3.1「每级实例化冒烟」。

---

## 1. 模板总表

| # | template_id | name | entity_kind | extends | 来源（一句话） |
|---|---|---|---|---|---|
| 1 | `stl-base` | 会话骨架基线 | session | — | 01 §2.9.1 元类骨架表 + p2-session-design §2 |
| 2 | `stl-minutes` | 会议纪要 | session | `stl-base@1` | 03 §决策记录 / 01 §2.x 裁定段的纪要体例 |
| 3 | `stl-research-round` | 调研轮次 | session | `stl-base@1` | v0 `research/cycle.json` 轮次切片 |
| 4 | `stl-consolidation` | 整理对齐 | session | `stl-base@1` | v0 `synthesis/ledger.json` 对齐链 |
| 5 | `ntl-report-section` | 报告小节 | section | — | v0 `document.json` `sections[]` |
| 6 | `ntl-report-chapter` | 报告章 | chapter | — | v0 `report/document.json` `sections[]` 层级（L1/L2） |
| 7 | `ntl-report-book` | 报告编排 | book | — | v0 `plan.json` + `document.json` 全书层 |

> 继承只用在一处：三个 session 业务模板共享 `stl-base` 的四段骨架。理由见 §2.1。

---

## 2. 逐模板对照

### 2.1 `stl-base@1` · 会话骨架基线（session，无继承）

**来源**：`01-目标与设计.md` §2.9.1「元类骨架」表（摘要 / 正文三段 / 归档）+ `research/p2-session-design.md` §2.1–§2.3。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| 摘要 Abstract（一页以内，前因后果+当前状况） | `abstract` | inline | 根页首屏 |
| 正文 · 目标与意图 | `body.goal` | inline | 不强制写非目标/范围 |
| 正文 · 规划与进展 | `body.progress` | own-page | 可挂子 session（直接持有） |
| 正文 · 结论与产出 | `body.conclusions` | own-page | 详细推导可下沉子 session |
| 归档 Archive（可演进版本切片） | `archive` | own-page | `required=false`，`versioned=true` |

**取舍**

- **留作继承基线**：三个 session 业务模板各自**覆盖了骨架四段的 title/description（语义口径）**，
  `extra.*` 则是**结构新增**（新增页）。继承带来的实际收益因此是三项单源：①骨架结构锚点
  （四个 `part` 名与 required 只写一处，子模板改不动骨架）；②`archive` 的 page_policy /
  `versioned` / `required` 设置（三个子模板都不再重复声明）；③新增部分的落位策略沿用同一套
  约定。它不省「业务文案」——文案本就该各写各的。
- **不预设 `allowed_child_templates`**（空数组 = 不限制）：嵌套子模板的选择属业务编排（A18），
  由具体业务模板再声明，基线不锁死。
- **`constraints` 留空**：约束词表在 P3.0 只是可观测字符串（backlog P3-5），本批不发明语义。
- **不引入 WorkPackage/bindings**：P3.3 才评估；此处不预置。

### 2.2 `stl-minutes@1` · 会议纪要（session，extends `stl-base@1`）

**来源**：`03-开发状态.md` §决策记录各轮次（例如 `#8 发布与仓拓扑轮`：报告事项→讨论→拍板结论→
下一步）+ `01-目标与设计.md` §2.x「用户裁定」段与 §3 A 表（A1–A18 的决定条目）；议题/范围/验收三栏
沿用 v0 工单 `work-orders/wo-####.json` 的 `goal/scope[]/acceptance[]`（v0-inventory §2.2-A）。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| 会议标题（轮次名 · 日期 · 拍板编号） | `abstract`（覆盖） | inline | 「何时、何议题、一句话结论」 |
| 议题背景 + 待决项（v0 工单 goal/scope/acceptance） | `body.goal`（覆盖） | inline | 本次要定的事与验收口径 |
| 讨论要点、各方立场、分歧（纪要正文段） | `body.progress`（覆盖） | own-page | 逐议题；提问/回答也在这一页 |
| 拍板结论（A#/D-0# 编号条目） | `body.conclusions`（覆盖） | own-page | 只写已拍板的；未定不冒充决议 |
| 「下一步」列表 | `extra.actions`（新增） | own-page | 谁 / 何时 / 做什么 / 怎么验证 |
| 「待确认 / TBD」条目 | `extra.open_issues`（新增） | own-page | 为什么现在定不了、什么条件下能定 |
| 归档（继承自基线） | `archive` | own-page | `versioned=true` |

**取舍**

- **议题列表用 inline，不单开 `extra.agenda`**：纪要及时读，议题清单短；另开一页会让摘要页失去
  「一眼看清要定什么」的作用。议题文本仍落在 `body.goal`。
- **决议与行动项分家**（`body.conclusions` vs `extra.actions`）：来源里「拍板」与「下一步」本来就是
  两类记录（A 表 vs 后续任务），合并会逼着读者从行动项里反推哪些是决议。
- **不进模板**：参会人名单、发言逐字稿（v0 文档里也没有稳定结构）、会议纪要的排版样式。

### 2.3 `stl-research-round@1` · 调研轮次（session，extends `stl-base@1`）

**来源**：`v0-inventory.md` §1.9（`sa cycle init/capture/apply/status/lint`）与 §2.2-C
（`research/cycle.json` 的 10 类记录：`agreement / round / question / discussion / action / outcome /
answer / round_close / presentation / artifact`）。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| `agreement`（question/purpose/audience/scope/out_of_scope/acceptance）+ `round`（questions/trigger） | `body.goal`（覆盖） | inline | 本轮的问题与调研协议 |
| `discussion`（author/feedback/disposition）+ `action`（domain/task/owner）+ `outcome`（status/summary） | `body.progress`（覆盖） | own-page | 讨论—执行—结果一条线 |
| `answer`（status/summary/limitations）+ `round_close`（summary/unresolved） | `body.conclusions`（覆盖） | own-page | 回答、局限、未解决项 |
| `artifact`（path/sha256/label）+ 来源信封 | `extra.inputs`（新增） | own-page | 输入与素材清单，只记引用 |
| 摘要（本轮问什么、答什么） | `abstract`（覆盖） | inline | 一页以内 |
| 归档（继承） | `archive` | own-page | `versioned=true` |

**取舍**

- **`presentation` 记录类不进模板**：`presentation{round, agreement, content, layout, output, preview,
  renderer, visual_review}` 属呈现编排（A18 归业务、P2.5 明确框架不预设编排元数据），且渲染域
  在逐域翻新（P6.2）重写；放进骨架会把呈现细节焊进调研模板。
- **不建 `extra.agreement` / `extra.answer` 独立页**：agreement 是本轮的边界条件，answer 是本轮的
  产出，分别归 goal / conclusions 更符合「摘要—目标—进展—结论」的阅读顺序。
- **断言/事实/矛盾（c-/f-/x-）不设专门 section**：v0 里它们是独立台账文件，不是轮次内的页；其
  承载由网络节点（P2.3）与业务模板后续承担，本模板只在结论页要求「附引用」。
- **素材不复制正文**：`extra.inputs` 只放路径与摘要值（与 P2.2 卡不复制正文的口径一致）。

### 2.4 `stl-consolidation@1` · 整理对齐（session，extends `stl-base@1`）

**来源**：`v0-inventory.md` §1.5（`sa synthesis validate/apply/snapshot/alignment/decision`）与 §2.2-D
（`synthesis/ledger.json` 的 11 类记录，重点 `round / review / question / answer / correction /
alignment / snapshot / decision`）。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| `round`（goal/topic/topic_title/parent_topic/parent_snapshot） | `body.goal`（覆盖） | inline | 复盘目标与主题；子主题须引父主题+父快照 |
| `review`（summary/changes/gaps）+ `question`/`answer` + `correction`（target/summary） | `body.progress`（覆盖） | own-page | 复盘—修正过程，含 model_sha256 时点 |
| `alignment`（confirmed/disputed/unknown/next_steps）+ `decision`（exit/continue/drill_down/park） | `body.conclusions`（覆盖） | own-page | 对齐四栏 + 出口决定 |
| `snapshot`（id/round/label/baseline_kind）+ 设计基线 | `extra.snapshots`（新增） | own-page | 基线与快照清单 |
| 摘要 | `abstract`（覆盖） | inline | 对齐后的一句话判断 |
| 归档（继承） | `archive` | own-page | `versioned=true` |

**取舍**

- **`design_proposal` / `design_decision` / `design_artifact` 暂不单列**：v0 里它们只在设计类工作区
  出现（MetaEngine 仅 2/1/7 条），且 01 §2.9.3 把设计策划归业务；等 P3.3 真实业务走通再决定是否
  升为 `extra.*`。
- **`work-model/model.json` 不映射为 section**：它是 v0 的派生视图（items/unknowns），按「视图永不
  手写」原则不落成模板页；需要时由派生视图机制生成（P3.2）。
- **出口决定放结论页而非单独页**：decision 是这次对齐的产物，不是独立事项；单独一页会让「结论」
  与「下一步」断开。

### 2.5 `ntl-report-section@1` · 报告小节（section）

**来源**：`v0-inventory.md` §2.2-E `report/document.json` 的
`sections[i] = {id, title, level, blocks[]}`（`purpose` 在盘点表里标为可选 `purpose?`；两份
golden 的 `report/document.json` **实况键 = `{id, title, level, blocks}`，均未使用 purpose**——
`purpose` 只出现在 MetaEngine 的 `report/rpt-0001/document.json`，即 report plan 的派生物）
与 `footnotes = {s-####: 文本}`。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| `sections[].title/purpose` | `abstract` | inline | 本节问什么、答什么 |
| `sections[].blocks[]` | `body` | inline | 论证块展开 |
| `footnotes` + `sources[]`（小节粒度） | `extra.sources` | inline | 本节来源与脚注 |
| 归档（叙事级可选） | `archive` | own-page | `versioned=true`，`required=false` |

**取舍**

- **`level` 字段不落模板**：v0 的 `level` 是文档层级标记（1/2），属呈现域；叙事的层级由实体嵌套
  （book→chapter→section）表达，不再存一层。
- **正文与小节摘要都在同一页（inline）**：小节是报告的最小论证单元，拆页会让读者在摘要与正文间
  跳转；`extra.sources` 也 inline，方便「文—证」同屏核对。
- **不设 `extra.visual`**：`sections[].visual` 是图表槽位，渲染域资产；模板不预置呈现结构。

### 2.6 `ntl-report-chapter@1` · 报告章（chapter）

**来源**：`report/document.json` 的 `sections[]` **层级分布**——MetaEngine 8 节 = 5×L1 + 3×L2；
杀菌剂 38 节 = 4×L1 + 34×L2。「章下挂节」的结构证据在这里，**不在 plan.json**。
`rpt-####/plan.json` 的 `narrative = {core_question, central_message, angles[], sections[]}` 提供
**叙事语义**（章要回答什么、主线论证怎么走），但其 `sections[]` 实况是 **47 条全 L1**（没有章下
挂节）；因此 plan 的叙事语义映射到 §2.7 book 的 `abstract` / `extra.brief`，不充作章级层级依据。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| `document.json` L1 `sections[].title`（章级） | `abstract` | inline | 本章要回答什么 |
| L1 `sections[].blocks[]`（章正文）+ `purpose`（plan 派生的 document 才有） | `body` | own-page | 章引言与主线论证 |
| `document.json` 的 L2 `sections[]`（章下挂节） | `extra.sections` | sub-pages | 容器，`sub_template=ntl-report-section` |
| 章级脚注/来源汇总 | `extra.sources` | inline | 细粒度引用写在小节页 |
| 归档（可选） | `archive` | own-page | `versioned=true` |

**取舍**

- **小节用 `sub-pages` 容器而不是 `body`**：chapter 的直接持有对象只能是 section（P3.0
  `DIRECT_CHILD_KINDS`），而 `body` 已用于章本身的正文；容器放 `extra.sections` 既不占骨架位，
  也让「章正文」与「章下小节」清楚分开。
- **`level` 数字本身不落模板**（P3-2 同口径）：1/2 只是 v0 文档层级标记，本模板以实体嵌套
  （book→chapter→section）表达层级，不存数字。
- **`visual` / `angles` 不进模板**：图表槽位与叙事角度属编排与呈现（A18），P6.2 报告域翻新时再定形态。
- **`extra.sources` 只放章级汇总**：与 v0「脚注键 = s-####、来源与正文分离」一致，但避免每章重复
  全书来源表。

### 2.7 `ntl-report-book@1` · 报告编排（book）

**来源**：`v0-inventory.md` §2.2-E `report/rpt-####/plan.json`
（`brief{scenario,audience,purpose,release_scope,length}` / `sources[]` / `content_map[]` /
`narrative{core_question,central_message,angles,sections}` / `assumptions[]` / `open_issues[]`）
与 `report/document.json`（`layers[] / sections[] / sources[] / footnotes`）。

**映射**

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| `narrative.core_question` + `central_message` + brief 的受众 | `abstract` | inline | 报告摘要 |
| `narrative.sections[]`（全书章序列） | `body` | sub-pages | 章容器，`sub_template=ntl-report-chapter` |
| `brief` + `content_map[]`（处置/理由） | `extra.brief` | own-page | 编排说明与来源处置 |
| `sources[]` + `footnotes` | `extra.sources` | own-page | 全书来源与脚注 |
| `assumptions[]` + `open_issues[]` | `extra.assumptions` | inline | 假设与未决问题 |
| 归档（可选） | `archive` | own-page | `versioned=true` |

**取舍**

- **`layers[]`（写作层）不落模板**：v0 的分层是同一份内容的阅读层切换（呈现域），不是实体结构。
- **`content_map[]` 只落「说明页」，不落成字段**：处置口径是给人复核的说明（采用/降级/不采用 +
  理由），做成 section 里的一段文字而不是 schema 字段——模板 schema 只认 `sections`。
- **不做排版/渲染**：`deck-core/plan.json`、`layout.json`、`request.json` 等（v0 §2.2-E 后半）全部
  留在呈现域，本模板只到「章节编排」为止。
- **book 的正文即章容器**：book 自己没有长篇正文（正文在章/节），`body` 直接作容器是四级同构下
  最省的形态；book 级叙述（前言/缘起）落在 `abstract`。

---

## 3. 整体取舍（本批没进模板的东西）

| 未进模板 | 原因 | 后续落点 |
|---|---|---|
| `constraints` 语义词表 | P3.0 只把它当可观测字符串（backlog P3-5）；本批不发明未受支持的约束方言 | P3.2 实例生命周期 / 后续模板批 |
| 归档切片内部结构（`archive/vN.json` 字段） | 由 P2.4 归档机器决定，模板只声明 `page_policy`/`versioned` | 已由 P2.4 实现，无需模板重复 |
| `network.json` 节点/边类型学 | 01 §2.9.2：业务定义类型，框架只供原语（A18） | 业务模板/业务侧，不进内置模板 |
| WorkPackage + bindings | 02 P3.3 明确「作为候选模板内部结构评估」 | P3.3 |
| v0 的固定目录路径与 ID 体系（`search/s-####`、`work-orders/wo-####` 等） | 属迁移期语义（P4），模板只保留结构语义 | P4 迁移器 |
| 呈现域资产（deck/layout/preview/document-plan） | 渲染与排版归呈现域（A18 / P6.2） | P6.2 报告域翻新 |
| 会议参会人、逐字稿、纪要排版样式 | v0 与三份纪要中都无稳定结构 | 超出首批范围 |

---

## 4. 交付形态与注册

- **仓内只放定义源文件**（本目录，未注册状态）：`<template_id>.<version>.json`，文件名与内容里的
  `id`/`version` 一致（P2.2 终修 P2-1 的校验口径）。
- **注册是运行时动作**：模板必须注册进 arca 级目录 `<arca>/templates/` 才能被 `sa session new` /
  `sa section|chapter|book new` 使用（先定义再使用）。可直接整目录复制，也可逐文件注册。
- **注册顺序**（先父后子 / 先被引用后引用）：

  ```text
  stl-base → stl-minutes → stl-research-round → stl-consolidation
           → ntl-report-section → ntl-report-chapter → ntl-report-book
  ```

  前四个是 `extends`（子模板注册时父必须已注册）；后三个是 `sub_template`（实例化时硬拒不可解析
  的引用，故注册期先子级后父级，避免前向声明 warning）。
- **arca 自足性**：全部 `extends` / `sub_template` 目标都在 arca 层，可作为 arca 级模板注册
  （P3.0 终修 P2-1 的硬拒规则不会触发）。实测四条 session 模板注册回执 `warnings=[]`。
- 注册与实例化命令见 [README.md](README.md)；防漂移测试见 `tests/test_builtin_templates.py`。
