---
name: research-cycle
description: 在 Study Arca 项目中执行专业调研循环，接手进行中的研究（问题、证据、讨论、结论与归档），补证、分析、讨论回流与可追溯呈现。适用于已有研究项目和新研究轮次，不用于仓级软件开发工单。
---

# 专业调研循环

本 skill 随 Study Arca 包使用，只定义**执行路由与接手协议**；规范真源在 `docs/`，文件骨架在 `templates/`，真实研究数据在 arca 的 Project / session。组件关系见[产品组件与资产](../../docs/14-产品组件与资产.md)。

## 0. 环境自检

1. `sa doctor`：Python / 硬依赖 / console 入口 / 资源完整 / extras / skill 漂移。
2. `sa agent init --target <workspace>`：把本 skill 与 `presentation-design`、`workspace-system` 注入 `<workspace>/.agents/skills/`。
3. 找不到宿主或工具缺失时如实说明，不猜路径、不调用同名其他工具。

## 1. v1 接手协议（接手一个进行中的研究）

> 目标：不依赖旧聊天，从磁盘记录恢复「在回答什么问题、已有什么证据、缺什么、下一步做什么、什么可以交付」。逐步执行，不跳步。

### 1.1 定位容器

- 读 `arca.json` 的 `members`（或从当前目录向上找最近的 `arca.json`）；不要扫描任意目录。
- 在 Space 根页 / `index.md` 找 Project（`p-YYYYMMDD-slug/`），读 `record.json` 与 `index.md`。
- `sa project view <project>`：业务 session 清单、section 与覆盖矩阵；`sa project list <space>` 可列出项目。
- `sa project view` 是**受管写**：会刷新根页实体清单并改变语义哈希——只读理解时读 `record.json` / 首页磁盘态，不要对只读 fixture 跑它。`sa project view --space` 是只读汇总。

### 1.2 读在手状态（按 ID，不按目录名猜）

```powershell
sa session list <project>
sa session show <session>          # 卡（模板/features/parent/cites）、parts 落点、archive 版本、lifecycle、漂移告警
sa session versions <session>      # 归档版本链与 parts 覆盖
sa network show <session>          # 节点/边计数与分布
sa network lint <session>          # 结构错误（error）与开放矛盾（info）
sa network trace <session> --node <node>   # 沿 basis 回溯依据链
```

- 正文读 `index.md`，按 `{#goal}` `{#progress}` `{#conclusions}` `{#survey}` `{#materials}` `{#participants}` 定位；标题可自定义，锚点才是契约。
- 材料看 `files/manifest.json`（路径 + sha256）；网络 `refs.kind=file` 指向同一哈希。
- 归档切片读 `files/archive/vN.json`：`snapshot_id`、`selection`（整/段/节点）、节点与边；vN 不可变。

### 1.2.1 接手时三层状态的读法与优先级

项目卡、session 数量、最近轮次常同时给出相反信号。固定按高层到低层三步读，别从 session 数倒推：

1. **先读项目卡**（`record.json` 的 `lifecycle` / `legacy_status`）：这个项目结束没有。`lifecycle=archived` + `legacy_status=delivered` = 研究已交付。
2. **再读最近轮的 round_close**（对应轮次 `index.md` 的 `{#progress}` 里 `v0 cycle.round_close` 段，或 `{vN}` 归档）：最后一轮做完没有、它明确列出的「未决」是什么。
3. **最后看 session 状态**：`sa project view` 的 `by_lifecycle` 常显示大量 `active`——这些是历史承载，不是待办清单。

- 真实例：`p-20261020-ag-fungicide` 的 `record.json` 是 `lifecycle=archived` / `legacy_status=delivered`，`sa project view` 显示 `active=61` / `archive_versions=0`；最近轮 `task-20261101-cycle-round-r-user-pdf-cases-v1` 的 `{#progress}` 已有 `round_close rc-user-pdf-cases`（「机制研究已完成、修订与发布完成」＋未决项）。
- 结论：项目已收口，61 个 `active` 是历史承载而非授权待办。**不把 active 旧任务当待办逐个执行**；接手动作是先解读「已完成 / 未决」并等首席研究员授权，不自行开轮或选循环出口。

### 1.3 建立「我知道什么 / 我缺什么」

