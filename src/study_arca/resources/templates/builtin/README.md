# builtin · 新范式首批内置模板（P3.1R · A19 谱系落地）

本目录是 **P3.1R 谱系首批模板的定义源文件**（`arca.session-template/1`）。保存的是
**未注册状态**的模板文档，不是某个 arca 的运行时状态——模板要注册进 `<arca>/templates/`
才能被使用（「先定义再使用」，01 §2.9）。

设计权威：`_dev/ark-refoundation/01-目标与设计.md` §2.10 + `research/p3-lineage-redesign.md`。
来源与逐模板取舍见 [SOURCES.md](SOURCES.md)；旧范式 7 模板的存证见
[../archive/README.md](../archive/README.md)。

## 前缀表

| 前缀 | 角色 | 用途 |
|---|---|---|
| `stp-` | entry（话题谱系入口） | 话题 session（`ses-`），骨架三件全 inline |
| `vtl-` | entry（视图谱系入口） | 视图 session（`view-`），视图定义 + IR 正文 + 输出格式标签（P8.1） |
| `tst-` | feature（任务谱系根标签） | 任务三段（goal/progress/conclusions），组合进 entry |
| `ftl-` | feature（特征标签） | 互动 / 调查 / 材料（各自规范化段落） |
| `cmp-` | component（组件 session） | 材料库等；`component:true`，随宿主 |
| `stl-` / `ntl-` | 旧范式前缀 | **已退役**，只留形态兼容以便 `templates/archive/` 存证解析 |

注册规则把前缀与角色互锁（`stp-`/`vtl-`→entry、`tst-/ftl-`→feature、`cmp-`→component），
防止「换个前缀就绕开入口/组件限制」。

## 清单

| 文件 | id | 角色 / 标签 | 段落契约 | 说明 |
|---|---|---|---|---|
| `stp-topic.1.json` | `stp-topic` | entry / topic | 骨架 abstract+body（archive 可选） | 话题：一次疑问及其定论的实录；全 inline 单页、零 extra |
| `vtl-view.1.json` | `vtl-view` | entry / view | + `view-definition` / `view-outputs` | 视图：面向受众的知识重组（P8.1 第三谱系；输出标签族 PPT/HTML/Word） |
| `stp-topic-interactive.1.json` | `stp-topic-interactive` | entry / topic | + `participants` | 话题 ⊕ 互动（P3.3 W5 常用组合入口） |
| `stp-topic-survey.1.json` | `stp-topic-survey` | entry / topic | + `survey` | 话题 ⊕ 调查（P3.3 W5；v0 调研轮次可直接落） |
| `stp-task-survey-material.1.json` | `stp-task-survey-material` | entry / task | + `goal`/`progress`/`conclusions`/`survey`/`materials` | 任务 ⊕ 调查 ⊕ 材料（P3.3 W5；P4.2 迁移主力） |
| `tst-task.1.json` | `tst-task` | feature / task | `goal` / `progress` / `conclusions` | 任务三段；不能直接实例化 |
| `ftl-interactive.1.json` | `ftl-interactive` | feature / interactive | `participants` | 互动（依赖话题） |
| `ftl-survey.1.json` | `ftl-survey` | feature / survey | `survey` | 调查（依赖话题或任务） |
| `ftl-material.1.json` | `ftl-material` | feature / material | `materials` | 材料（依赖任意） |
| `cmp-materials.1.json` | `cmp-materials` | component | — | 材料库组件（files 分区 / index 自治 / 内部 network） |

> 三件组合入口（`stp-topic-interactive` / `stp-topic-survey` / `stp-task-survey-material`）
> 是 **entry 角色**，前缀互锁只看角色（`stp-` → entry）；实例 id 前缀由根标签派生
> （`tag: topic` → `ses-`，`tag: task` → `task-`，`tag: view` → `view-`）。模板可选
> `skills[]` 字段声明机器可读的 skill 钩子（与 description 里的 `skill:<name>` 字符串
> 双写过渡，P3.3 W10）。

## 组合索引（怎么用特征）

具体业务模板 = 一个 entry 模板 + `features[]` 特征模板清单。组合**不是继承**：
实例化时把各特征模板的 sections 并进生效集（同 part 由入口模板覆盖，其余追加），
卡里 `features` 记录展开后的标签清单。

