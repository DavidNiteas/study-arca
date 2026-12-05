# 首批内置模板 · 来源对照表（P3.1R）

> 本文件是 P3.1R「谱系落地」的来源与取舍交付物：逐个模板写清 **来源 → 段落映射 → 取舍**。
> 权威口径：`_dev/ark-refoundation/01-目标与设计.md` §2.10（A19）+ `research/p3-lineage-redesign.md`。
> 旧范式（P3.1 的 7 个模板）已整体退役，存证说明见 [../archive/README.md](../archive/README.md)。
> 模板有效性由 `tests/test_builtin_templates.py` 直接读取本目录 JSON 校验（防文档漂移）。

## 0. 来源与解读

- **§2.10.1 业务原子：话题**——一次疑问及其定论（问答弧）。话题 = session 一对一；
  主题必有、其余零承诺。→ `stp-topic` 骨架 abstract+body+archive，全 inline 单页、零 extra。
- **§2.10.2 三支谱系**——话题（`ses-`，谈）/ 任务（`task-`，做）/ 视图（`view-`，呈）。
  goal/progress/conclusions 从旧元类骨架**归位**为任务谱系的规范化段落 → `tst-task`；
  视图定义（目标/受众/传达/重点/节选）+ 输出格式标签族（PPT/HTML/Word）→ `vtl-view`。
- **§2.10.3 特征组合式**——标签=模板、组合索引、段落契约（block_id 锚点、标题自定义、
  内容可空标记缺席才违规）、依赖图。→ 三个 `ftl-*` 特征模板 + 卡 `features` 字段。
- **§2.10.4 组件 session**——身份即模板（`component:true`）、透明性、内部自治。
  → `cmp-materials`（首个物种：材料库）。
- **§2.10.5/2.10.6**——section 零自身标签（纪要 = 组合）；chapter/book 永缓不发模板；
  语义规范走 skill（模板 description 里 `skill:` 钩子）。

## 1. 模板总表

| # | template_id | 角色 / 标签 | 段落 | 来源（一句话） |
|---|---|---|---|---|
| 1 | `stp-topic` | entry / topic | abstract、body、archive | §2.10.1 业务原子=话题；§2.10.8 话题模板 |
| 2 | `vtl-view` | entry / view | abstract、body、view-definition、view-outputs、materials、archive | §2.10.2/§2.10.8 第三谱系：面向受众的知识重组 + 输出格式标签族（P8.1） |
| 2 | `stp-topic-interactive` | entry / topic | + participants | P3.3 W5 常用组合入口（话题 ⊕ 互动；纪要/访谈开箱即用） |
| 3 | `stp-topic-survey` | entry / topic | + survey | P3.3 W5 常用组合入口（话题 ⊕ 调查；P4.2 调研轮次落点） |
| 4 | `stp-task-survey-material` | entry / task | + goal/progress/conclusions/survey/materials | P3.3 W5 常用组合入口（任务 ⊕ 调查 ⊕ 材料；P4.2 迁移主力） |
| 5 | `tst-task` | feature / task | goal、progress、conclusions | §2.10.2 任务谱系；元类收缩后的三段归位 |
| 6 | `ftl-interactive` | feature / interactive | participants | §2.10.3 四标签之互动（依赖话题） |
| 7 | `ftl-survey` | feature / survey | survey | §2.10.3 四标签之调查（依赖话题或任务） |
| 8 | `ftl-material` | feature / material | materials | §2.10.3 四标签之材料（依赖任意） |
| 9 | `cmp-materials` | component | — | §2.10.4 组件 session；§2.10.3 文件分区三档之「大量」 |

> 「纪要」是 section 级的**组合**（主 session + 持有话题集），不是标签——不发纪要特征模板
> （§2.10.5：「纪要标签是伪需求」）。`chapter/book` 纯自由区，永缓不发模板。
>
> 组合入口（#2–#4）是 P3.3 W5「开箱即用」补齐层：它们仍是**数据**（entry 模板 + features[]
> 组合索引），不是新类型。`skills[]` 字段（P3.3 W10）把模板依赖的 skill 从 description 里的
> 字符串升级为机器可读清单，与 `skill:<name>` 双写过渡。

