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

## P2.5 叙事元类最小框架（2026-11-30）

### D-1 叙事实体落点 = 项目根页下的一级实体（与 session 同层）

任务书建议口径，实施确认：`<project>/<sec-…|ch-…|bk-…>/`，不是任何 session 的子树。
叙事级卡**没有 `parent` 字段**（不支持嵌套持有）——四级同构的是「摘要 + 正文 + 归档 +
迷你网络」，不含 session 特有的嵌套持有语义。

理由：叙事实体引用跨项目 session（A18 允许），不属于任何单个 session 的子树；
与既有目录扫描兼容（`iter_entity_dirs` 按本级卡文件名识别，session 扫描不误伤叙事目录，
项目枚举只认 `record.json`）。

锚点：`tests/test_narrative_entity.py::NarrativeInstantiateTests`、
`tests/test_refs.py`（`iter_session_dirs` 行为不变）。

### D-2 网络/切片宿主字段沿用 `session_id` 名，值域放宽到四级

`network.json` 与 `arca.archive/1` 的宿主字段名仍叫 `session_id`（P2.3/P2.4 公开面不破），
**语义 = 宿主实体 id**，值域放宽为 `ses-/sec-/ch-/bk-`；切片另加**可选** `entity_kind`
（缺省 = session，老切片照常可读）。`network_id` 派生统一走
`refs.network_id_for_entity`（`network_id_for_session` 保留为窄化别名）。

理由：改名会破坏 P2.3/P2.4 已闭合的 schema 与所有既有网络/切片；0.x 阶段以「字段名不变 +
值域加法」达成四级复用，代价是字段名与语义不完全对齐（如实登记）。

锚点：`tests/test_narrative_archive.py`、`tests/test_narrative_network.py`、
`tests/test_network_model.py`（既有断言全绿）。

### D-3 叙事级网络节点复用 `structured` 类型 + `refs.kind=section/chapter/book`

P2.3 的节点类型是**闭集**（`base` 三类 + `logic` 三类），本批**不扩类型集**（避免已闭合
校验面变化）；叙事级节点用 `type=structured`（结构化对象）+ `refs` 指向下级实体。
`refs.kind` 做加法：新增 `section` / `chapter` / `book`（老网络不受影响）。

理由：节点语义由 `refs.kind` 精确表达（「节点=下级实体引用」），类型集保持 P2.3 定稿；
若未来业务需要独立类型，属 P3.0 统一模板层/业务类型学的范围。

锚点：`tests/test_narrative_network.py::MiniNetworkTests`、
`tests/test_network_model.py::test_node_types_are_closed_set`（未改动）。

### D-4 模板机器留在 `session` 包，用 `entity_kind` 声明级别（P3.0 已消解）

P2.2 的模板机器（`session/template.py` + `session/registry.py`）仍是唯一实现；新增
可选字段 `entity_kind`（`session`|`section`|`chapter`|`book`，缺省 session）。模板 id
前缀：`stl-` = session 族，`ntl-` = 叙事族（三级共用，级别由 `entity_kind` 声明）。
骨架最小集按级别取：session 四部分；叙事级 = `abstract` + `body`（**归档可选**）。

理由：模板机器 P2.2 已闭合且与注册表耦合，搬迁会扩散改动面；P3.0「统一模板层」再迁移。
前缀只区分元类族，避免三种前缀互串（book 误用 section 模板由 `entity_kind` 拦下）。

锚点：`tests/test_narrative_entity.py::NarrativeTemplateSkeletonTests`、
`tests/test_session_template.py`（session 骨架断言全绿）。

**处置（P3.0，2026-12-01）**：模板机器已上提为级别无关的 `study_arca/templates/`；
`session/template.py`、`session/registry.py` 改为逐名再导出的门面。本条的「暂留」
理由不再成立，后续口径见本文件 P3.0 节 D-1。

### D-5 行为引擎上提到 `entity` 包，`session/*` 变门面（公开面不变；模板取用临时口径已消解）

通用卡引擎/生命周期/实例化/归档/查询上提到 `study_arca/entity/`；`study_arca/session/*`
保留 P2.2–P2.4 公开面（逐名再导出，含 `_part_dirname`/`_substrate`/`_drift_report` 等
内部名），`study_arca/narrative/*` 是叙事级绑定门面。`entity.instantiate` 原先为取模板而
import `session.template`（模板机器未搬，见 D-4）——该临时分层取向已由 P3.0 消解：
现在 import `..templates`，entity → session 反向依赖归零。

**P3.0 终修措辞订正（P3-1）**：P2.2 `__all__` 公开面不变；旧模块文件内 import 漏出的
非公开名（`PART_RE`/`KINDS` 等）不再从 `session.template`/`session.registry` 可取，
外部脚本如有依赖应改走 `study_arca.templates`。

