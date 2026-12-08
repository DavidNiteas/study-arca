# Study Arca 文档

Study Arca 是一套**研究信息工程**工具：把调研过程中的问题、证据、结论、讨论与交付物
变成可寻址、可引用、可校验、可版本化的记录，再用同一份记录派生报告与呈现。

本目录是随包文档。七篇各管一段，按任务挑一篇读即可。

## 七篇导读

| 文档 | 讲什么 | 什么时候读 |
|---|---|---|
| [00 · 安装与起步](00-安装与起步.md) | 安装、体检、建 arca/Space/Project、模板注册、第一条 session、git 版本链 | 第一次上手 |
| [01 · 核心概念](01-核心概念.md) | arca / Space / Project / 实体 / 模板 / 网络 / **commit 版本** / Page 自持 blob / 引用 | 想弄清「为什么这样组织」 |
| [02 · 项目布局](02-项目布局.md) | 磁盘上的真实文件形态（含 `.git`、`.arca/`、`__files__/objects/`） | 找文件、写脚本、核对形态 |
| [03 · 工作流](03-工作流.md) | 日常循环与常用命令面（按用途分组） | 日常推进研究 |
| [04 · 旧工作区导入](04-旧工作区导入.md) | 把旧格式工作区（`research/cycle.json` 或 synthesis 工作区）导入 arca | 从既有工作区搬家 |
| [05 · blob 分发与 LFS](05-blob分发.md) | 三种 blob 传输模式、`sa blob switch` 迁移、平台前提、诊断与带外拷贝配方 | 换机器拿字节、选择 blob 模式 |

英文版见 `en/README.md`（章节与命令同构）。

## 三条最短路径

1. **从零开一个研究**
   00 → `sa arca init` → `sa space create` → `sa project new` → 注册模板 →
   `sa session new` → `sa network init` → 写正文 → `git commit`。
2. **接手一个进行中的研究**
   01（理解卡、网络与 commit 版本）→ 03（读状态命令）→ `sa project view` 看实体清单 →
   `sa session show` / `sa network show` / `git log` 读在手状态。
3. **把旧工作区搬进来**
   04（识别源工作区 + 三段 API + 三个 CLI 后置动作）→ 导入后用
   `sa project check` 与 `sa migrate verify` 对账。

## 阅读约定

- 命令统一写作 `sa`（长名 `study-arca`；源码态可写 `python -m study_arca`）。
- 所有命令默认输出**单行 JSON 回执**；加 `--json` 只输出机器可读部分（部分命令支持）。
  人读摘要走 stderr 或配合 `--help` 查看字段含义。
- 示例中的 ID 与目录名一律用 `demo-` 前缀虚构（如 `demo-project`、
  `ses-20261130-demo-topic`），不对应任何真实数据。
- 路径含空格时加引号；示例统一用 PowerShell 写法，bash 下把反引号换成 `\` 即可。
- 写操作只走 CLI；手改受管 JSON（卡、`network.json`、`__files__/manifest.json`）会破坏
  哈希，`sa * check` / `sa verify` 会如实报出来。
- **版本 = 项目 git 的每一次 commit**；没有别的版本实体。交付物与引用都钉 commit，
  不再使用 archive/release。