## 2. 逐模板取舍

### 2.1 `stp-topic`（话题，entry）

**来源**：§2.10.1「话题 = session，一对一」+ §2.10.8「主题必有+骨架存在性，全 inline 单页，零 extra」。

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| 摘要（前因后果+当前状况） | `abstract` | inline | 根页首屏 |
| 主题（自由正文） | `body` | inline | 不再强制三段；分节自由 |
| 归档（可演进切片） | `archive` | inline | `required=false`，`versioned=true` |

**取舍**：

- **不设 body.goal/progress/conclusions**：三段已移出元类（元类收缩，破坏性变更）；
  需要三段就组合 `tst-task`。话题可以没有结论（一次讨论可以没有共识）。
- **archive 也 inline**：话题是最简 session，全 inline 单页；归档切片版本链由卡管理，
  不需要独立页。
- **零 extra / 零 allowed_child_templates**：子话题/嵌套交给业务（A18），模板不预设策略。

### 2.2 `tst-task`（任务，feature）

**来源**：§2.10.2「goal/progress/conclusions 三段=规范化段落（block_id 锚定）」；
2026-12-02 用户裁定元类瘦身。

- **三段 inline 起步**：小任务全 inline；大任务可由组合索引把 `progress` 覆盖为 own-page
  （`page_policy` 归具体模板定——任务模板给的是默认形态，不是强制）。
- **特征模板不校验骨架**：它是片段，被组合展开进 entry；`validate_structure` 只校验
  「标签要求的段落必须都在」（段落契约）。
- **不可直接实例化**：入口限制在 `instantiate` 硬拒；任务实例由组合模板（`tag:"task"`
  + `features:["tst-task@1"]`）创建，id 前缀 `task-`。

### 2.3 `ftl-interactive`（互动）

**来源**：§2.10.3 标签表——互动 → participants 段，依赖话题。

- **参与方参数不落 schema 字段**：「双方/多方」是段落内容（语义），不是结构；写进
  description + skill 钩子。标签准入判据是「有形式后果」（这里是 participants 段）。
- **名单再大是一段**：重档（逐条发言管理）用框架组件 session，不进本模板。

### 2.4 `ftl-survey`（调查）

**来源**：§2.10.3——调查 → survey 段，依赖话题或任务。

- **依赖是 OR**：实现为 `FEATURE_DEPENDS["survey"] = (("topic","task"),)`（组内任一）。
- **登记格式不落 schema**：来源标识/定位/摘要/可信度边界是登记惯例，走 skill；
  schema 只保证 `survey` 段存在（内容可空）。

### 2.5 `ftl-material`（材料）

**来源**：§2.10.3——材料 → materials 段，依赖任意；§3.5 文件分区三档。

- **量少平铺 files/、量大组件**：本模板只保证 materials 引用段；字节落 files/ 或材料库组件，
  本段只做引用与说明（不复制正文）。
- **依赖任意**：无 requires 组（材料可以挂在任何 session 上）。

### 2.6 `cmp-materials`（材料库，组件）

**来源**：§2.10.4「组件 session = 无自身业务身份、有内部自治」+ §2.10.3 文件分区三档之大量档。

- **`component:true`**：身份即模板；卡不存 `lifecycle_inputs`（状态沿 parent 链派生自宿主）。
- **内部自治**：files/（原始字节；量大再下挂子组件）、index.md（索引/摘要）、
  files/network.json（材料间关系）——description 写明用法，宿主只写「材料见 库#FileId」。
- **显式创建**：`sa session add-component <宿主> --template cmp-materials`，不自动铺
  （避免空容器漂移，与 P2.3 init_network 同款纪律）。
- **启用判据（三条同时满足才用组件）**：量大到平铺不可读 + 需按内容逻辑分组 + 不配业务身份；
  少量材料用 `materials` 段落登记即可（§2.10.4）。
