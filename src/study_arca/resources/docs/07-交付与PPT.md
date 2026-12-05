# 07 · 交付与呈现

中文 | [English](en/07-delivery-and-ppt.md)

> 原则：**交付 = 可被引用的归档声明；呈现 = 视图谱系的派生输出。**
>
> 一源三渲染仍然成立，但“源”从单一 `document.json` 上移为**归档切片 + 知识 IR**：报告、PPT、HTML 是同一份已定论内容的不同投影，不得静默改变事实、未知与边界。

## 1. 交付语义：归档声明，不是结题

- 一个 session 的交付动作是**发布归档切片**：`files/archive/vN.json` 不可变，卡 `archive.versions` 追加，同时触发子树快照。
- 归档语义是「这些内容可以拿去用」，不是「生命周期结束」。发布后 session 仍可 active / suspended。
- 支持**部分归档**：`sa session archive <session> --part conclusions` 只发布结论切片，目标 / 进展继续演进，不影响消费者。
- **发布者 / 引用者解耦**：发布者只发新版本；引用者用 `sa session cite <目标> --from <源> --version vN` 引用具体切片，自行决定是否升级。没有强制通知或同步义务。
- **交付物 ↔ 依据自动成立**：视图 session 通过 `cites` 引用上游知识 session，覆盖矩阵与网络天然记录「这份交付建立在哪些结论上」。

## 2. 视图谱系（view-，呈）

视图是面向受众的知识**重组**：有目标、受众、传达重点，可节选、可部分的披露、可对调组织方式。

| 要素 | 内容 |
|---|---|
| 视图定义 | 目标 / 受众 / 传达 / 重点 / 节选范围 |
| 思路结构 | IR（与知识 IR 同源，PPT 的 content ⊕ layout 分离是其实现细节） |
| 输出标签 | PPT / HTML / Word —— 组合式特征，一个视图可多输出 |
| 版本与产物 | 视图 session 下挂**版本化材料库**（组件 session），每版本一个版本 session |

```text
view session（完整业务身份：视图定义 / 目标 / 受众 / 输出标签）
│   IR 文本演进 → 文本域版本链
└── 版本化材料库（组件 session，component:true）
    ├── 版本 session v7.0  ── files/：该版 pptx + previews/
    ├── 版本 session v9.0
    └── 版本 session v11.1 ── 当前 release
归档切片 ──→ 链接当前 release
```

- 同受众迭代 = 同一 view session 的多次输出；目标 / 受众改变 = 新 view session。
- 版本 session 卡记 `previous` 显式血缘；layout-only 演进时可校验 content 未变。
- **入口（1.1.0 / P8.1）**：`sa session new <project> --template vtl-view --title "…" --slug "…"`
  产出 `view-` session（项目根页，或 `--parent <session>` 直接持有）。`view-` 是 session 的
  第三支谱系前缀，与 `ses-`/`task-` 同元类。
- **依据链**：`sa session cite <view> --from <上游 session> --version vN`（节点级 fork）；
  叙事级 section / chapter / book 的卡级 `cites[]` 可直接指向 view（`section→view` 在 rank 表内）。
- **挂载边界**：view 作为业务 session 的物理承载目前只支持「项目根页 / 父 session 下」；
  把 view 目录物理放进 section / chapter / book 目录不是 CLI 能力（P8.1 未实现，见
  DEVIATIONS D-108）。「发布 section 收纳全部视图」用 `section.cites[]` 指向各 view 表达，
  不靠物理嵌套。
- **实现边界（P8.1）**：view 入口模板、`view-` 前缀、输出格式标签族已落地；「报告投影
  形式规范」仍归 P6.2 后续——**view 模板 ≠ report 模板**。当前可运行的呈现链见 §3。

## 3. 呈现与渲染链（当前实现）

```text
知识 IR / 冻结来源
  → ReportPlan（brief / ContentMap / NarrativePlan）
  → ReportDocument（格式中立）
  ├─ DocumentPlan   → DOCX
  ├─ ExperiencePlan → HTML
  └─ DeckPlan + RenderLayout → 原生 PPTX
  → 实际预览与视觉审查
  → outputs/registry.json 登记
```

基础命令（`sa` 是 console 入口，`python -m study_arca` 等价；`scripts/sa.py` 已退役为兼容壳）：

