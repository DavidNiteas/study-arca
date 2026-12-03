# AGENTS · Study Arca 发布工作区

本文件是发布仓的代理入口。发布仓提供稳定的研究标准、模板、工具和技能；它不是框架开发的编辑场所。

## 读什么

| 你要做的事 | 读 |
|---|---|
| 第一次了解系统、按任务选择入口 | `src/study_arca/resources/docs/00-使用指南.md`、`src/study_arca/resources/docs/README.md` |
| 理解专业调研原则与职责 | `src/study_arca/resources/docs/01-调研治理.md` |
| 新建或理解调研项目目录 | `src/study_arca/resources/docs/02-项目布局.md` |
| 录入来源、写结论、判置信度 | `src/study_arca/resources/docs/03-证据与溯源.md` |
| 分析关键文献、解释实验与形成综合判断 | `src/study_arca/resources/docs/13-研究分析与论证.md` |
| 执行五域研究循环 | `src/study_arca/resources/docs/09-专业调研循环.md`、`src/study_arca/resources/docs/04-工作流.md` |
| 代理接手与视觉验收 | `src/study_arca/resources/docs/10-代理工作协议.md` |
| 写报告 | `src/study_arca/resources/docs/05-报告规范.md` |
| 出 PPT、发布或清理历史版本 | `src/study_arca/resources/docs/07-交付与PPT.md`、`src/study_arca/resources/docs/11-PPT设计方法与模式.md` |
| 理解能力边界 | `src/study_arca/resources/docs/12-系统定位与能力管理.md` |
| 理解技能、模板、规范与代码的分工 | `src/study_arca/resources/docs/14-产品组件与资产.md`、`src/study_arca/resources/templates/README.md` |
| 理解工作区类型、本地工单、引用和方言 | `src/study_arca/resources/docs/15-工作区身份工单与方言.md` |
| 执行总结、复盘、对齐或多受众报告 | `src/study_arca/resources/docs/16-复盘对齐与适配输出.md` |
| 组织首席研究员、主代理双身份、研究顾问委员会或研究专员 | `src/study_arca/resources/docs/17-研究协作角色.md` |
| 编排正式报告并输出 DOCX、HTML 或 PPT | `src/study_arca/resources/docs/18-报告编排与输出.md` |

## 中立性

对外研究材料只放事实、推论和对称选项，不替客户决策。使用“建议、推荐、应该、必须、优先做、不做、Go/No-Go”等方向性表达前，必须按 `src/study_arca/resources/docs/01-调研治理.md` 的规则改写。内部倾向与来源、分析分开保存。

## 环境绑定

- 平台：Windows；Python 3.11，命令使用 `python`。
- 工作区根按 `--program`、`SA_PROGRAM_ROOT`、最近祖先 `program.json` 的顺序发现；旧 `work-root/` 与 `workspace/` 仅作兼容。
- 验证：

```powershell
python -m compileall -q src scripts
python scripts/sa.py selftest
python scripts/sa.py lint <project-dir>
```

## 工作区纪律

- Program 是位置由用户选择的独立仓库；产品仓不包含默认 Program，也不把 Program 或成员工作区纳入产品 Git 历史。
- 不修改发布仓中的框架文件来承载单个项目特例。
- 项目专用脚本只调用 `scripts/sa.py` 的公开接口。
- 新研究的问题、轮次、讨论和回答以项目 `research/cycle.json` 为准。
- 现代工作区的类型、工单和方言以 `src/study_arca/resources/docs/15-工作区身份工单与方言.md` 为准；首席研究员级 `dialect/` 不进入产品 Git 或发布包。
- 总结型工作区必须先完成复盘或设计对齐，再由冻结的 knowledge/design baseline 适配输出；认知事件写入 `synthesis/ledger.json`，`sa synthesis alignment` 生成标准对齐记录，正式呈现使用 `sa synthesis build --snapshot`，契约见 `src/study_arca/resources/docs/16-复盘对齐与适配输出.md`。
- 首席研究员拥有目标和最终决定；主代理在复盘时可作为研究助理，在设计时可作为助理研究员。研究顾问只读且可组织委员会，研究专员执行边界明确的一站式任务，权责见 `src/study_arca/resources/docs/17-研究协作角色.md`。
- 对齐后的循环出口由首席研究员决定；代理不得自行选择继续、下钻、暂挂或跳出。父主题可以派生子主题，子轮次必须引用父主题及父快照。
- Synthesis 交互先接住首席研究员的自然口述，主代理复述后再问少量高影响问题；首席研究员可回答不知道或跳过，资料可通过 `brief/inbox/` 或路径交接。代理不得审问式追问或擅自扫描路径。
- 研究和呈现完成不等于打包；只有首席研究员明确要求时才运行 `sa pack`，压缩包只进入项目的 `publish/packed/`。
- 除兼容工作汇总外，正式多受众报告使用 `sa report`；DOCX、HTML、PPT 必须从同一 ReportPlan/ReportDocument 派生，并进入统一输出登记。

## 发布仓边界

- 发布仓内容由开发仓生成；日常开发、实验和内部治理不在本仓进行。
- 修复框架问题或更新规范应回到开发仓，重建后形成新发布快照。
- `RELEASE.json` 是发布来源、版本和文件完整性的机器可读入口。

## 可用技能

- `research-cycle`：专业研究入口，见 `src/study_arca/resources/skills/research-cycle/SKILL.md`；组件关系见 `src/study_arca/resources/docs/14-产品组件与资产.md`。
- `presentation-design`：研究 PPT 的设计、渲染、读图与返修，见 `src/study_arca/resources/skills/presentation-design/SKILL.md`；模板入口见 `src/study_arca/resources/templates/README.md`。
- `workspace-system`：工作区类型、本地工单、引用物化和方言边界，见 `src/study_arca/resources/skills/workspace-system/SKILL.md`。
- `engineering-governance`：开发仓中的工单与角色模型；发布仓的研究项目不自动套用工程工单。

