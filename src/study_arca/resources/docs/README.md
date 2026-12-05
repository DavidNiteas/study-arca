# Study Arca 文档中心

中文 | [English](en/README.md)

这里是面向人的文档入口，也是产品规范的权威索引。第一次使用先读 [00 · 使用指南](00-使用指南.md)；需要精确字段、身份边界或交付规则时，再进入对应规范。

## 先选你的入口

| 你现在的任务 | 从这里开始 |
|---|---|
| 第一次了解 Study Arca | [00 · 使用指南](00-使用指南.md) |
| 建 arca / Space / Project，或读懂目录 | [02 · 项目布局](02-项目布局.md)、[15 · 身份、工单与方言](15-工作区身份工单与方言.md) |
| 做外部调研 | [09 · 专业调研循环](09-专业调研循环.md)、[03 · 证据与溯源](03-证据与溯源.md) |
| 分析关键材料并形成判断 | [13 · 研究分析与论证](13-研究分析与论证.md) |
| 整理当前工作、复盘或设计 | [16 · 复盘、设计、对齐与适配输出](16-复盘对齐与适配输出.md)、[17 · 研究协作角色](17-研究协作角色.md) |
| 编排正式 DOCX / HTML / PPT | [18 · 报告编排与输出](18-报告编排与输出.md) |
| 设计或修改研究 PPT | [11 · PPT 设计方法与模式](11-PPT设计方法与模式.md)、[呈现案例库](presentation/README.md) |
| 归档、交付、打包或发布 | [07 · 交付与呈现](07-交付与PPT.md) |
| 管理多个项目或引用归档 | [15 · 身份、工单与方言](15-工作区身份工单与方言.md) |
| 理解技能、模板、代码和产品资产 | [14 · 产品组件与资产](14-产品组件与资产.md)、[12 · 系统定位与能力管理](12-系统定位与能力管理.md) |
| 接续一个已有代理会话 | [10 · 代理工作协议](10-代理工作协议.md) |
| 创建或编辑正式 Word 报告 | [05 · 报告规范](05-报告规范.md)、[18 · 报告编排与输出](18-报告编排与输出.md) |

## 系统在做什么

```text
arca（根容器：arca.json + members）
  └─ Space（书架：根页即索引）
       └─ Project（Page 子树 + record.json）
            ├─ ses-*   话题 session（谈）
            ├─ task-*  任务 session（做；goal/progress/conclusions）
            ├─ view-*  视图 session（呈；定义 + IR + 输出标签）
            ├─ files/  材料字节 + manifest（attach 登记 sha256）
            └─ network 推理网络（basis / contradiction / gap / fork）
```

- arca 只登记成员；Space 是书架；Project 才是事实、材料、结论与交付的归属单元。
- session 元类 = 摘要 + 正文 + 归档（可选）；归档是可演进版本切片，不是结题。
- 组件 session（`component:true`）继承宿主身份，在业务视图与覆盖矩阵中透明。
- 标签是组合而非继承：互动 / 调查 / 材料 / 纪要按段落契约落位，标题可自定义、`block_id` 锚定。
- 正式输出与交付必须能追回归档切片或冻结快照；PPT 保留可编辑原生对象并经过实际渲染验收。

## 规范权威表

冲突时以本表列出的文件为准：左侧为权威规范，技能、模板和 CLI 应服从并指向它。

| 文件 | 回答的问题 | 变更方式 |
|---|---|---|
| [`00-使用指南.md`](00-使用指南.md) | 第一次从哪里开始、任务如何串联 | 随产品入口变化更新 |
| [`01-调研治理.md`](01-调研治理.md) | 研究原则、职责、质量、中立性 | 框架工单 |
| [`02-项目布局.md`](02-项目布局.md) | arca / Space / Project / session 目录契约、命名和落盘纪律 | 框架工单 |
| [`03-证据与溯源.md`](03-证据与溯源.md) | 来源、claim/fact/conflict、证据等级与置信度 | 框架工单 |
| [`04-工作流.md`](04-工作流.md) | 五域循环、讨论回流、补证与交接 | 框架工单 |
| [`05-报告规范.md`](05-报告规范.md) | 报告结构、引用、行文和置信度表达 | 框架工单 |
| [`06-数据源地图.md`](06-数据源地图.md) | 数据源路由、能力边界与已知坑 | 随数据源变化更新 |
| [`07-交付与PPT.md`](07-交付与PPT.md) | 归档声明、视图谱系、渲染链、输出登记、打包与发布 | 框架工单 |
| [`08-调研军火库.md`](08-调研军火库.md) | 可接入搜索 / 抓取 MCP 目录 | 随接入变化更新 |
| [`09-专业调研循环.md`](09-专业调研循环.md) | 研究五域在 session / network / 归档中的落点、关闭与交接（v0 记录契约留作存量解释） | 框架工单 |
| [`10-代理工作协议.md`](10-代理工作协议.md) | 代理接手、视觉检查与交接 | 框架工单 |
| [`11-PPT设计方法与模式.md`](11-PPT设计方法与模式.md) | 内容关系、设计意图、构图、读图返修与案例沉淀 | 框架工单 |
| [`12-系统定位与能力管理.md`](12-系统定位与能力管理.md) | 三层库、工作流、技能、工具与环境的职责边界 | 框架工单 |
| [`13-研究分析与论证.md`](13-研究分析与论证.md) | 从问题、实验、观察和边界形成判断 | 框架工单 |
| [`14-产品组件与资产.md`](14-产品组件与资产.md) | 规范 / 技能 / 模板 / 代码四分工、包内 resources 与 forge 收集 | 产品或开发工单 |
| [`15-工作区身份工单与方言.md`](15-工作区身份工单与方言.md) | arca / Space / Project / session 身份、任务 session、材料引用与方言 | 框架工单 |
| [`16-复盘对齐与适配输出.md`](16-复盘对齐与适配输出.md) | 复盘、设计、对齐与冻结在 session 中的落点；`sa.synthesis/1` 存量契约 | 框架工单 |
| [`17-研究协作角色.md`](17-研究协作角色.md) | 首席研究员、主代理双身份、研究顾问委员会和研究专员 | 框架工单 |
| [`18-报告编排与输出.md`](18-报告编排与输出.md) | ReportPlan、ContentMap、NarrativePlan、ReportDocument 与多格式输出 | 框架工单 |

