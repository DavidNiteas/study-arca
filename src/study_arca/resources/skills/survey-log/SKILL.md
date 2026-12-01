# survey-log

**调查登记流程**（session ⊕ 调查标签）。适用：围绕一个疑问系统取证——市场口径核对、
文献检索、事实查证。启用调查标签后 schema 只保证页内存在 `{#survey}` 段落；
登记格式与「来源→网络」的走法由本 skill 推荐。

- 形式后果（机器执法）：`survey` 段落 + 依赖「话题 或 任务」；
- 语义惯例（本 skill）：来源登记格式 + 抓取到依据的完整路径。

设计来源：01 §2.10.3（调查=survey 段）+ §2.9.2（network 两类节点/两类边）+
P3.1R 退役表（旧 `stl-research-round.extra.inputs` → **删**：那就是 File + source 节点）。

## 先读哪个 topic

| 你的情形 | 读哪个 |
|---|---|
| 手上有一批来源，要在 `survey` 段写下来 | `topics/register-format.md` |
| 要把来源变成结论的依据（network 节点/边） | `topics/capture-to-network.md` |
| 来源之间有冲突、或查不到 | `topics/capture-to-network.md` 的「冲突与缺口」节 |

## 一句话流程

```text
抓取 → File（字节 + sha256）→ survey 段登记 → network source 节点 → basis 边（结论 → 依据）
```

不跳步：跳过 File 就没有哈希锚点；跳过 survey 段别人不知道你查过什么；
跳过 network 节点，结论在归档切片里就没有依据闭包。

## 与其他 skill 的分工

- 材料（报告、数据集、PDF 原件）怎么放 → `skill:material-mount`；
- 取证型讨论的发言写法 → `skill:interactive-writing`；
- section 级汇总 → `skill:minutes-thread`。