理由：四级卡/生命周期/归档只允许一份实现（任务书「一个通用实体卡实现 + 四个类型常量」）；
不移动 P2.2/P2.4 代码位置可把回归面压到测试可覆盖的最小范围。

锚点：全量 476 项测试（P2.2–P2.4 既有 435 项全绿）。

### D-6 顺手修 `arca.py` `create_space` 丢 `created_at`（P2.1 初审 P3-4 时序缺陷，偶发失败）

`create_space` 重建 `ArcaRef` 时未传 `created_at`，导致同一秒边界外 `created_at` 被刷新，
`test_arca_meta_tracks_created_and_updated` 偶发失败。补一行 `created_at=arca.created_at`。

出处与编号核对（终修 P3-6）：该缺陷属 **P2.1 初审 P3-4 时序缺陷**（`created_at` 首建后
不变 / `updated_at` 随写入刷新）。核对 `_dev/03` P2.1 行：backlog 段只登记了
「P3-7..10→P5.1/P3.2，P2-3 文档残留→P6.1」，**未登记本项**——03 的补登记由经理侧完成
（本仓无权改 `_dev/`）。`arca.py` `_write_arca_meta` docstring 的标签已同步为
「P2.1 初审 P3-4 时序缺陷」。

理由：与本批无关但会阻塞批尾 `build.py all`；修复严格保持原语义（首建后不变），
不属行为变更。

锚点：`tests/test_arca_cli.py::ArcaRefinementTests::test_arca_meta_tracks_created_and_updated`。

### D-7 提交分块按文件边界（同 P2.4 D-6 口径）

任务书建议 ①②③ 三块；实际按「文件在哪个主题里首次必要」分块（entity/narrative 核心 →
CLI → 测试 → 偏离登记），保证每个 commit 可独立构建/测试。

## P3.0 统一模板层（2026-12-01）

### D-1 模板层包名 = `study_arca/templates/`（任务书允许 `templates/` 或 `tplcore/`）

选 `templates/`：与产品概念「模板」同名，import 读作 `from ..templates import template`，
和 `entity`/`session`/`narrative` 的「层级名 = 包名」惯例一致；`tplcore` 缩写不增加信息。
包结构与门面对照见 P3.0 施工报告 §1。

### D-2 继承口径：`extends` 必须显式钉版本；父必须先注册（硬拒），`sub_template` 才允许前向声明

- `extends` 形态固定 `<template_id>@<version>`（不提供「裸 id = 最新版」）——父内容参与
  子模板的生效语义，隐式取最新会让「注册子模板」变成对父版本演进的静默跟随；
- 注册子模板时 `extends` 指向的父模板**必须已注册**（先父后子，硬拒），否则无法合并生效集；
- `sub_template` 允许前向声明：注册时解析不到只 warning，实例化时硬拒（任务书倾向口径）。

合并规则：父 sections 保序，子同 `part` 覆盖、新 `part` 追加；`allowed_child_templates`
与 `constraints` 取父 ∪ 子（保序去重）；名称/描述/版本/`entity_kind` 取子；跨级别继承拒。
允许多层继承，`extends` 链成环（含自环/间接环）注册即拒；继承深度 >3 记录 warning
（lint info，不阻断）。骨架对**合并后的生效集**校验。

### D-3 版本交互：`inherited_sha256` 不落盘，`effective_sha256` 分两种口径

- `inherited_sha256` = 解析时**父模板文件内容** sha256，只在加载/注册时算出（不写进子
  模板文件）——避免父被覆盖后子文件里的派生值过期；
- 实例卡 `template_sha256` 钉**生效语义摘要**（`effective_sha256`）：
  - 无继承 → 模板文件字节 sha256（P2.4 口径完全不变）；
  - 有继承 → 合并后生效语义的稳定序列化 sha256（含 `inherited_sha256`）。
- 结果：父同版本 `--force` 覆盖 → **子模板文件不变**，但新实例摘要随之变化，旧实例经
  `show` 报 `content_drift`（与 P2.4 漂移检测同一口径）。这比「钉父内容 sha」更贴近
  「实例钉住的是它实际拿到的语义」。
- 严格度说明（P3-3）：继承深度 ≥2 时祖先不参与合并的字段（`name`/`description`）
  不进入 `effective_sha256` 摘要——漂移检测的严格度随深度变化属预期。

### D-4 `sub_template` 方向校验用「直接持有下一级」映射，比 `allowed_cite_kinds` 更严

方向映射：`book→chapter`、`chapter→section`、`section→session`、`session→session`
（session 的嵌套直接持有）。`allowed_cite_kinds` 表示 cite 允许的任意向下链（可越级），
与「sub-pages 容器直接持有」不是一回事；本批按「直接持有」收紧（任务书示例
book→chapter ✓ / section→chapter ✗ 均满足）。注册时可解析即验方向（错则拒），
不可解析只 warning；实例化时再兜底一次（防前向声明后来注册成错误级别）。

