# Study Arca

**研究信息工程工具**：把调研中的问题、证据、结论与交付物变成可寻址、可引用、可校验、
可版本化的记录，再用同一份记录派生报告与呈现。

- **一个容器三层结构**：arca（根）→ Space（承载单元）→ Project（研究项目）→ 实体。
- **写只走 CLI**：建、写、挂材料、连依据、归档、引用都有命令；受管 JSON 手改会报漂移。
- **发布 = 不可变切片**：`vN` 切片带快照凭证与节点闭包，引用者钉具体版本。
- **可选呈现链**：同一份记录派生 DOCX / HTML / 原生 PPTX，附读图复核记录。

## 安装

```powershell
python -m pip install "study-arca[docx,pptx,preview] @ git+https://github.com/DavidNiteas/study-arca.git"
sa doctor
```

需要 Python 3.11+；发布不走 PyPI，从 Git 源安装。`preview`（读图预览）在 Windows 下
另需 PowerPoint。

## 最小示例

```powershell
sa arca init .\demo-arca --name demo-arca
sa space create .\demo-arca --name research
sa project new .\demo-arca\research --title "示例调研" --slug demo-project

# 注册一个入口模板（内置模板在包内 resources/templates/builtin）
sa template register .\demo-arca --level arca --file "<builtin>\stp-topic.1.json"

sa session new .\demo-arca\research\p-<日期>-demo-project `
  --template stp-topic --title "示例话题" --slug demo-topic
sa network init <session>
sa network add-node <session> --type structured --label "核心结论（示例）"
sa session write-body <session> --file body.md --body-part body
sa session archive <session> --note "首版发布"
```

## 文档

随包文档在 `src/study_arca/resources/docs/`；`sa docs export <dest>` 导出后阅读
（英文版在同目录 `en/`）。

| 文档 | 内容 |
|---|---|
| 00 · 安装与起步 | 安装、体检、建容器、第一条 session、模板注册 |
| 01 · 核心概念 | 容器、实体、模板、网络、归档、引用 |
| 02 · 项目布局 | 目录形态、文件职责、模板骨架对应 |
| 03 · 工作流 | 五域循环与按用途分组的命令面 |
| 04 · 旧工作区导入 | 旧格式工作区的扫描、方案、落盘与折叠 |

## 边界

- 不提供聊天窗口、编辑器或研究台；自然语言交互与文件操作由宿主代理软件承担。
- 不自动同步远端、不自动推送、不自动打包——都需要显式命令。
- 机器校验通过不等于专业复核通过：证据等级、口径、反证与论证仍由研究者判断。

## 许可

MIT