- 已定论：`{#conclusions}` + `structured` 节点；可用版本 = `archive.current`（`vN`）。
- 证据：`source` / `material` 节点与 `basis` 边；沿反向 DAG（结论 → 依据）确认支撑是否完整。
- 未决：`gap` 节点（未来 session 的种子）、`dispute` 节点 + `contradiction` 边（未决冲突）。
- 引用来源：`forked_from`（`project_id` / `network_id` / `session_id` / `node_id` / 可选 `archive_version`）说明「这一版结论从哪里来」。
- 迁移项目注意：`edges=0` 是已登记退化（D2）；需要可追溯性时按 09 §3 补边，不改迁移字节。

### 1.3.1 迁移项目只读导航（网络空边 + 旧证据号）

迁移项目常同时出现：`network.json` 的 `edges=0`（D2 已登记退化，见[专业调研循环](../../docs/09-专业调研循环.md) §9）+ v0 旧证据号（`s-####` 形态，不是新 ID）。此时按 `basis` 沿边追溯走不通，改走「alias → manifest → File 字节」定位，全程只读：

1. 旧号查 alias 表：`<project>/files/legacy-aliases.json`，按 `domain` + `legacy_id` 取 `new_ref`（file_id）。
2. file_id 查页 manifest：`<page>/files/manifest.json` 的 `files[]`，按 `file_id` 取 `path` 与 `sha256`。
3. 读物理文件：`<page>/files/<path>`，其字节 sha256 应等于 manifest 声明。

真实例（杀菌剂 `p-20261020-ag-fungicide`）：

```text
s-0001  →(files/legacy-aliases.json, domain=sources)  new_ref = file_01M8X48TFEAJQR1796AS14P6TE
        →(task-20261026-v0-materials-host/ses-20261026-v0-materials/files/manifest.json)
           path = search__s-0001-frac-code-list-2024__extracted.md
           sha256 = a4c37d7f36baae682cb7f37d047f24fcf105448f08757dae738578565cef0016
        →(同页 files/search__s-0001-frac-code-list-2024__extracted.md)  字节 sha256 对上
```

- 只读定位，不补边、不改迁移字节；需要可追溯性时按 09 §3 新增 `basis` / `contradiction` 边（新增节点/边）。

### 1.4 判定职责与授权

- 对象是话题（`ses-`，谈）/ 任务（`task-`，做）/ 视图（`view-`，呈）中的哪一种；属于调研、分析、讨论、呈现，还是复盘/设计/对齐（[16](../../docs/16-复盘对齐与适配输出.md)）。
- 首席研究员拥有目标与最终决定；代理先复述理解再问少量高影响问题，允许「不知道 / 跳过 / 以后再说」。
- 不擅自改变范围、受众或对外承诺；实质变化形成新版本并等真实批准。**循环出口（继续/下钻/暂挂/跳出）由首席研究员定，代理不自行选择。**
- 不伪造历史批准、复核或看图记录；无回复不等于批准。

### 1.5 最小下一步（写走 CLI）

```powershell
sa session write-body <session> --file body.md [--body-part goal|progress|conclusions|survey|materials|body]
sa session attach <session> <本地文件> --as <落盘名>
sa session new <project> --parent <父 session> --template <模板> --title "…" --slug …
sa network init <session>
sa network add-node <session> --type source|material|structured|session|dispute|gap --label "…" [--props JSON|--props-file] [--refs JSON] [--id n-…]
sa network link <session> --rel basis|contradiction --from-node <结论> --to-node <依据> [--note "…"]
sa network retract <session> --node <node>        # 撤回不删除
sa session archive <session> [--part conclusions] [--nodes …] --note "…"
sa session cite <新 session> --from <源 session> --version vN [--node n-…]
sa session suspend|resume <session> --note "…"
```

- **`new → network init → cite` 三步链**：视图或任一网络 session 新建后网络还不存在，直接 `sa session cite` 会以退出码 2 报「网络不存在」；这不是权限或路径问题，先 `sa network init <session>` 再 `cite`。视图最短链：`sa session new <project> --template vtl-view …` → `sa network init <view>` → `sa session cite <view> --from <上游 session> --version vN` → `sa session write-body <view> --file … --body-part view-definition`（输出格式另写 `view-outputs`）→ `sa session archive <view>`。
- 模板必须先注册（`sa template register`）；组合入口 `stp-task-survey-material`（任务⊕调查⊕材料）、`stp-topic` / `stp-topic-interactive` / `stp-topic-survey`；材料库用 `sa session add-component --template cmp-materials`。
- 一切写走 CLI：不手改卡、`network.json`、切片与正文之外的 JSON。
- v0 存量项目分支：`project.json` + `research/cycle.json` 用 `sa cycle capture|apply|status|lint`；总结型工作区（`project.json`）用 `sa synthesis apply|alignment|snapshot|decision|build`。

