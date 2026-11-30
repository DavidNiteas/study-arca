# 框架实现偏离登记

本文件记录 `study_arca` 实现相对设计权威（`_dev/ark-refoundation/01-目标与设计.md`、
`02-施工路线图.md` 各批任务书）的**有意偏离**：即「代码这么做，设计权威没这么写」的地方。
每条给理由与验证锚点，便于后续批次与迁移器复审。

范围：只登记**实现层**偏离（路径形状、schema 可选键、冻结范围、流程口径）。产品文档
偏差（`docs/` 与实现不同步）归 P6.1 文档翻新，不在此登记。

## P2.4 归档批（2026-11-30，commit `41a8c8c` 起）

### D-1 切片落点 `files/archive/vN.json`（任务书写 `archive/vN.json`）

任务书原写法是在 session Page 目录里开一个可见的 `archive/` 子目录放切片。
**实际**：`<session>/files/archive/vN.json`。

理由：承载层把 Page 目录里的**每个可见子目录**都当 Page 扫（缺 `page.json` 即
`missing_page_meta`，整棵 Space 不可用），而 `files/` 下的子目录被扫描显式跳过。语义不变
（仍是 session Page 组内的附属文件、不可变链），只是物理路径形状变了；承载层
`fsops.write_guarded(if_match_sha256=MATCH_ABSENT)` 的文档本就写着「归档切片的只创建一次语义」。

锚点：`tests/test_session_archive.py::SliceShapeTests`、`test_project_sidecar.py`。

### D-2 卡 `archive` 索引增可选 `parts` 键

`arca.session/1` 的 `archive` 从 `{current, versions}` 扩为 `{current, versions, parts?}`，
`parts = {vN: null | ["body.conclusions", …]}` 记录每版覆盖范围（`null` = 整归档）。

理由：任务书要求「parts 字段记录每版覆盖范围」，让 `sa session versions` 不读切片就能看
覆盖范围。0.x 阶段直接加可选键、不 bump schema；缺省键的旧卡照常合法。

锚点：`tests/test_session_card.py`、`test_session_archive.py::VersionChainTests`。

### D-3 `forked_from` 增可选第五键 `archive_version`

P2.3 的 `forked_from` 四字段（`project_id/network_id/session_id/node_id`）保持必填不变；
从归档切片 fork 时**追加**可选键 `archive_version`（`vN`），记录「引了哪个版本」。

理由：引用者引用的是**具体版本**（01 §2.9.1 解耦语义）；不记版本则「cite v1」与「cite v2」
在网络上不可区分。老网络（无此键）照常合法（`FORKED_FROM_OPTIONAL_KEYS`）。

锚点：`tests/test_session_archive.py::CitationTests`、`test_network_model.py`。

### D-4 卡增可选 `template_sha256`（承接 P2.2 初审 P3-1）

白名单拆为 `CARD_REQUIRED_KEYS` + `CARD_OPTIONAL_KEYS`；新卡一律带（模板文件字节 sha256，
算不出时 `null`），老卡缺键读容忍。不 bump schema。

理由：任务书⑤指定；同版本 `--force` 覆盖后，既有实例靠它检出「钉住的模板已不是当初那份」。
没有它，「新实例语义漂移」对老实例是不可见的。

锚点：`tests/test_template_sha256.py`。

### D-5 切片 `edges[]` 同时冻结 `contradiction`

任务书只点名「basis 边冻结」；实现在 `edges[]` 里同时保留 `contradiction` 边。

理由：冻结副本必须**语义完整**——只冻结支持关系会把「有争议的结论」呈现为定论，消费方
据此推理会得出错误结论。`basis` 仍是反向 DAG 的唯一约束对象（contradiction 不参与成环判定，
与 P2.3 同口径）。

锚点：`tests/test_session_archive.py::SliceShapeTests`。

### D-6 提交分块按文件归属落地（流程口径，非 schema）

任务书建议 `①②③ / ④ / ⑤ / ⑥` 四块；实际四块按**文件归属**拆：
`9ae4fe5`（①②③，含 refs/card/network 的 schema 演进）、`1fd744e`（⑥ CLI）、
`8fa2be5`（④ 侧车）、`41a8c8c`（⑤ 其余文件）。

理由：`refs.py` / `card.py` / `cli.py` 同时承载多块改动，同一文件无法在多个 commit 里重复
首次落地；按「文件在哪个主题里首次必要」归属，保证每个 commit 可独立构建与测试。

### D-7 本批未触碰 `_dev/`、`docs/`、`workspace_backup_v0/`、`work-root/`

任务书红线；偏离清单因此落在本仓根级 `DEVIATIONS.md`（而非开发仓 `_dev/03`），
由经理转记或迁移到工单体系。

理由：遵守「不碰 `_dev/`」红线；偏离事实属实现侧，随源码仓走比随工单走更不易丢失。
