# tools · 本项目专用代码

放本次研究独有的脚本、配置、prompt、临时清洗逻辑。

规则（见 `docs/02-项目布局.md` §9）：

- 只依赖 `sa` 的公开子命令，不 import `src/study_arca` 内部模块。
- 每个脚本顶部注明：用途、输入、输出、作者、日期。
- 被第二个项目复用 → 开仓级工单收进 `src/study_arca/`（能力）或 `src/study_arca/resources/skills/`（语义惯例），此处只留薄封装。

新体系项目：脚本的研究目的和输入输出通过 session 正文、network 节点与 `files/manifest.json` 登记；不要求补建工程四件套。存量项目仍可在旧 `_dev/04` 留历史记录。