### 1.6 交付前验证

```powershell
sa session check <session>     # 卡/manifest 哈希/parts/cites/network/模板漂移/归档链/features/组件
sa network lint <session>      # 结构 error 必须清零；开放矛盾是报告项
sa project check <project>     # 项目级体检
sa lint <project>              # 仅 v0 存量项目
```

内容质量按 [03](../../docs/03-证据与溯源.md) 与 [13](../../docs/13-研究分析与论证.md)：证据等级、口径、反证、冲突、复算、论证桥梁；机器校验通过不等于专业复核通过。

### 1.7 交接回执（本轮结束必写）

- arca / Space / Project 的 ID 或路径；
- 在办 session（`ses-` / `task-` / `view-`）与所属 section / 父 session；
- 最近归档版本（`vN`）与引用版本、开放 `gap`、未决 `dispute`；
- 材料 FileId + sha256、冻结入口；
- 已完成 / 未决 / 下一步，以及能力缺口与限制。

用这些 ID 指向唯一记录，不另抄一份详细状态；不把后续代理需要的信息只留在聊天。

### 1.7.1 无 vN 项目的交接回执填法

迁移项目的 `files/session.json` 里 `archive.versions=[]`（没有任何 `vN`）。报告文件名里的 `v63` 之类是 **v0 版本号**，不是 session 归档版本，别混。回执按实际填：

- **历史交付工件**：填 manifest 文件入口（`file_id` + `sha256`），即 `<page>/files/manifest.json` 里对应产物的 `files[]` 条目；不要编 `vN`。
- **v1 冻结入口**：如实写 `none`（该项目没有 v1 归档切片），不拿 v0 版本号顶替。
- **最近归档版本**：写「无（`archive.versions=[]`）」并注明项目 `lifecycle`；未决照抄最近轮 `round_close` 的「未决」原文，不自行归纳。

## 2. 执行五域

先读[代理工作协议](../../docs/10-代理工作协议.md)，再按工作域读[专业调研循环](../../docs/09-专业调研循环.md)对应段落；它们是权威，本 skill 不复制 schema。

- **立项**：话题 session 正文写目的/读者/问题/范围/截至/验收；用户批准原话冻结为材料。未批准的草案不启动正式轮次。
- **调研**：任务 session 的 `{#survey}` 写检索路径与覆盖；来源登记为 `source` 节点（等级/定位符/发布方/取数时间），材料 `attach` 落 `files/` 并记哈希。
- **分析**：结论进 `{#conclusions}` 与 `structured`；冲突进 `dispute` + `contradiction`；依据用 `basis` 边（结论 → 依据）。关键文献与实验按[13](../../docs/13-研究分析与论证.md)解释问题、设计与对照、观察与推理桥梁。
- **讨论**：子话题 session（`--parent`，`{#participants}`）或 `{#progress}`；引用具体材料哈希/归档版本，不把讨论当来源。
- **呈现**：内容冻结 → 设计意图 → 布局 → 目标软件渲染 → 实际读图 → 按元素 ID 修订 → 重渲染 → 再读图；内容问题回分析，视觉问题留在呈现。PPT 见[11](../../docs/11-PPT设计方法与模式.md)与 [presentation-design 技能](../presentation-design/SKILL.md)；DOCX/HTML 用 `sa document|experience convert|validate|build`，只消费冻结快照或归档切片。

## 3. 输出与边界

- 正式多受众报告用 `sa report`；`sa deck` 负责 DeckPlan/RenderLayout；输出进入统一登记。文字校验不替代看图，self 不冒充 independent。
- 归档与正式发布分开；`sa pack` 只在用户明确要求时执行，产物固定在项目 `publish/packed/`。
- 对外内容保持事实/推论/对称选项；内部讨论与本地材料核对不自动成为外部事实来源。
- 只在已授权范围内推进；独立接手验收必须由实际独立实例完成，自查只算预检。