## 快速命令地图

`sa` 与 `study-arca` 是同一 console 入口；源码态可用 `python -m study_arca` 等价调用。`scripts/sa.py` 已退役为兼容壳。

```powershell
# 安装与自检
sa doctor
sa docs export <dir>
sa agent init --target <workspace>
sa skill inject <name> --from study_arca --target <workspace>

# 容器与项目
sa arca init <dir> --name <name>
sa space create <arca> --name <space>
sa project new|list|index|view|check|coverage ...

# session / 模板 / 网络
sa template register|list ...
sa session new|list|show|attach|write-body|archive|versions|cite|suspend|resume|check ...
sa section|chapter|book new|show|archive|cite|check ...
sa network init|add-node|link|retract|show|lint|trace|fork ...

# 迁移（v0→v1）
sa migrate verify <report.json>        # scan/plan/apply 由 study_arca.migrate API 执行
sa migrate fold|repair-aliases <space|project> ...   # preserved 字节折叠/回填、悬空 alias 修复

# 报告与输出（当前可运行链）
sa report init|validate|document|build|register|status ...
sa deck convert|validate|build|preview ...
sa document|experience convert|validate|build ...
sa output init|apply|status|lint ...
sa render build|html|docx ...          # 兼容快捷入口

# v0 存量能力
sa cycle|source|lint|research-ir|synthesis|work|ref|dialect|program|pack ...
```

各命令参数以 `sa <command> --help` 为准。弃用入口（`sa new`、`program init`、`report archive`、`render pptx` 等）要么转发并提示，要么硬失败并给替代说明，不做静默转发。

## 文档层级

1. **使用指南**：帮助选择入口，不复制权威细节。
2. **权威规范**：定义业务契约、字段、身份和交付质量。
3. **代理技能**：定义某类任务的执行路由和最小检查，不复制规范全文（`resources/skills/`）。
4. **模板与案例**：提供骨架或有边界的经验，不保存当前研究事实（`resources/templates/`）。
5. **arca / Project**：真实来源、工作状态、输出与归档记录。

`docs/legacy/` 只保留旧契约与迁移参考，不作为当前实现依据。

## 语言边界

- 面向人类的使用指南、业务规范和呈现案例提供中英双轨版本；中文是规范冲突时的权威文本。
- `AGENTS.md`、`resources/skills/` 技能和 [10 · 代理工作协议](10-代理工作协议.md) 面向代理，只使用中文，不提供英文伴生版本。
- 面向代理的内容不得为了“双语完整”机械复制英文版本；若内容同时面向人类与代理，应拆分职责后再分别选择语言策略。

## 维护规则

- 新增或修改功能时，同时检查本页入口、对应权威规范、技能、模板和 CLI 帮助。
- 文档中的路径、命令和实现状态必须与当前产品树一致；失效条目当场修正。
- 发布案例必须去项目化，移除项目名、业务对象、版本统计、本地路径、人员信息和未授权截图。
- 硬约束应尽量对应 `sa ... check/validate`、schema 校验或人工检查单；只有口号没有检查路径的内容，应标为建议。
- 文档位于包内 `src/study_arca/resources/docs/`；仓根不再保留副本。

## 与工程治理内核的关系

- `engineering-governance` 管理工作区的开发工单和角色模型。
- 它不替代专业研究、Synthesis 或报告编排的业务契约。
- 开发仓内部工单不进入产品文档或产品 Git 历史。
