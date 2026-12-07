# report · 呈现层工作区

> 这里是**可再生**的呈现产物；冻结交付件在 `deliverables/report/vX/`。

## 文件

| 文件 | 说明 |
|---|---|
| `document.json` | 结构化文档模型：章节、块、引用、层（fact/inference/option） |
| `index.html` | 自包含 HTML（生成物，可离线打开） |
| `report.docx` | Word（生成物，可选） |
| `deck.pptx` | PPT（生成物，可选） |
| `rpt-NNNN/` | 式式独立报告：ReportPlan、来源映射、格式计划、产物和预览 |
| `archive/reports/rpt-NNNN/`（项目根） | 旧版本冷归档与 manifest；zip 默认不入 Git（`report_archive` 模块，独立于 commit 版本链） |

## 规则

- 数字只从 `analysis/findings/facts.json` 取；不在渲染文件里二次录数。
- 每个内容块带 `layer`：`fact` / `inference` / `option`；不放“建议/优先/不做”等方向性内容。
- 引用写成 `[^s-0001]` / `[^f-0001]`，由渲染器解析为可点击链接。
- `report/` 可随时删除重建；确认交付时，把最终文件冻结到 `deliverables/report/vX/` 并写 manifest。

## 当前可用生成命令

```bash
sa render html <project>
sa render docx <project>
sa report init <project> --id rpt-0001 --title "..."
sa report validate <project> --id rpt-0001
sa report build <project> --id rpt-0001 --format html
sa report register <project> --id rpt-0001 --format html
```

`sa report archive` 已弃用（调用即报错）。版本由项目 git 的 commit 表达；报告交付物进 Page 对象区。

正式报告由 `sa report` 系列命令生成并登记输出。根目录 `document.json` 等文件保留给旧 `synthesis build`/`render` 快捷路径；PPT 式式构建走 `sa report build --format pptx` 与 `sa deck preview`。
