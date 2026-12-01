# 从来源到依据（capture → network）

survey 段是台账；network 才是「结论为什么成立」的机器可读结构。推荐五步：

```text
1. 抓取     拿到原始字节（下载 / 复制），记录来源坐标
2. File     字节进 session 的 files/，得到 sha256（材料挂载见 skill:material-mount）
3. survey   在 {#survey} 段登记一行（格式见 register-format）
4. source   在 files/network.json 加 source 节点；props 记来源 id 与路径
5. basis    连边：结论节点 →来源节点（from=结论、to=依据；反向 DAG）
```

## 示例（v0 杀菌剂，真实记录）

```json
nodes:
  n-conclusion-market  structured  "市场口径结论：以 IHS 2019 出厂口径为主锚" (props.part=conclusions)
  n-src-s-0003         source      "IHS Markit 2019 前 45 品种" (props: v0_source_id=s-0003, v0_path=…)
  n-gap-fluconazole    gap         "第 8/12 位中文译名无法对应有效成分" (v0 x-0002 未闭合)
edges:
  basis          n-conclusion-market → n-src-s-0003 / s-0004 / s-0005（口径不同，只作区间参考）
  basis          n-conclusion-species → n-src-s-0003
  contradiction  n-gap-fluconazole ↔ n-conclusion-species
```

- **source 节点只持坐标**：`refs` 可指 `url` / `file`（file 值必须是本 session 子树内
  File 的 sha256）；没有可引用坐标时用 `props` 记来源 id + 路径（v0 迁移常见）。
- **结论节点挂 `props.part`**：部分归档按 `part` 选节点；结论切片要包含依据链，
  `publish --part conclusions` 会自动带 basis 闭包。
- **一次推理操作 = 一个节点或一条边**：不要建「大节点」再事后拆。

## 冲突与缺口

- **两个来源说法不一致**：两个位置节点 + `contradiction` 边；不要只留一个。
  若已裁定谁对，把裁定写成结论节点，并在边 `note` 记依据（例：用户裁定表头错误）。
- **查不到/对不上**：`gap` 节点 + `props.status=open`；别为了「网络完整」硬连 basis。
- **撤回不删除**：来源后来被证伪，用 `retract`（节点保留、`retracted=true`），
  历史边保留由 lint 提示；不要删节点假装没发生过。
- 开放矛盾**不是错误**：lint 单列 `open_contradiction_count`。它的意义就是让你知道
  「还有几处没消解」。