### D-5 测试夹具适配：`PagePolicyExpansionTests` 先注册 `stl-round`

新口径要求实例化时 `sub_template` 可解析（硬拒未注册）。P2.2 该用例原先用未注册的
`stl-round` 仅作占位文字，现按新规则先在 `setUp` 注册同名轮次模板（不改变既有断言）。

### D-6 模板层仍 import `entity.kinds`（纯常量叶子）

依赖方向硬约束只针对 session/narrative（import-lint 已断言）；`templates` 仍需
`entity.kinds` 的 `EntityKind`/骨架常量。`kinds.py` 是无行为、无反向依赖的常量叶子，
不构成回环。`PART_RE` 已从 `entity.card` 移到 `templates.parts`，由 `entity.card`
反向 import（方向 `templates ← entity`）。

### D-7 本批未触 `_dev/`、`workspace_backup_v0/`、`work-root/`、`docs/`

任务书红线；偏离与口径登记落本仓根级 `DEVIATIONS.md`。

## P3.1 首批模板定义（2026-12-01）

### D-1 「三份纪要」取材口径 = 01/02/03 本身（纪要体工单文档）

任务书 P3.1 括注「三份会议纪要的结构作为 session 模板骨架直接候选」。**实际**：三份纪要指
`_dev/ark-refoundation/01-目标与设计.md` / `02-施工路线图.md` / `03-开发状态.md` **本身**——
它们是纪要体的工单文档（每条以「轮次名 · 日期 ·（用户主导 / 拍板 A#）」为标题，正文记
讨论要点→拍板结论→下一步），不是另有一组独立纪要文件。施工按其 §决策记录 / §2.x 裁定段 /
§3 A 表 抽取。

终修 P3-9：`SOURCES.md` §0.1 已删除原先「仓内没有独立 `04-*.md`、按备选口径取等价物」的表述，
改为上述如实口径（取材结论不变，只修措辞）。

锚点：`templates/builtin/SOURCES.md` §0.1、§2.2。

### D-2 首批模板数量 = 7（6 个业务模板 + 1 个继承基线）

任务书建议 3–5 个。**实际** 7 个：`stl-base`（继承基线）、`stl-minutes`、`stl-research-round`、
`stl-consolidation`、`ntl-report-section`、`ntl-report-chapter`、`ntl-report-book`。

理由：①验收要求「每个 `entity_kind` 一个模板真跑 instantiate」，四个 kind 必须齐，而报告的
自然结构是 book→chapter→section，需要三级叙事模板；②三个 session 模板各对应一类独立来源
（纪要体 / cycle 轮次 / synthesis 对齐），砍任一个都会丢掉一类来源映射；③`stl-base` 不计入
业务模板——它是 P3.0 继承机器的首次实战：三个 session 模板共享骨架结构锚点、`archive` 设置与
`extra.*` 落位策略（业务文案仍各写各的）。

锚点：`tests/test_builtin_templates.py::BuiltinInstantiateTests::test_every_entity_kind_has_a_smoked_template`。

### D-3 `constraints` 一律留空（不发明约束方言）

P3.0 的 `constraints` 目前只是可观测字符串（backlog P3-5：语义未定义），本批 7 个模板全部
`constraints: []`。理由：为模板发明一套无人实现的约束词表，会让「模板声明」变成不可执行的
装饰；词表等有真实消费方（P3.2 / 后续模板批）再定。

锚点：`templates/builtin/*.json`；`SOURCES.md` §2.1 取舍、§3 表首行。

### D-4 定义源文件入仓、注册留运行时（交付形态）

仓内 `templates/builtin/` 放**未注册**的定义源文件（`<id>.<version>.json`）+ `README.md`
注册指引；注册是用户环境的运行时动作（`sa template register`），仓里不保存任何 arca 的注册状态。

需要知悉的口径差：`register` 会规范化重写（`json.dumps(indent=2)`）后落盘，直接复制到
`<arca>/templates/` 则保留原始字节——两者 `effective_sha256` 不同（`stl-base` 实测
`ca1db207…` vs `62476147…`），**混用会让既有实例整批报 `content_drift`**。README 已写明统一走
`register` 并注明复制法的后果。

锚点：`templates/builtin/README.md`；`tests/test_builtin_templates.py::BuiltinRegistryTests`。

### D-5 本批未触 `_dev/`、`workspace_backup_v0/`、`work-root/`、`docs/`

任务书红线；v0 两 golden 只读且未重扫，活动结构以 `research/v0-inventory.md` 为权威
（层级实体数据在终修时按初审要求复核：`report/document.json` 实测 MetaEngine 5×L1+3×L2、
杀菌剂 4×L1+34×L2）。