示例（项目级或 arca 级注册；`features` 引用 `id@version`，实例化时硬拒不可解析引用）：

```json
{
  "schema": "arca.session-template/1",
  "id": "stp-topic-material-survey",
  "name": "带料调研话题",
  "description": "话题 ⊕ 调查 ⊕ 材料：一次取证型讨论。",
  "version": "1",
  "entity_kind": "session",
  "role": "entry",
  "tag": "topic",
  "features": ["ftl-survey@1", "ftl-material@1"],
  "sections": [
    { "part": "abstract", "required": true, "page_policy": "inline" },
    { "part": "body", "required": true, "page_policy": "inline" }
  ]
}
```

任务实例同理：`tag: "task"` + `features: ["tst-task@1", ...]`（`task` 标签让实体 id
前缀变成 `task-`）。任务特征模板本身**不可**直接实例化。

## 注册（运行时，arca 级）

```powershell
$arca = "D:\path\to\my-arca"          # 含 arca.json 的目录
$builtin = "study-arca/templates/builtin"

# 顺序：先被引用后引用（features 的目标先注册；未注册只 warning，实例化时硬拒）
foreach ($f in @(
  "ftl-interactive.1.json",
  "ftl-survey.1.json",
  "ftl-material.1.json",
  "tst-task.1.json",
  "stp-topic.1.json",
  "vtl-view.1.json",
  "stp-topic-interactive.1.json",
  "stp-topic-survey.1.json",
  "stp-task-survey-material.1.json",
  "cmp-materials.1.json"
)) {
  sa template register $arca --file "$builtin/$f"
}

sa template list $arca          # count=10
```

> 等价做法：把本目录 `*.json` 全部复制到 `<arca>/templates/`。但 `register` 会规范化重写
> 字节，两者 `effective_sha256` 不同——**不要混用**（混用会让既有实例整批 `content_drift`）。

## 使用

```powershell
# 话题
sa session new $project --template stp-topic --title "话题：如何选底座" --slug "choose-base"
# 视图（P8.1）：面向受众的重组交付（view- 前缀由根标签派生；输出格式见页内 view-outputs 段）
sa session new $project --template vtl-view --title "视图：机制研究脉络（入门者）" --slug "mech-primer"
# 版本化材料库：视图下挂组件（显式创建，不自动铺）
sa session add-component <视图 session 目录> --template cmp-materials --title "版本化材料库" --slug "releases"
# 组合索引：任务 ⊕ 调查 ⊕ 材料（P3.3 W5 内置组合入口，开箱即用）
sa session new $project --template stp-task-survey-material --title "带料调研" --slug "survey-1"
# 或：话题 ⊕ 互动 / 话题 ⊕ 调查（同样开箱即用）
sa session new $project --template stp-topic-interactive --title "访谈" --slug "talk-1"
sa session new $project --template stp-topic-survey --title "取证" --slug "probe-1"
# 组件：材料库挂在宿主下（显式创建，不自动铺）
sa session add-component <宿主 session 目录> --template cmp-materials --title "材料库" --slug "library"
```

标签的形式后果（段落锚点 `{#participants}` / `{#survey}` / `{#materials}` /
`{#goal}` / `{#progress}` / `{#conclusions}` / `{#view-definition}` / `{#view-outputs}`）
由 `sa session check` 按依赖序验证：打互动 → 先验话题，再查 participants 段；内容可空，
标记缺席才 warn。

> 输出格式标签族（PPT/HTML/Word）**不是** `features[]` 特征标签：特征标签的形式后果是
> 页内规范化段落，而输出格式是「每次发布的产物类型」，由 `view-outputs` 段逐项声明、
> 与 `output_registry.FORMATS`（pptx/html/docx）同源。视图的根标签只有 `view`（派生
> `view-` 前缀），输出格式不改变实体谱系。

## 冒烟与防漂移

- `tests/test_builtin_templates.py` 直接读取本目录 JSON：逐个 `parse_template` + 角色/段落
  契约校验，在临时 arca → Space → 项目夹具里按 arca 级注册、实例化话题、组合展开、
  组件挂载，并断言 `templates/archive/` 不被注册表加载。
- 模板 JSON 被改坏、`features` 指向不存在的版本、`SOURCES.md` 漏列模板 → 测试变红。
