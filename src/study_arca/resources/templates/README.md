# Templates · 文件与实体骨架

本目录保存 arca / Space / Project 与呈现输出所使用的结构模板。模板是产品包内资源；sa docs export 可导出到用户目录。

模板是**数据 JSON**，不是代码；未注册不可用，注册后可版本化与组合（`arca.session-template/1`）。模板只提供骨架页、段落占位与技能钩子，不保存真实研究结论。

## 目录

| 目录 | 内容 |
|---|---|
| [builtin/](builtin/) | 新范式首批 12 件：`stp-*` 组合入口、`vtl-*` 视图入口、`tst-*` / `ftl-*` 特征（含 `ftl-app` / `stp-app`）、`cmp-materials` 组件 |
| [archive/](archive/) | 7 个旧模板存证（堆砌反例，不参与注册） |
| [project/](project/) | 存量项目骨架（旧格式兼容）；新项目由 `sa project new` 建最小根页 + __record__.json |
| [report/](report/) | Markdown 报告初稿与 `sa.report-plan/1` 起始结构 |
| [output/](output/) | 输出请求、三种 Output Plan、Render Layout 与登记记录样例 |
| [ppt/](ppt/) | PPT 大纲、设计意图、设计案例记录 |
| [research/](research/) | 关键论文分析与研究循环记录样例 |
| [synthesis/](synthesis/) | 复盘-对齐轮次、问题、回答、修正和对齐记录样例 |
| [dialect/](dialect/) | 首席研究员级本地方言的起始清单；不进入产品发布历史 |
| [program/](program/) | Program 存量骨架与操作说明（新体系改用 arca / Space） |

`builtin/` 的详细角色、注册顺序与实例化示例见 [builtin/README.md](builtin/README.md)。

## 规则

- 模板只提供结构、字段说明与占位符，不保存真实来源、数字、结论或交付状态。
- 内置模板在 arca 级 `<arca>/templates/` 注册；项目自用模板放项目 `.templates/`。
- 修改实体骨架时必须同步检查 `src/study_arca/templates/` 与 `session` / `entity` 测试。
- 每个模板声明 `template_sha256` 与可选 `skills[]`；实例卡钉住 `template_id` / `version` / `sha256`，防止同版本覆盖导致语义漂移。
- 旧 `stl-*` / `ntl-*` 只作机制模板与历史存证；新业务不要基于它们扩展。
- PPT 模板由 [presentation-design 技能](../skills/presentation-design/SKILL.md) 使用。
- 正式报告先用 `sa report init` 建立工作区，再填写 ReportPlan。