```powershell
sa report init <project> --id rpt-0001 --title "报告标题"
sa report validate <project> --id rpt-0001
sa report document <project> --id rpt-0001
sa report build <project> --id rpt-0001 --format docx|html|pptx
sa report register <project> --id rpt-0001 --format pptx --preview <preview-dir>
sa report status <project>

sa deck convert|validate|build|preview <project> …
sa document convert|validate|build <project> …
sa experience convert|validate|build <project> …
sa render build|html|docx <project>        # 兼容快捷入口
```

- `sa render pptx` 已退役：调用即报错并指向 `sa deck build`，不静默转发。
- 依赖可选分组：`python -m pip install "study-arca[docx]"`、`[pptx]`、`[preview]`；缺依赖给一行提示并返回退出码 2，不 traceback。
- `[preview]` 额外包含 pywin32，用于调用本机 PowerPoint 导出逐页 PNG / PDF / 测量 / 联系表；核心 PPTX 编译不依赖 COM。
- HTML 单文件离线可开、无 CDN；DOCX 的目录更新、脚注与编号限制见 [18](18-报告编排与输出.md)。

## 4. 输出统一登记

所有正式输出登记到项目的 `outputs/registry.json`（`sa.outputs/1` 追加记录），DOCX / HTML / PPTX 同一条契约。

```powershell
sa output init <project>
sa output apply <project> --file outputs.json
sa output status <project>
sa output lint <project>
```

- `output` 记录绑定 report ID、冻结来源、ReportDocument、格式计划、成品与可选预览。
- `review` 记录实际阅读 / 看图后的 `pending | passed | failed`；通过或失败必须引用冻结预览；旧记录可回退到 `output.preview`。
- 输出与审查历史只追加：失败、返修、复验分别追加 review，不覆盖旧记录；新版本新建 output ID。
- 机器测量只能证明产物完整、文字溢出等事实；**实际看图是视觉通过的前置条件**。

## 5. 交付物、发布与压缩

| 层 | 位置 / 动作 | 说明 |
|---|---|---|
| 页内归档 | `files/archive/vN.json` | 结论切片，不可变；引用者按版本消费 |
| 项目交付快照 | `deliverables/`（存量项目） | 冻结内部交付件，带 manifest；新版另起目录 |
| 对外发布 | `publish/vX.Y/` + `publish/release/` | 版本目录只读；`release/` 是整目录副本，不用符号链接 |
| 显式打包 | `sa pack <project> --version vX.Y` | 只有用户明确要求才生成，落 `publish/packed/` |
| 产品发布 | 三 wheel + skill（`build.py release`，开发仓） | 与项目产物发布是两条链，不互相触发 |

- `publish/vX.Y/` 只放成品与说明，不放底稿、脚本、中间图。
- manifest 记录版本、日期、as-of、文件 sha256、复核级别；发布前校验自包含（DOCX/PPTX 无 External rels、HTML 无外部资源）。
- `sa report archive` 与 `sa report archive --verify` 已退役（调用即报错）：版本闭合点改用**快照 + 归档切片**，开发源清理不再单设命令；历史维护使用快照链、`aw gc` 与导出，Git 历史重写仍是独立的显式动作。
- 生成、打包、发布、历史清理是四个不同授权边界；完成报告不等于自动打包。

## 6. 视觉验收

- 逐页实际读取最终预览，检查主次、阅读顺序、连线指向、文字密度、裁切与对比度。
- 每条图形 / 数字可追到 source 或冻结快照；口径与期间放页脚。
- 审查者标明 `self` 或 `independent`；自查不等于独立复核。
- 导出成功、测量为零溢出、`output lint` 全绿，都不能替代「看过图」。

## 7. 交付验收清单

- [ ] 归档切片哈希可校验，引用版本与实际消费版本一致
- [ ] 三种格式的结论、数字、口径一致（同一冻结来源）
- [ ] 每个关键图表可追到 source / fact / 结论节点
- [ ] 无「建议 / 推荐 / 应该 / 必须 / 优先做 / 不做 / Go-No-Go」等方向性表达
- [ ] 选项对称，附条件、资源、时间、风险、反证
- [ ] HTML 单文件离线可开；Word 目录 / 脚注 / 编号正确；PPT 图形语义与全篇节奏通过实际看图
- [ ] `outputs/registry.json` 已登记 output 与 review，预览为最终版本
- [ ] 对外交付前已确认密级与引用许可；打包为显式动作

## 8. 口头简报（10 分钟版）

固定四段：核心发现（2 分钟）→ 关键证据（3 分钟）→ 不确定性与分歧（3 分钟）→ 待决策信息与选项（2 分钟）。从同一份归档切片取材，不另造口径，不替听众做选择。
