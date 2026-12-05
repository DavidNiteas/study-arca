# Templates · 文件与实体骨架

本目录保存 arca / Space / Project 与呈现输出所使用的结构模板。产品级权威关系见 [产品组件与资产](../docs/14-产品组件与资产.md)。

模板是**数据 JSON**，不是代码；未注册不可用，注册后可版本化与组合（`arca.session-template/1`）。模板只提供骨架页、段落占位与技能钩子，不保存真实研究结论。

## 目录

| 目录 | 内容 |
|---|---|
| [builtin/](builtin/) | 新范式首批 10 件：`stp-*` 组合入口、`vtl-*` 视图入口、`tst-*` / `ftl-*` 特征、`cmp-materials` 组件 |
| [archive/](archive/) | A19 退役的 7 个旧模板（堆砌反例存证，不参与注册） |
| [project/](project/) | 存量项目骨架（v0 兼容）；新项目由 `sa project new` 建最小根页 + record.json |
| [report/](report/) | Markdown 报告初稿与 `sa.report-plan/1` 起始结构 |
| [output/](output/) | 输出请求、三种 Output Plan、Render Layout 与登记记录样例 |
| [ppt/](ppt/) | PPT 大纲、设计意图、设计案例记录 |
| [research/](research/) | 关键论文分析与 v0 研究循环记录样例 |
| [synthesis/](synthesis/) | 复盘-对齐轮次、问题、回答、修正和对齐记录样例 |
| [dialect/](dialect/) | 首席研究员级本地方言的起始清单；不进入产品发布历史 |
| [program/](program/) | v0 Program 存量骨架与操作说明（新体系改用 arca / Space） |

`builtin/` 的详细角色、注册顺序与实例化示例见 [builtin/README.md](builtin/README.md)。

## 规则

- 模板只提供结构、字段说明与占位符，不保存真实来源、数字、结论或交付状态。
- 内置模板在 arca 级 `<arca>/templates/` 注册；项目自用模板放项目 `.templates/`。
- 修改实体骨架时必须同步检查 `src/study_arca/templates/`、`session` / `entity` 测试与 [docs/02-项目布局.md](../docs/02-项目布局.md)。
- 每个模板声明 `template_sha256` 与可选 `skills[]`；实例卡钉住 `template_id` / `version` / `sha256`，防止同版本覆盖导致语义漂移。
- 旧 `stl-*` / `ntl-*` 只作机制模板与历史存证；新业务不要基于它们扩展。
- PPT 模板由 [presentation-design 技能](../skills/presentation-design/SKILL.md) 使用；规范和案例入口见 [docs/11-PPT设计方法与模式.md](../docs/11-PPT设计方法与模式.md)。
- 正式报告先用 `sa report init` 建立工作区，再按 [docs/18-报告编排与输出.md](../docs/18-报告编排与输出.md) 填写 ReportPlan。