- **不是标签**：组件不进 `features` 词汇；它由组件模板铺设，透明于业务视图。

### 2.7 `vtl-view`（视图，entry，P8.1）

**来源**：§2.10.2「视图谱系（view-）：呈」+ §2.10.4「版本化材料库」+ §2.10.8「视图入口模板：
视图定义（目标/受众/传达/重点）+ IR 思路结构 + 输出格式标签族（PPT/HTML/Word）+ 版本化材料库」。

| 来源结构 | 模板 section | page_policy | 说明 |
|---|---|---|---|
| 摘要（受众+重点+节选） | `abstract` | inline | 根页首屏 |
| IR 思路结构 | `body` | inline | 叙事线/证据序/组织方式（可对调）；放思路骨架，不搬上游全文 |
| 视图定义 | `view-definition` | inline | 目标/受众/传达/重点/节选范围（规范化段落，锚点 `{#view-definition}`） |
| 输出格式标签族 | `view-outputs` | inline | PPT/HTML/Word 逐项声明（锚点 `{#view-outputs}`；与 output_registry 同源） |
| 版本化材料库 | `materials` | inline | `required=false`：组件挂载指引，不强制 |
| 归档（多输出多版本） | `archive` | inline | `required=false`，`versioned=true` |

**取舍**：

- **选择性是视图存在的理由**：`view-definition` 必须显式写节选/披露范围；缺省表示「未声明」，
  不表示「全部可披露」。
- **输出格式标签族不是 `features[]` 标签**：特征标签的形式后果是页内规范化段落（`FEATURE_SECTIONS`），
  而输出格式是每次发布的产物类型（一个视图可多输出）。若把 pptx/html/docx 塞进受控标签词汇，
  会污染依赖图并把「模板级声明」误当「实例级选择」。因此模板在 `view-outputs` 段 + `constraints[]`
  声明受控词汇（与 `output_registry.FORMATS` 同源），实例在段内逐项记录；摩擦登记见 DEVIATIONS D-107。
- **根标签只有 `view`**：`lineage_prefix("view") → view-`；输出格式不改变谱系（同一视图多输出）。
- **版本化材料库不预建**：模板只铺 `materials` 指引段；组件用 `sa session add-component` 显式创建
  （避免空容器漂移，同 `cmp-materials` 纪律）。
- **依据链走既有原语**：view 是 session，卡无 `cites` 字段；上游依据用 `sa session cite <view>
  --from <上游> --version vN`（节点级 `forked_from`）。叙事级 `section→view` 的卡级 `cites[]`
  是合法的（view id 前缀解析为 session，落在 `section.allowed_cite_kinds` 内）。

## 3. 段落契约与依赖图（实现口径）

- **段落锚点字面量 = `{#<part>}`**（§2.10.3「block_id 约定字面量方案」）。Plain 页正文是
  Markdown（底座 Plain profile 没有 AST block_id）；锚点以字面量写在段落标题后，
  标题可自定义、锚点不变。Rich 页（未来）的检查同样按 block_id 值匹配，契约不变。
- **依赖图定在代码**：`study_arca/entity/features.py` 的 `FEATURE_DEPENDS`——
  规则的世界归 schema 侧，特征模板只声明 `tag` 引用受控词汇，不重复写依赖（单一事实源）。
- **check 依赖序**：`sa session check` 先验谱系根（互动→话题；调查→话题或任务），
  再查段落锚点存在性；缺席 = warn（「一眼看上去不对」），不是拒绝。

## 4. 交付形态与注册

- 仓内只放定义源文件（本目录，未注册状态）：`<template_id>.<version>.json`，文件名与内容里的
  `id`/`version` 一致。
- 注册是运行时动作：`sa template register <arca> --file ...`（详见 [README.md](README.md)）。
- 注册顺序：先特征后入口（`features` 未注册只 warning，实例化时硬拒）；组件模板随时可注册。
- 防漂移测试：`tests/test_builtin_templates.py`。
