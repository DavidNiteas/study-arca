# material-mount

**材料挂载惯例**（session ⊕ 材料标签）。适用：session 用到一组外部文件（报告、数据集、
PDF、导出件）。启用材料标签后 schema 只保证页内存在 `{#materials}` 段落；
文件怎么命名、放哪、怎么引用、多到什么时候下挂组件，由本 skill 推荐。

- 形式后果（机器执法）：`materials` 段落（依赖任意）；
- 语义惯例（本 skill）：命名 / 放置 / 引用格式 / 组件分界。

设计来源：01 §2.10.3「文件分区三档」+ §2.10.4「组件 session（材料库）」+
P3.1R 退役表（`extra.*` 登记页是 v0 病复发）。

## 先读哪个 topic

| 你的情形 | 读哪个 |
|---|---|
| 文件放哪、叫什么、多少要下挂组件 | `topics/naming-and-placement.md` |
| `{#materials}` 段怎么写、FileId 怎么引 | `topics/reference-format.md` |
| 想确认「组件 session 是不是该用」 | `naming-and-placement.md` 的三条判据 |

## 核心口径

```text
少量（≲ 数份）  → files/ 平铺，materials 段逐条引用
中量（数十份）   → 前缀命名（临时方案；数百份即不可读，别当长期解）
大量（数百份）   → 组件 session（材料库）：files/ + index.md + files/network.json
```

**files/ 真子目录不可用**（当前后端：files/ 顶层平铺 + basename 匹配是硬约束）。
需要「目录树」时，那棵树就是 session 树：下挂子组件。

## 与其他 skill 的分工

- 来源型材料（检索来的证据）另要登记 `{#survey}` 与 network source 节点 → `skill:survey-log`；
- 组件 session 的规范骨架在 `cmp-materials` 模板里，本 skill 只讲惯例。
