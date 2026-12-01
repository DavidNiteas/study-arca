# 命名与放置（files/ 三档）

## 少量：files/ 平铺

- 文件名 = 可读名，保留原扩展名：`fungicide-conflicts.json`、`2026-11-04-three-networks.md`。
- 用**能独立看懂**的名字（脱离上下文也知道是什么）：`report-v6.docx` 优于 `final.docx`。
- 文件名做 **NFC 归一化**（跨平台一致；macOS 会归一化、Windows 不会，NFD 会撞名）。
- 同名不同版本用日期或版本后缀，不覆盖：`snapshot-20261104.json`、`v2/manifest.json`
  → 平铺下写 `manifest-v2.json`。

## 中量：前缀命名（临时）

- 形如 `materials.<原名>` / `<来源族>.<原名>`；用于「几十份、暂时不想开组件」的场景。
- **明确它是临时方案**：几百文件时前缀列表不可读（A19 用户反例否决过前缀命名当长期解）。
  到了这个量级就升级组件，不要靠命名约定硬撑。

## 大量：组件 session（材料库）

三条判据**同时满足**才用组件（A19 §2.10.4）：

1. 量大到平铺不可读（约 30 份以上、或逐条发言/逐份材料列表）；
2. 需要按内容逻辑分组（一份名单装不下）；
3. 该区**不配业务身份**（不是话题/任务、不进归档链、不被单独引用）。

用法（显式创建，不自动铺——避免空容器漂移）：

```powershell
sa session add-component <宿主-session> --template cmp-materials --title "来源材料库" --slug source-library
```

组件内部自治：

```text
材料库/
├── files/            原始字节（平铺；再分区就下挂子组件——目录树=session 树）
├── index.md          自维护索引：每份材料是什么 / 摘要 / 为何相关
└── files/network.json 材料间关系（版本更新、互相矛盾）
```

宿主页只写「材料见 来源材料库#FileId」——**复杂度封在库内**。组件随宿主同步生命周期，
不能单独归档/挂起（对组件的 lifecycle 命令会报错并引导宿主）。

## 反模式

- 建「材料清单页」手工登记（v0 `extra.inputs` 病）：清单就是 `{#materials}` 段或组件
  `index.md`，不要另起一个 Page 当台账。
- 为每个文件建一个子 session：session 是业务身份单位，不是文件夹。
- 把大二进制（PDF/PPT）塞进正文：正文只放引用与说明，字节进 File。
