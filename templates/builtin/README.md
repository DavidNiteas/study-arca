# builtin · 首批内置模板（P3.1）

本目录是 **P3.1 首批模板的定义源文件**（`arca.session-template/1`）。它保存的是**未注册状态**的
模板文档，不是某个 arca 的运行时状态——模板要注册进 `<arca>/templates/` 才能被使用
（「先定义再使用」，01 §2.9.1）。

来源与逐模板映射见 [SOURCES.md](SOURCES.md)。

## 清单

| 文件 | id | entity_kind | extends | 用途 |
|---|---|---|---|---|
| `stl-base.1.json` | `stl-base` | session | — | 会话骨架基线（继承用，也可直接实例化） |
| `stl-minutes.1.json` | `stl-minutes` | session | `stl-base@1` | 会议纪要：议题 / 讨论 / 决议 / 行动项 |
| `stl-research-round.1.json` | `stl-research-round` | session | `stl-base@1` | 调研轮次：协议 / 输入 / 讨论执行 / 回答 |
| `stl-consolidation.1.json` | `stl-consolidation` | session | `stl-base@1` | 整理对齐：复盘 / 修正 / 对齐 / 出口决定 |
| `ntl-report-section.1.json` | `ntl-report-section` | section | — | 报告小节 |
| `ntl-report-chapter.1.json` | `ntl-report-chapter` | chapter | — | 报告章（持有小节） |
| `ntl-report-book.1.json` | `ntl-report-book` | book | — | 报告编排（持有章） |

## 注册（运行时，arca 级）

```powershell
$arca = "D:\path\to\my-arca"          # 含 arca.json 的目录
$builtin = "study-arca/templates/builtin"

# 顺序：先父后子（extends），先被引用后引用（sub_template）
foreach ($f in @(
  "stl-base.1.json",
  "stl-minutes.1.json",
  "stl-research-round.1.json",
  "stl-consolidation.1.json",
  "ntl-report-section.1.json",
  "ntl-report-chapter.1.json",
  "ntl-report-book.1.json"
)) {
  sa template register $arca --file "$builtin/$f"
}

# 单级视图（target = arca 目录）：levels=["arca"]、count=7
sa template list $arca
# 两级视图（target = 项目目录）：levels=["project","arca"]
#   count = 7 + 项目级已注册条数；同 id 被项目级遮蔽时 arca 行 shadowed=true
sa template list $project
```

> 注：`template list` 的 `levels` 由 target 决定——arca 目录只有单一 arca 层（实测 `count=7`）；
> 项目目录才是「项目级 → arca 级」两级合并视图（实测本项目无项目级模板时 `count=7`、
> 内置 7 条 `shadowed=false`；在项目级注册 1 条后 `count=8`）。

等价做法：把本目录 `*.json` 全部复制到 `<arca>/templates/`（注册表按
`<id>.<version>.json` 命名识别，随后 `sa template list` 即可见）——**语义等价，但摘要口径不等价**：
`register` 会把模板规范化重写（`json.dumps(..., indent=2)`）后落盘，复制则保留原始字节。两者
`effective_sha256` 不同（实测 `stl-base`：register = `ca1db207…`，直接复制 = `62476147…`），
**换注册方式后既有实例会整批报 `content_drift`**。因此统一走 `sa template register`；已复制过的
环境请保持一种方式，不要混用。

> 升级/覆盖：同 id 同版本必须显式 `--force`；覆盖后**新实例**语义改变，既有实例卡里的
> `template_sha256` 会与当前生效摘要不一致（漂移告警）。同 id 改内容请改 `version`。
>
> **层级遮蔽**：项目级（`<project>/.templates/`）注册同 id 模板会**完全遮蔽** arca 级内置模板
> （近层优先，按整 id 遮蔽）——想用内置版请勿在项目级注册同 id；需要定制请换 id 或先看清
> `sa template list <project>` 的 `shadowed` 列。

## 使用

```powershell
# session 族
sa session new $project --template stl-research-round --title "轮次：XX 机制" --slug "round-xx"
sa session new $project --template stl-minutes        --title "决策会：发布范围" --slug "decide-scope"
sa session new $project --template stl-consolidation  --title "对齐：MVP 结论" --slug "align-mvp"

# 叙事族（报告编排：先建章/节，再在建 book 后用 cites 引用）
sa section new $project --template ntl-report-section --title "小节：成本口径" --slug "cost-basis"
sa chapter new $project --template ntl-report-chapter --title "章：市场结构" --slug "market-structure"
sa book    new $project --template ntl-report-book    --title "报告：XX 市场评估" --slug "market-report"
```

## 冒烟与防漂移

- `tests/test_builtin_templates.py` 直接读取本目录 JSON：逐个 `parse_template` + 骨架校验，
  并在临时 arca → Space → 项目夹具里按 arca 级注册、逐个实例化（四个 `entity_kind` 全覆盖）。
- 模板 JSON 被改坏、`extends` 指向不存在的版本、`SOURCES.md` 漏列模板 → 测试变红。
