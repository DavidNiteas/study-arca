"""v0 记录类 → 新体系落点的映射规则表（P4.2 核心交付物）。

本表是迁移器 ``plan`` 的**语义初稿**：不是 LLM 在线推理，而是把设计权威
（01 §2.8/§2.10、P4 迁移就绪度报告 §1/§2）逐条落成可执行常量。每条规则附
「语义理由」；用户过目方案时可逐条修正——迁移器产出的是**待确认方案**。

规则字段
--------

- ``kind``：P4.1 scan 产出的记录 kind（``cycle.question`` 等）；
- ``domain``：v0 语义域（alias 二元组的左半）；
- ``category``：分组 id（plan 的 group_id 前缀）；
- ``mode``：落盘方式——``session``（每条一实体）/``append``（追加到相关实体）/
  ``material``（File+材料库+网络节点）/``aggregate``（一组一实体，逐条进 progress）/
  ``preserved``（只登记到 preserved 包）/``project``（项目身份承接）；
- ``lineage``：``topic`` / ``task`` / ``material`` / ``preserved`` / ``project`` / ``audit``；
- ``template_id``：新实体模板（``None`` = 不建实体）；
- ``title_fields``：从 v0 记录取标题的字段优先级（全缺则退回 kind+id）；
- ``append_part``：``append`` 模式追加到哪个 part；
- ``ref_field``/``ref_domain``：``append`` 目标由记录的哪个字段指向；
- ``parent_field``/``parent_domain``：新实体挂到哪个 v0 记录对应的新实体下；
- ``node_type``：``aggregate`` 模式同时给网络加节点时的节点类型；
- ``confidence``：初稿置信度（high/medium/low）；
- ``rationale``：人读语义理由（呈给用户）；
- ``degradations``：本规则涉及的降级 id（见 :data:`DEGRADATIONS`）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

RULES_SCHEMA = "sa.migration-rules/1"


@dataclass(frozen=True)
class Rule:
    kind: str
    domain: str
    category: str
    mode: str
    lineage: str
    template_id: str | None = None
    title_fields: tuple[str, ...] = ("id",)
    append_part: str | None = None
    ref_field: str | None = None
    ref_domain: str | None = None
    parent_field: str | None = None
    parent_domain: str | None = None
    parent_from_round: bool = False
    node_type: str | None = None
    shared: str | None = None
    confidence: str = "high"
    rationale: str = ""
    degradations: tuple[str, ...] = ()
    files_from: str | None = None


#: 降级定义。四类硬降级取自 P4 迁移就绪度报告 §1.3（权限语义 / 多对多复核 /
#: 时序迭代 / 轮次分组）；其余为落码时逐条发现的次级降级。``severity`` 沿用报告
#: 分级（high/medium/low）。
DEGRADATIONS: dict[str, dict[str, str]] = {
    "D1": {
        "id": "D1",
        "category": "权限语义",
        "v0_semantics": "agreement.approval{actor,statement}、decision.actor、design_decision.decided_by、design_proposal.proposed_by、design_artifact.created_by、cycle.action.owner、discussion.author、provided-input.role+authority、visual_review{reviewer,mode}、review.mode 记录谁批准/谁复核/是否独立复核",
        "new_expression": "已把 actor/reviewer/mode/role/authority 等字段写入正文段落或 network 节点 props（P4.2 终修）；仍无卡级 actor/role 字段与机器校验",
        "lost": "权限语义仍不可机器执法：props/正文无校验、无 lint；角色变更不可查询",
        "severity": "high",
    },
    "D2": {
        "id": "D2",
        "category": "多对多复核",
        "v0_semantics": "outputs 1 个 output ↔ 38 条 review；presentation 的 visual_review 与多轮复核序列；discussion.questions[]；action.{round,question,discussion} 三元回指；review.materials[]；design_proposal.related_work_items",
        "new_expression": "复核/引用字段已写入话题 progress/body 正文；alias 保留 id 对应（P4.2 终修）",
        "lost": "network 只有 basis/contradiction 两类边，无法表达「复核了谁/第几次通过」；结构化一对多关系仍消失",
        "severity": "high",
    },
    "D3": {
        "id": "D3",
        "category": "时序迭代",
        "v0_semantics": "杀菌剂 presentation 10 轮、MetaEngine PPT 38 次 output.review 复核：同一交付物的连续迭代史",
        "new_expression": "每轮/每次复核的记录字段已写入只读台账或话题 progress 正文（P4.2 终修），并保留原字节 preserved",
        "lost": "「第 3 次复核失败 → 第 4 次通过」的评审序列仍不是可查询结构",
        "severity": "high",
    },
    "D4": {
        "id": "D4",
        "category": "轮次分组",
        "v0_semantics": "round 是「一批 question」的时序分组（questions[] 数组）",
        "new_expression": "轮次映射为任务 session，问题 session 作为其直接子 session（父持有=分组）",
        "lost": "network 无分组节点类型；轮次自身不再是一个可被引用的独立节点",
        "severity": "medium",
    },
    "D5": {
        "id": "D5",
        "category": "枚举退役",
        "v0_semantics": "action.domain（scoping/research/analysis…）、design_proposal.options/selected_options 等枚举/结构化选项",
        "new_expression": "特征标签组合 + 正文；options 有意不重建（01 §2.10.10）",
        "lost": "枚举值不可查询；选项对比退化为叙述",
        "severity": "low",
    },
    "D6": {
        "id": "D6",
        "category": "状态机退役",
        "v0_semantics": "outcome.status(done)、work-order.status 五态、decision.decision(exit/continue/drill_down/park)",
        "new_expression": "lifecycle 三态（active/suspended/archived）+ 正文叙述；done→archived",
        "lost": "阻塞/验收/结题等中间状态不再有独立字段",
        "severity": "medium",
    },
    "D7": {
        "id": "D7",
        "category": "身份无字段",
        "v0_semantics": "s-####/c-####/a-####/u-####/o-*/rv-* 等 v0 ID 在新卡白名单里无字段可存",
        "new_expression": "全部登记到项目级 alias 表（域+id 二元组）；实体自然 id 由标题/日期重铸",
        "lost": "源 id 不进入实体卡；只能经 alias 表解析",
        "severity": "low",
    },
    "D8": {
        "id": "D8",
        "category": "断言层正交",
        "v0_semantics": "claim/fact/conflict 卡 + evidence 多对多引用；claims.conflicts 指向 x-####",
        "new_expression": "claim/fact 进 structured 节点、conflict 进 dispute 节点；evidence 关系写节点 props",
        "lost": "断言卡分类退役（01 §2.10.10）；evidence 多对多无专门边",
        "severity": "medium",
    },
    "D9": {
        "id": "D9",
        "category": "工单状态",
        "v0_semantics": "sa.work-order/1 的 status 五态与 acceptance 结构化清单",
        "new_expression": "title/goal/scope/acceptance/references 已写入任务 session 的 goal/conclusions/body 段（P4.2 终修）",
        "lost": "status 五态→lifecycle 三态有损；acceptance 结构化状态机有意退役",
        "severity": "low",
    },
    "D10": {
        "id": "D10",
        "category": "工作条目引用精度",
        "v0_semantics": "review.changes[] 精确引用 w-#### 工作条目",
        "new_expression": "20 条 w-#### 的 id/title/goal/status/进展已写入同一任务 session 的 progress 行（P4.2 终修）；引用降为段落级（block_id 可锚到行）",
        "lost": "w-#### 不再是独立实体；跨记录引用不能按实体 id 追踪",
        "severity": "medium",
    },
    "D11": {
        "id": "D11",
        "category": "纠偏对象",
        "v0_semantics": "correction.target 是自由字符串（如 alignment-method），指向被纠偏对象",
        "new_expression": "target/summary/limitations 已写入话题正文（P4.2 终修）",
        "lost": "纠偏对象仍无结构化引用",
        "severity": "medium",
    },
    "D12": {
        "id": "D12",
        "category": "对齐清单",
        "v0_semantics": "alignment.items/confirmed/disputed/unknown 结构化清单",
        "new_expression": "confirmed/disputed/unknown/next_steps 已写入话题正文，unknown 可另进 gap 节点（P4.2 终修）",
        "lost": "清单本身仍不是可逐项勾选的结构",
        "severity": "medium",
    },
    "D13": {
        "id": "D13",
        "category": "设计选项退役",
        "v0_semantics": "design_proposal.options / design_decision.selected_options / conditions",
        "new_expression": "提案/拍板的选择项已作为正文写入话题 session（P4.2 终修）；有意不重建结构化 options",
        "lost": "选项对比与选中项仍不可机器查询（01 §2.10.10 已裁定）",
        "severity": "low",
    },
    "D14": {
        "id": "D14",
        "category": "输出台账",
        "v0_semantics": "outputs/registry.json 的 output/review 登记（o-*/rv-*）与 report 域结构化数据",
        "new_expression": "registry 语义落只读台账任务 session 的 progress；report/deck/preview 字节 preserved",
        "lost": "report 域整体下线（A19）；report plan/document 不重建语义",
        "severity": "high",
    },
    "D15": {
        "id": "D15",
        "category": "方言退役",
        "v0_semantics": "dialect/dialect.json 声明方言能力/导入",
        "new_expression": "原文 preserved-bytes；方言机制退役",
        "lost": "方言声明不再被新体系读取",
        "severity": "low",
    },
    "D16": {
        "id": "D16",
        "category": "门禁翻译",
        "v0_semantics": "gate_waivers + _dev/03 的 G0–G3 硬门禁表",
        "new_expression": "门禁翻译为任务间依赖声明（gap 节点 + suspend）；原件 preserved",
        "lost": "硬门禁状态机退役（01 §2.10.10 裁定）",
        "severity": "medium",
    },
    # P4.5 基线清扫（2026-12-03 用户裁定 B）：142 缺口文件的非语义类闭合登记。
    # 这四类不伪造 v1 形态、不搬字节，只把「为什么关闭」写进迁移报告。
    "D17": {
        "id": "D17",
        "category": "派生投影可再生",
        "v0_semantics": "analysis/research-ir/{current,ledger-projection-v1,ledger-projection-v2}.json：v0 ResearchIR 的派生内部状态",
        "new_expression": "内容=已迁移的 ledger/network 派生投影；v1 知识 IR=network+归档切片，可从 v1 语义数据再生成",
        "lost": "不落字节（登记 closed(regenerable)）；需要时按 v1 数据重新投影",
        "severity": "low",
    },
    "D18": {
        "id": "D18",
        "category": "脚本由 skill 取代",
        "v0_semantics": "tools/ 下的 v0 构建自动化脚本（author_deck/render_charts 等）",
        "new_expression": "v1 由 skill + 正式 CLI 取代；脚本不迁入、不执行",
        "lost": "脚本字节退役（登记 closed(retired-by-skill)）；仅 preserved/ fixture 锚点可追溯",
        "severity": "low",
    },
    "D19": {
        "id": "D19",
        "category": "冷存储指针",
        "v0_semantics": "archive/ 下的 v0 仓库归档包与历史重写清单（含 190MB pre-v1.0-development.zip）",
        "new_expression": "fixtures 冷存储锚点哈希已钉（fixtures.json）；项目页记 path+sha256 指针，不搬字节",
        "lost": "字节留在冷存储（登记 closed(cold-storage-pointer)）；跨机恢复需按指针回取",
        "severity": "low",
    },
    "D20": {
        "id": "D20",
        "category": "脚手架登记",
        "v0_semantics": "README/.gitignore/.gitattributes/index.json/.gitkeep 及 brief 授权摘录等过程件",
        "new_expression": "非语义脚手架不伪造 v1 形态；授权语义已由 cycle.agreement/props 与 preserved 字节承接",
        "lost": "文件本体不迁移（登记 closed(scaffold)），索引/占位作用由 v1 目录约定取代",
        "severity": "low",
    },
}

TASK_TEMPLATE = "stp-task-survey-material"
TOPIC_TEMPLATE = "stp-topic"
TOPIC_INTERACTIVE_TEMPLATE = "stp-topic-interactive"
TOPIC_SURVEY_TEMPLATE = "stp-topic-survey"
#: 迁移器本地任务入口（P3-12）：只带 task 特征，不贴 survey/material
MIG_TASK_TEMPLATE = "stp-mig-task"

#: 规则顺序 = plan 分组顺序 = apply 处理顺序（父/被引实体必须先出现）。
RULES: tuple[Rule, ...] = (
    Rule(
        "project", "project", "project", "project", "project",
        title_fields=("title", "id"),
        rationale="项目身份承接（01 §2.8 仓/树映射）：v0 项目 → v1 Project，id/标题/日期沿用。",
    ),
    Rule(
        "cycle.agreement", "cycle", "cycle-agreement", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("question", "purpose", "id"),
        confidence="high",
        rationale="研究约定 = 一次疑问及其定论（01 §2.10.1 话题原子），落话题 session。",
        degradations=("D1",),
    ),
    Rule(
        "cycle.round", "cycle", "cycle-round", "session", "task",
        template_id=TASK_TEMPLATE,
        title_fields=("trigger", "id"),
        confidence="medium",
        rationale="轮次 = 一批问题的时序分组（A4）：无轮次原语，落任务 session，"
        "问题 session 作为其直接子 session 表达分组。",
        degradations=("D4",),
    ),
    Rule(
        "cycle.question", "cycle", "cycle-question", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("text", "id"),
        parent_from_round=True,
        confidence="high",
        rationale="疑问 = 话题原子（01 §2.10.1）：每条 cycle.question 建一个话题 session。",
    ),
    Rule(
        "cycle.discussion", "cycle", "cycle-discussion", "session", "topic",
        template_id=TOPIC_INTERACTIVE_TEMPLATE,
        title_fields=("feedback", "id"),
        parent_field="round", parent_domain="cycle",
        confidence="high",
        rationale="讨论 = 话题 + 互动标签（A5）：participants 段落承载双方/多方。",
        degradations=("D1", "D2", "D5"),
    ),
    Rule(
        "cycle.action", "cycle", "cycle-action", "session", "task",
        template_id=TASK_TEMPLATE,
        title_fields=("task", "id"),
        parent_field="round", parent_domain="cycle",
        confidence="high",
        rationale="推进工作 = 任务 session（A6）：goal/progress/conclusions 三段承接 action。",
        degradations=("D2", "D5", "D6"),
    ),
    Rule(
        "cycle.answer", "cycle", "cycle-answer", "append", "topic",
        title_fields=("summary", "id"),
        append_part="body", ref_field="question", ref_domain="cycle",
        confidence="high",
        rationale="定论 = 话题结论（A8）：追加到对应 question 的会话正文，不另建实体。",
    ),
    Rule(
        "cycle.outcome", "cycle", "cycle-outcome", "append", "task",
        title_fields=("summary", "id"),
        append_part="conclusions", ref_field="action", ref_domain="cycle",
        confidence="high",
        rationale="结果 = 任务 conclusions（A7）：追加到对应 action 任务 session。",
        degradations=("D6",),
    ),
    Rule(
        "cycle.round_close", "cycle", "cycle-round-close", "append", "task",
        title_fields=("summary", "id"),
        append_part="progress", ref_field="round", ref_domain="cycle",
        confidence="medium",
        rationale="轮次收口无原语（A9）：追加到轮次任务 session 的 progress。",
        degradations=("D4",),
    ),
    Rule(
        "cycle.artifact", "cycle", "cycle-artifact", "material", "material",
        title_fields=("label", "id"), files_from="record_path",
        confidence="high",
        rationale="工件 = File（sha256）+ 材料库 + network material 节点（A1）。",
        degradations=("D7",),
    ),
    Rule(
        "cycle.presentation", "cycle", "cycle-presentation", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="cycle-presentation",
        title_fields=("id",),
        confidence="medium",
        rationale="呈现/视觉复核记录：report 域已下线（A10/A19），只建只读台账 session "
        "留审计痕迹；字节由 artifact/preserved 承接。",
        degradations=("D1", "D2", "D3", "D14"),
    ),
    Rule(
        "source", "sources", "source", "material", "material",
        title_fields=("title", "id"), files_from="source_dir",
        confidence="high",
        rationale="来源 = File + network source 节点（调研报告 §1.2）；元数据/抽取文本/原始字节全部挂材料库。",
        degradations=("D7",),
    ),
    Rule(
        "search-query", "search-queries", "search-query", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="source-audit",
        title_fields=("query",),
        confidence="medium",
        rationale="检索日志是来源审计附属：落只读审计 session 的 progress，不建独立实体。",
    ),
    Rule(
        "finding.claim", "findings", "findings", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="findings", node_type="structured",
        title_fields=("statement", "id"),
        confidence="medium",
        rationale="claim 进 structured 节点 + 结论正文（调研报告 §1.2）；断言卡分类退役。",
        degradations=("D8",),
    ),
    Rule(
        "finding.fact", "findings", "findings", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="findings", node_type="structured",
        title_fields=("metric", "id"),
        confidence="medium",
        rationale="fact 进 structured 节点；与 claim 同一断言台账 session。",
        degradations=("D8",),
    ),
    Rule(
        "finding.conflict", "findings", "findings", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="findings", node_type="dispute",
        title_fields=("topic", "id"),
        confidence="medium",
        rationale="conflict 进 dispute 节点（01 §2.10.10：冲突=dispute/contradiction）。",
        degradations=("D8",),
    ),
    Rule(
        "provided-input", "provided-inputs", "provided-input", "material", "material",
        title_fields=("path", "id"), files_from="provided",
        confidence="high",
        rationale="接料 = File + 材料库（v0 brief/provided u-####）；role/authority 进节点 props。",
        degradations=("D1", "D7"),
    ),
    Rule(
        "work-order", "work-orders", "work-order", "session", "task",
        template_id=MIG_TASK_TEMPLATE,
        title_fields=("title", "id"),
        confidence="high",
        rationale="work-order → 任务 session（01 §2.10.10 已闭合）：title→标题，goal/acceptance→段落。",
        degradations=("D9",),
    ),
    Rule(
        "work-model.item", "work-model", "work-model-item", "aggregate", "task",
        template_id=TASK_TEMPLATE, shared="work-model",
        title_fields=("title", "id"),
        confidence="high",
        rationale="20 条 w-#### 进同一任务 session 的 progress（01 §2.10.10：不升格独立任务）。",
        degradations=("D10",),
    ),
    Rule(
        "work-model.unknown", "work-model", "work-model-unknown", "aggregate", "task",
        template_id=TASK_TEMPLATE, shared="work-model", node_type="gap",
        title_fields=(),
        confidence="high",
        rationale="unknown 条目 → network gap 节点（未决状态是诚实的缺口，01 §2.10.1）。",
        degradations=("D10",),
    ),
    Rule(
        "brief-inbox-entry", "brief-inbox", "brief-inbox", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("summary", "type", "id"),
        confidence="medium",
        rationale="收件箱条目 = 待消化的来料话题；交接内容进正文。",
    ),
    Rule(
        "ledger.round", "ledger", "ledger-round", "session", "task",
        template_id=TASK_TEMPLATE,
        title_fields=("goal", "id"),
        confidence="medium",
        rationale="复盘轮次 = 任务 session（B1）：goal 承接轮次目标。",
        degradations=("D4",),
    ),
    Rule(
        "ledger.question", "ledger", "ledger-question", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("text", "id"),
        parent_field="round", parent_domain="ledger",
        confidence="high",
        rationale="复盘疑问 = 话题原子（B3），挂到轮次任务 session 下。",
    ),
    Rule(
        "ledger.review", "ledger", "ledger-review", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("summary", "id"),
        parent_field="round", parent_domain="ledger",
        confidence="high",
        rationale="复盘 = 话题 session（B2）；changes[] 的 w-#### 引用降为 progress 段落锚点。",
        degradations=("D2", "D10"),
    ),
    Rule(
        "ledger.correction", "ledger", "ledger-correction", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("summary", "id"),
        parent_field="round", parent_domain="ledger",
        confidence="medium",
        rationale="纠偏 = 话题 session（B5）；被纠对象是自由字符串，只能正文叙述。",
        degradations=("D11",),
    ),
    Rule(
        "ledger.alignment", "ledger", "ledger-alignment", "session", "topic",
        template_id=TOPIC_SURVEY_TEMPLATE,
        title_fields=("summary", "id"),
        parent_field="round", parent_domain="ledger",
        confidence="medium",
        rationale="对齐 = 话题 + 调查标签（B6）：confirmed/disputed/unknown 清单退化到段落/节点。",
        degradations=("D12",),
    ),
    Rule(
        "ledger.answer", "ledger", "ledger-answer", "append", "topic",
        title_fields=("summary", "id"),
        append_part="body", ref_field="question", ref_domain="ledger",
        confidence="high",
        rationale="回答 = 话题结论（B4）：追加到对应 question 会话正文。",
    ),
    Rule(
        "ledger.snapshot", "ledger", "ledger-snapshot", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="v0-snapshots",
        title_fields=("label", "id"),
        confidence="medium",
        rationale="快照记录 = 只读台账 progress（B7）；内嵌 work-model/design_baseline 结构不进切片。",
        degradations=("D10",),
    ),
    Rule(
        "ledger.decision", "ledger", "ledger-decision", "session", "task",
        template_id=MIG_TASK_TEMPLATE,
        title_fields=("rationale", "target_title", "id"),
        parent_field="round", parent_domain="ledger",
        confidence="medium",
        rationale="拍板 = 任务 session + lifecycle（B8）；actor/decision 枚举降级为正文。",
        degradations=("D1", "D6"),
    ),
    Rule(
        "ledger.design_proposal", "ledger", "ledger-design-proposal", "session", "topic",
        template_id=TOPIC_TEMPLATE,
        title_fields=("title", "problem", "id"),
        parent_field="round", parent_domain="ledger",
        confidence="high",
        rationale="设计提案 = 话题 session（B9）；结构化 options 有意退役。",
        degradations=("D2", "D13"),
    ),
    Rule(
        "ledger.design_decision", "ledger", "ledger-design-decision", "append", "topic",
        title_fields=("rationale", "id"),
        append_part="body", ref_field="proposal", ref_domain="ledger",
        confidence="high",
        rationale="设计拍板 = 追加到对应提案话题的正文（B10）；selected_options 不重建。",
        degradations=("D1", "D13"),
    ),
    Rule(
        "ledger.design_artifact", "ledger", "ledger-design-artifact", "material", "material",
        title_fields=("title", "summary", "id"), files_from="record_path",
        confidence="high",
        rationale="设计工件 = File + 材料库（B11）。",
        degradations=("D1",),
    ),
    Rule(
        "output.output", "outputs", "outputs", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="legacy-outputs",
        title_fields=("id",),
        confidence="medium",
        rationale="outputs/registry.json 是现行权威（01 §2.8）：report 域下线后落只读台账 "
        "progress，保留输出 id/格式/关联字段的可追溯性。",
        degradations=("D2", "D14"),
    ),
    Rule(
        "output.review", "outputs", "outputs", "aggregate", "audit",
        template_id=TASK_TEMPLATE, shared="legacy-outputs",
        title_fields=("id",),
        confidence="medium",
        rationale="复核记录同进输出台账 progress；output↔review 一对多关系降级为行叙述。",
        degradations=("D1", "D2", "D3", "D14"),
    ),
    Rule(
        "output.legacy-record", "outputs-legacy", "outputs-legacy", "preserved", "preserved",
        title_fields=("id",),
        confidence="high",
        rationale="outputs 双历史（01 §2.8）：遗留 *.record.json 原字节进 preserved 包，不解释语义。",
        degradations=("D14",),
    ),
    Rule(
        "output.legacy-review", "outputs-legacy", "outputs-legacy", "preserved", "preserved",
        title_fields=("id",),
        confidence="high",
        rationale="遗留 *.review.json 原字节进 preserved 包（同上）。",
        degradations=("D14",),
    ),
    Rule(
        "dialect", "dialect", "dialect", "preserved", "preserved",
        title_fields=("id",),
        confidence="high",
        rationale="方言机制退役（v0-retirement）：原文 preserved-bytes，不解释。",
        degradations=("D15",),
    ),
)

RULE_BY_KIND: dict[str, Rule] = {rule.kind: rule for rule in RULES}

#: 记录字段 → 新实体段落的映射（P1-2 载荷落盘）。
#: 每个 kind 一个 dict：``{part: (field, ...)}``；apply 只写**非空**字段。
#: 段落以模板实际 parts 为准——话题/互动/调查只有 abstract/body/archive，
#: 任务入口才有 goal/progress/conclusions；字段映射据此选 part。
BODY_FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "cycle.agreement": {
        "body": (
            "question", "purpose", "audience", "scope", "out_of_scope",
            "as_of", "acceptance", "status", "approval", "change_reason", "at",
        )
    },
    "cycle.round": {"progress": ("trigger", "questions", "agreement", "at")},
    "cycle.question": {"body": ("text", "agreement", "round", "at")},
    "cycle.discussion": {
        "body": ("author", "feedback", "questions", "disposition", "materials", "at")
    },
    "cycle.action": {
        "goal": ("task",),
        "progress": ("domain", "owner", "round", "question", "discussion", "at"),
    },
    "cycle.answer": {
        "body": ("status", "summary", "limitations", "question", "round", "materials", "at")
    },
    "cycle.outcome": {
        "conclusions": ("status", "summary", "action", "materials", "at")
    },
    "cycle.round_close": {
        "progress": ("summary", "unresolved", "round", "at")
    },
    "cycle.presentation": {
        "progress": (
            "round", "agreement", "content", "layout", "output",
            "preview", "renderer", "visual_review", "at",
        )
    },
    "search-query": {"progress": ("ts", "tool", "query", "locator", "source")},
    "finding.claim": {
        "progress": (
            "statement", "confidence", "evidence", "counter_evidence", "conflicts",
            "scope", "as_of", "status", "supersedes", "first_asserted",
            "last_reviewed", "owner",
        )
    },
    "finding.fact": {
        "progress": (
            "metric", "value", "unit", "period", "definition", "evidence",
            "as_of", "frozen_at", "supersedes", "revision_note",
        )
    },
    "finding.conflict": {
        "progress": ("topic", "positions", "resolution", "rationale", "owner")
    },
    "work-order": {
        "goal": ("goal", "scope", "out_of_scope", "status", "created"),
        "conclusions": ("acceptance",),
        "body": ("references", "owner_workspace"),
    },
    "work-model.item": {
        "progress": (
            "title", "goal", "status", "progress", "outcomes", "blockers",
            "next_steps", "materials",
        )
    },
    # P2-4（2026-12-03 用户裁定 4）：inbox 语义内容必须补塞——原文/优先级/状态/
    # 材料/改动/缺口全部转写进正文，不能只留 type/round/summary 空壳。
    "brief-inbox-entry": {
        "body": (
            "type", "round", "summary", "narrative", "text", "question",
            "status", "priority", "why", "materials", "items", "changes",
            "gaps", "next_steps",
        )
    },
    "ledger.round": {"progress": ("goal", "topic", "topic_title", "at")},
    "ledger.question": {"body": ("text", "priority", "why", "round", "at")},
    "ledger.review": {
        "body": (
            "summary", "changes", "gaps", "materials", "round",
            "model_sha256", "at",
        )
    },
    "ledger.correction": {
        "body": ("target", "summary", "materials", "round", "model_sha256", "at")
    },
    "ledger.alignment": {
        "body": (
            "summary", "confirmed", "disputed", "unknown", "items",
            "narrative", "next_steps", "materials", "round", "model_sha256", "at",
        )
    },
    "ledger.answer": {
        "body": ("status", "summary", "limitations", "question", "round", "materials", "at")
    },
    "ledger.snapshot": {
        "progress": ("label", "path", "sha256", "project", "round", "at")
    },
    "ledger.decision": {
        "conclusions": (
            "decision", "rationale", "resume_when", "actor", "target_topic",
            "target_title", "materials", "round", "at",
        )
    },
    "ledger.design_proposal": {
        "body": (
            "title", "problem", "constraints", "options", "recommendation",
            "risks", "tbd", "related_work_items", "materials", "round",
            "proposed_by", "at",
        )
    },
    "ledger.design_decision": {
        "body": (
            "outcome", "rationale", "selected_options", "conditions",
            "decided_by", "proposal", "materials", "round", "at",
        )
    },
    "output.output": {
        "progress": (
            "type", "format", "report", "request", "plan", "layout",
            "artifact", "preview", "renderer", "source_snapshots", "at",
        )
    },
    "output.review": {
        "progress": (
            "type", "output", "status", "reviewed", "preview", "mode",
            "reviewer", "notes", "at",
        )
    },
}

#: 字段人读标签（写正文时加粗显示；缺省用字段名）。
FIELD_LABELS: dict[str, str] = {
    "question": "问题", "purpose": "目的", "audience": "受众",
    "scope": "范围", "out_of_scope": "范围外", "as_of": "截至",
    "acceptance": "验收标准", "status": "状态", "approval": "批准",
    "trigger": "触发", "questions": "问题清单", "agreement": "约定",
    "text": "内容", "round": "轮次", "author": "作者", "feedback": "反馈",
    "disposition": "去向", "materials": "材料", "task": "任务", "domain": "领域",
    "owner": "负责人", "discussion": "讨论", "summary": "摘要",
    "limitations": "局限", "action": "动作", "unresolved": "未决",
    "content": "内容件", "layout": "版式件", "output": "输出件",
    "preview": "预览", "renderer": "渲染器", "visual_review": "视觉复核",
    "ts": "时间", "tool": "工具", "query": "查询", "locator": "定位",
    "source": "来源", "statement": "断言", "confidence": "置信度",
    "evidence": "证据", "counter_evidence": "反证", "conflicts": "冲突",
    "supersedes": "取代", "first_asserted": "首次断言", "last_reviewed": "最近复核",
    "metric": "指标", "value": "值", "unit": "单位", "period": "周期",
    "definition": "定义", "frozen_at": "冻结于", "revision_note": "修订说明",
    "topic": "主题", "positions": "各方立场", "resolution": "处置",
    "rationale": "理由", "goal": "目标", "created": "创建",
    "references": "引用", "owner_workspace": "所属工作区", "progress": "进展",
    "outcomes": "成果", "blockers": "阻塞", "next_steps": "下一步",
    "type": "类型", "narrative": "叙述", "items": "条目",
    "priority": "优先级", "why": "缘由", "changes": "改动",
    "gaps": "缺口", "model_sha256": "模型摘要", "target": "对象",
    "confirmed": "已确认", "disputed": "有争议", "unknown": "未知",
    "path": "路径", "sha256": "sha256", "project": "项目",
    "decision": "决定", "resume_when": "恢复条件", "target_topic": "目标主题",
    "target_title": "目标标题", "problem": "问题", "constraints": "约束",
    "options": "选项", "recommendation": "建议", "risks": "风险", "tbd": "待定",
    "related_work_items": "相关工作条目", "outcome": "结果",
    "selected_options": "选中项", "conditions": "条件", "decided_by": "决定人",
    "proposal": "提案", "format": "格式", "report": "报告", "request": "请求",
    "plan": "计划", "artifact": "工件", "reviewed": "已复核", "mode": "模式",
    "reviewer": "复核人", "notes": "备注", "source_snapshots": "来源快照",
    "title": "标题", "kind": "种类", "role": "角色", "authority": "权威性",
    "verification": "核验", "label": "标签", "source_type": "来源类型",
    "publisher": "出版方", "evidence_grade": "证据等级", "retrieved_at": "获取时间",
    "proposed_by": "提案人", "created_by": "创建人",
    "change_reason": "变更原因", "topic_title": "主题标题",
    "alignment_doc": "对齐文档", "cold_storage": "冷存储",
    "project_metadata": "项目元数据",
}

#: 网络节点 props 要写哪些记录字段（P1-2 第 4 点 / D8 意图落地）。
NODE_PROPS_FIELDS: dict[str, tuple[str, ...]] = {
    "source": (
        "source_type", "publisher", "locator", "evidence_grade", "retrieved_at", "title",
    ),
    "provided-input": ("role", "authority", "verification", "path"),
    "cycle.artifact": ("label", "path", "sha256"),
    "ledger.design_artifact": ("kind", "title", "summary", "path", "sha256", "created_by"),
    "finding.claim": (
        "confidence", "evidence", "counter_evidence", "conflicts", "scope", "status", "owner",
    ),
    "finding.fact": ("metric", "value", "unit", "period", "definition", "evidence", "as_of"),
    "finding.conflict": ("positions", "resolution", "rationale", "owner"),
    "ledger.decision": ("actor", "decision", "resume_when"),
}

#: preserved 分组 category → preserve_tree label（plan/apply 共用）
PRESERVED_GROUP_LABELS: dict[str, str] = {
    "outputs-legacy": "v0-outputs-legacy",
    "dialect": "v0-dialect",
}


def rule_for(kind: str) -> Rule | None:
    return RULE_BY_KIND.get(kind)


def degradation_list(ids: tuple[str, ...]) -> list[dict[str, str]]:
    return [dict(DEGRADATIONS[item]) for item in ids if item in DEGRADATIONS]


__all__ = [
    "BODY_FIELDS",
    "DEGRADATIONS",
    "FIELD_LABELS",
    "MIG_TASK_TEMPLATE",
    "NODE_PROPS_FIELDS",
    "PRESERVED_GROUP_LABELS",
    "RULES",
    "RULE_BY_KIND",
    "RULES_SCHEMA",
    "Rule",
    "degradation_list",
    "rule_for",
]
