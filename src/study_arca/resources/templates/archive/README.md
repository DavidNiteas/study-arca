# archive · 旧范式模板存证（P3.1 七件，已退役）

本目录保存 **P3.1 首批 7 个模板的原始 JSON**（`templates/builtin/` 曾放这里）。

**状态：退役存证，不在注册面。** 依据 `_dev/ark-refoundation/01-目标与设计.md` §2.10.7
「旧模板退役表」（P3.1R · A19）：session 业务模板全军解体（按活动名发的文件桶），
report 三级整体下线。

- 注册表只扫 `<arca>/templates/` 与 `<project>/.templates/`；本目录**不被任何运行时扫描**。
- **不要注册本目录的模板**：`stl` 族按旧元类骨架（`body.goal` / `body.progress` /
  `body.conclusions` 为保留字）编写，元类收缩后缺 `body` 骨架会被拒；`ntl` 三件按新骨架
  （abstract+body）**语法上合法**，但属 report 域退役存证（A19 §2.10.7），注册即污染当前
  设计——请勿使用。旧模板仅为「设计过程可追溯」保留原字节。
- 保留原字节是为了「设计过程可追溯」：旧模板的 sections/extension 结构是 P3.1 堆砌反例
  的物证（见 `research/p3-lineage-redesign.md` §七）。

| 文件 | 旧 id | 判决 | 零件去向 |
|---|---|---|---|
| `stl-base.1.json` | `stl-base` | 下线 | 骨架五项=过度设计；默认形态=话题模板 |
| `stl-minutes.1.json` | `stl-minutes` | 解体 | 骨架语义→纪要 skill；actions→skill；open_issues→network gap；会议实录→组合 |
| `stl-research-round.1.json` | `stl-research-round` | 解体 | 调研→话题⊕调查⊕材料+skill；inputs→File+source 节点 |
| `stl-consolidation.1.json` | `stl-consolidation` | 解体 | 对齐→特征组合+skill；snapshots→归档链既有机器 |
| `ntl-report-section.1.json` | `ntl-report-section` | 退役 | report 域整体下线（用户裁定：未到那步） |
| `ntl-report-chapter.1.json` | `ntl-report-chapter` | 退役 | 同上 |
| `ntl-report-book.1.json` | `ntl-report-book` | 退役 | 同上（brief/assumptions 概念留档） |

新范式模板见 [../builtin/README.md](../builtin/README.md) 与
[../builtin/SOURCES.md](../builtin/SOURCES.md)。
