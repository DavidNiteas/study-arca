#!/usr/bin/env python
"""P3.3 业务编排起步 · 端到端演示（新范式 A19 首次实战，可重跑）。

用途（对应 `_dev/ark-refoundation/02-施工路线图.md` P3.3 ①）：

- 用两份 v0 golden 的真实内容，在新范式下各走通一条业务链：
  **arca → Space → Project → 任务/话题 session → 特征标签 → network → 归档 → section 编排**。
- 每一步都打印「用了哪个原语」，便于对照走通报告；末尾输出人读摘要。
- golden 原件**只读**（只读取字节做 File 挂载演示，绝不写回）。

运行：

```powershell
cd study-arca
$env:PYTHONPATH = "src"
$env:TEMP = "F:\\working\\study-arca-dev\\.tmp"; $env:TMP = $env:TEMP
.\.venv\Scripts\python.exe scripts/demo_p33.py            # 用成员 venv（依赖 arca_wiki）
.\.venv\Scripts\python.exe scripts/demo_p33.py --no-golden # 不读 golden，用内置摘录
```

设计口径：`.tmp` 姿态来自 AGENTS（项目领地 ReFS，避 WinError 5）；日期固定
2026-12-02，保证 id 可断言（`task-20261202-…` / `ses-20261202-…`）。

**语义幂等**（P3.3 终修 P3-6）：同一输入重跑，步骤/计数/`*_id`（ses-/task-/sec-）与网络
节点/边数可复现；`created_at` 取真实时钟、page/file ULID 由时钟派生，故**字节不保证一致**
——复跑请换新目录（`--workdir` 存在即拒，见 P2-2）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

#: 演示日期（固定：id 可断言）
DEMO_DATE = datetime(2026, 12, 2)
#: v0 golden 备份（开发仓根下；只读）
DEV_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLDEN = DEV_ROOT / "workspace_backup_v0"
FUNGICIDE_DIR = "p-20261020-ag-fungicide"
METAENGINE_DIR = "MetaEngine-checkpoint-report-20261103"

#: 内置摘录（golden 不可用时用；内容逐字取自 v0 记录，见每段注释）
EXCERPT_FUNGICIDE_CONFLICTS = {
    "conflicts": [
        {
            "id": "x-0001",
            "topic": "全球杀菌剂市场规模（2023–2024）",
            "positions": [
                {"evidence": "s-0004", "value": "125.4 亿美元（2023）", "basis": "QY Research，口径未披露"},
                {"evidence": "s-0005", "value": "211.6 亿美元（2024）", "basis": "Market Research Future，口径未披露"},
                {"evidence": "s-0003", "value": "182.55 亿美元（2019）", "basis": "IHS Markit，出厂价，含非作物"},
            ],
            "resolution": "explained",
            "rationale": "三者口径不同（单剂/制剂/是否含生物与非农），不是同一市场的时间序列。"
            "报告以 IHS 2019 出厂口径为主锚，趋势只作区间参考。",
            "owner": "worker-a",
        },
        {
            "id": "x-0002",
            "topic": "2019 年杀菌剂前 15 品种中两个中文译名的对应关系",
            "positions": [
                {
                    "evidence": "s-0003",
                    "value": "第 8 位 \"fluconazole\" 4.91 亿美元",
                    "basis": "原文机翻，可能对应氟唑菌酰胺或其他唑类",
                }
            ],
            "resolution": "unresolved",
            "rationale": "无法从原文确认对应有效成分；报告只使用可确认的品种。",
            "owner": "worker-a",
        },
    ]
}

#: work-model 摘录（`sa.work-model/1`；真实来源 work-model/model.json）
EXCERPT_METAENGINE_WORK_MODEL = {
    "schema": "sa.work-model/1",
    "project": "p-20261103-metaengine-checkpoint-report",
    "note": "P3.3 演示夹具：MetaEngine 工作模型摘录（真实来源 work-model/model.json，85 KB）",
    "items": [
        {"id": "w-0015", "title": "研究故事脉络（双层结构：通用方法范式 + 紫杉烷科学应用）"},
        {"id": "w-0018", "title": "数据基础五层划分"},
    ],
}

#: 基线快照摘录（`sa.work-snapshot/1`；真实来源 synthesis/snapshots/storyline-aligned-v1/snapshot.json）
EXCERPT_METAENGINE_SNAPSHOT = {
    "schema": "sa.work-snapshot/1",
    "snapshot": {
        "id": "storyline-aligned-v1",
        "note": (
            "P3.3 演示夹具：MetaEngine 对齐基线快照摘录"
            "（真实来源 synthesis/snapshots/storyline-aligned-v1/snapshot.json，41 KB）"
        ),
    },
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _attach_file(session: Any, filename: str, payload: bytes, media_type: str) -> dict[str, Any]:
    """把字节挂进 session 的 `files/`（P3.3 演示绕行——产品层暂无 File 挂载原语）。

    实现与 session 卡写入同一姿势：wiki 公开 API `PutFile` + 全量物化
    （`PutFile` 只登记 File 元数据，字节由 `save_space(blobs=…)` 落对象库）。
    走通报告「别扭清单」第 5 条登记了「业务层缺 attach 原语」。
    """

    from arca_wiki.core.identity.ids import mint_id
    from arca_wiki.core.space import commands as wiki_commands

    from study_arca.entity import _substrate  # 演示绕行：业务层未暴露 attach

    space = session.project_ref.space_ref
    model, page_paths = _substrate.load_model(space)
    root_page = _substrate.owner_page_id(space, page_paths, session.root)
    if root_page is None:
        raise RuntimeError(f"session 根页不在 Page 树中：{session.root}")
    file_id = mint_id("file")
    digest = hashlib.sha256(payload).hexdigest()
    model, _receipt = wiki_commands.apply_command(
        model,
        wiki_commands.PutFile(
            owner_page_id=root_page,
            filename=filename,
            media_type=media_type,
            size=len(payload),
            sha256=digest,
            file_id=file_id,
        ),
    )
    _substrate.save_model(space, model, page_paths=page_paths, blobs={file_id: payload})
    return {
        "file_id": file_id,
        "filename": filename,
        "path": session.root / "files" / filename,
        "sha256": digest,
        "size": len(payload),
    }


class StepLog:
    """步骤日志：每一步记「原语 + 结果」，末尾统一打印（人读摘要）。"""

    def __init__(self) -> None:
        self.rows: list[dict[str, str]] = []

    def add(self, scenario: str, step: str, primitive: str, detail: str = "") -> None:
        self.rows.append(
            {"scenario": scenario, "step": step, "primitive": primitive, "detail": detail}
        )

    def render(self) -> str:
        lines: list[str] = []
        for scenario in ("golden", "MetaEngine"):
            rows = [row for row in self.rows if row["scenario"] == scenario]
            if not rows:
                continue
            lines.append(f"\n=== {scenario} ===")
            for index, row in enumerate(rows, 1):
                detail = f"  —  {row['detail']}" if row["detail"] else ""
                lines.append(f"{index:>2}. [{row['primitive']}] {row['step']}{detail}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# 模板（组合索引 = 业务入口；builtin 六件 + 项目级入口组合）
# ---------------------------------------------------------------------------


def _entry(
    template_id: str,
    name: str,
    description: str,
    *,
    tag: str,
    features: list[str],
    with_archive: bool = True,
) -> dict[str, Any]:
    sections: list[dict[str, Any]] = [
        {"part": "abstract", "required": True, "page_policy": "inline"},
        {"part": "body", "required": True, "page_policy": "inline"},
    ]
    if with_archive:
        sections.append(
            {"part": "archive", "required": False, "page_policy": "inline", "versioned": True}
        )
    return {
        "schema": "arca.session-template/1",
        "id": template_id,
        "name": name,
        "description": description,
        "version": "1",
        "entity_kind": "session",
        "role": "entry",
        "tag": tag,
        "features": features,
        "sections": sections,
    }


def register_builtins(registry: Any) -> list[str]:
    """把仓内 builtin 六件注册到 arca 级（幂等：已落盘则跳过）。"""

    from study_arca.templates import template as template_mod

    builtin_dir = Path(__file__).resolve().parents[1] / "templates" / "builtin"
    registered: list[str] = []
    for path in sorted(builtin_dir.glob("*.json")):
        template_id, version = template_mod.parse_filename(path.name) or ("", "")
        target = registry.dir_for("arca") / path.name
        if target.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        registry.register(template_mod.parse_template(data), level="arca")
        registered.append(f"{template_id}@{version}")
    return registered


#: 项目级组合入口（业务组合索引：一个 entry + 特征模板清单）
PROJECT_TEMPLATES: tuple[dict[str, Any], ...] = (
    _entry(
        "stp-research-task",
        "调研任务",
        "任务 ⊕ 调查 ⊕ 材料：一次取证型调研工作。goal/progress/conclusions 是规范化段落；"
        "来源登记见 skill:survey-log，材料挂载见 skill:material-mount。",
        tag="task",
        features=["tst-task@1", "ftl-survey@1", "ftl-material@1"],
    ),
    _entry(
        "stp-survey-topic",
        "取证话题",
        "话题 ⊕ 调查：围绕一个疑问系统取证。登记格式见 skill:survey-log。",
        tag="topic",
        features=["ftl-survey@1"],
    ),
    _entry(
        "stp-interactive-topic",
        "对话题",
        "话题 ⊕ 互动：一场对话/会议/访谈的实录。双方/多方写法见 skill:interactive-writing。",
        tag="topic",
        features=["ftl-interactive@1"],
    ),
    _entry(
        "stp-work-task",
        "推进任务",
        "任务 ⊕ 材料：一个被追踪的推进工作。材料挂载见 skill:material-mount。",
        tag="task",
        features=["tst-task@1", "ftl-material@1"],
    ),
    {
        "schema": "arca.session-template/1",
        "id": "ntl-session-section",
        "name": "会话编排 section",
        "description": (
            "section 自身零标签：性质由持有拓扑决定（A19 §2.10.5）。编排推荐见 "
            "skill:minutes-thread（主 session 脉络 + 议题 session 集）。"
        ),
        "version": "1",
        "entity_kind": "section",
        "sections": [
            {"part": "abstract", "required": True, "page_policy": "inline"},
            {"part": "body", "required": True, "page_policy": "own-page"},
        ],
    },
)


# ---------------------------------------------------------------------------
# 场景 A：杀菌剂（调研型 → 任务谱系）
# ---------------------------------------------------------------------------


def _fungicide_body() -> str:
    """任务 session 的页正文（真实内容取自 v0 cycle 记录，逐条标明来源 id）。"""

    return """## 摘要

v0 杀菌剂项目在 2026-10-20 基线之上，经 11 个调研轮次补足九分子机制、甲霜灵与
用户提供的五篇 PDF 案例（v0 `research/cycle.json` 的 b-mvp-001 → b-user-pdf-cases 约定链）。
本任务跟踪「机理与案例证据链是否足以支撑报告结论」这一工作。

## 正文

调研循环在 v0 是 `cycle.json` 的 append-only 记录（agreement/question/round/discussion/
action/outcome/answer）。新范式下，一个被追踪的工作收敛为**任务 session**：
目标（约定）— 进展（轮次）— 结论（回答）；讨论本身另起话题 session。

## 目标 {#goal}

- 承接约定 `b-user-pdf-cases`：五篇用户指定 PDF 的题录核对、全文阅读、方法/对照/结果/
  结论分析，并合并进完整报告与发布产物（v0 `research/cycle.json`）。
- 范围外：新增市场与监管调研、现场试验、向他人发送材料。

## 进展 {#progress}

- `r-mvp-001`（b-mvp-001）：九结构核对与覆盖分析，报告十八组 / 结构库九组。
- `r-mechanism-v2-001`（b-mechanism-v2）：九分子 28 篇关键论文阅读卡与证据矩阵。
- `r-metalaxyl-v1`（b-mechanism-metalaxyl）：甲霜灵补入，33 篇文献按实验级字段重写。
- `r-user-pdf-cases-v1`（b-user-pdf-cases）：五篇 PDF 按统一实验分析框架完成。

## 结论 {#conclusions}

- 市场口径：报告以 IHS 2019 出厂口径为主锚；QY Research 125.4 亿美元（2023）与
  MRFR 211.6 亿美元（2024）口径不同，只作区间参考（v0 `x-0001`）。
- 品种清单：只采用可确认品种，不引用两个存疑中文译名（v0 `x-0002`，未闭合 → 本网络 gap 节点）。
- 机制证据：九分子证据链未全部闭合；甲霜灵直接结合靶标证据待补（v0 `close-mvp-001` /
  `rc-metalaxyl-v1` 的 unresolved 清单）。

## 调查与来源 {#survey}

- `s-0003`｜search/s-0003-ihs-top45-2019/meta.json｜IHS Markit 2019 前 45 品种（出厂价，含非作物）
- `s-0004`｜search/s-0004-qyresearch-fungicides-2023/meta.json｜QY Research 2023 市场规模（口径未披露）
- `s-0005`｜search/s-0005-mrfr-fungicides-2024/meta.json｜Market Research Future 2024 市场规模（口径未披露）
- `a-mvp-verification`｜research/artifacts/a-mvp-verification/｜九结构 SMILES/CID 本地复核产物

## 材料 {#materials}

- `fungicide-conflicts.json`（FileId 见文件区）｜v0 `analysis/findings/conflicts.json` 摘录｜矛盾与口径登记
- 其余 81 份来源原文：量大且需按内容分组 → 见材料库组件（cmp-materials 下挂）

## 归档

（结论切片发布在 `files/archive/v1.json`；目标/进展仍演进，不受影响。）
"""


def run_fungicide(root: Path, space: Any, golden: Path | None, log: StepLog) -> dict[str, Any]:
    from study_arca import arca as arca_ops
    from study_arca import refs
    from study_arca import views
    from study_arca.entity import archive as archive_mod
    from study_arca.entity import check as check_mod
    from study_arca.entity import instantiate as entity_instantiate
    from study_arca.entity import query as query_mod
    from study_arca.network import lint as network_lint
    from study_arca.network import ops as network_ops
    from study_arca.narrative import instantiate as narrative_instantiate
    from study_arca.templates import registry as registry_mod
    from study_arca.templates import template as template_mod

    payload = arca_ops.new_project(
        space, title="杀菌剂机理调研（P3.3 演示）", slug="fungicide", date=DEMO_DATE
    )
    project = refs.resolve_project(str(space.root / payload["project_id"]))
    log.add("golden", "建项目（最小根页 + record.json）", "arca.new_project", payload["project_id"])

    registry = registry_mod.TemplateRegistry(project=project)
    register_builtins(registry)
    for data in PROJECT_TEMPLATES:
        registry.register(template_mod.parse_template(data), level="project")
    log.add(
        "golden",
        "注册模板（builtin 6 件 arca 级 + 组合入口 4 件项目级）",
        "templates.registry.register",
        "stp-research-task = task ⊕ 调查 ⊕ 材料",
    )

    session_payload = entity_instantiate.instantiate(
        project,
        template_id="stp-research-task",
        title="杀菌剂机理与案例证据链",
        slug="mechanism-survey",
        date=DEMO_DATE,
    )
    session = refs.resolve_session(str(Path(session_payload["entity_ref"])))
    log.add(
        "golden",
        "建任务 session（tag=task ⊕ survey ⊕ material）",
        "entity.instantiate",
        f"{session_payload['session_id']} features={session_payload['features']}",
    )

    _write(session.root / "index.md", _fungicide_body())
    log.add(
        "golden",
        "写页正文（锚点 {#goal}/{#progress}/{#conclusions}/{#survey}/{#materials} 保留）",
        "直接写 index.md",
        "plain 页正文权威",
    )

    # ---- File 挂载 + 材料库组件 ---------------------------------------
    if golden is not None:
        source_file = golden / FUNGICIDE_DIR / "analysis" / "findings" / "conflicts.json"
        payload_bytes = source_file.read_bytes()
        provenance = f"golden:{source_file.relative_to(golden).as_posix()}"
    else:
        payload_bytes = (
            json.dumps(EXCERPT_FUNGICIDE_CONFLICTS, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        provenance = "内置摘录（夹具）"
    attached = _attach_file(
        session, "fungicide-conflicts.json", payload_bytes, "application/json"
    )
    log.add(
        "golden",
        "材料挂载到 files/（File 字节 + 受管登记）",
        "演示绕行 _attach_file（wiki PutFile + 物化）",
        f"{attached['filename']} sha256={attached['sha256'][:12]}… 来源={provenance}",
    )

    component = entity_instantiate.add_component(
        session,
        template_id="cmp-materials",
        title="来源材料库",
        slug="source-library",
        date=DEMO_DATE,
    )
    component_ref = refs.resolve_entity(str(Path(component["entity_ref"])))
    _write(
        component_ref.root / "index.md",
        """## 索引摘要

81 份 v0 来源（`search/s-0001` … `s-0081`）的原文与抽取文本。按来源族分区：
市场/监管（s-0001…s-0006）、结构（s-0002/s-0032…s-0042）、机制（s-0043…s-0076）、
用户 PDF（s-0077…s-0081）。

## 材料说明

- 机制族：每分子 3–4 篇（2000s / 2010s / 2020s），正文重点与摘要分明。
- 用户 PDF 族：原件 + page-indexed-text 齐全，哈希可追溯（v0 `a-user-pdf-intake`）。
- 宿主页只写「材料见 来源材料库#FileId」——复杂度封在库内（A19 §2.10.2）。
""",
    )
    log.add(
        "golden",
        "下挂材料库组件（component:true，量大→分区）",
        "entity.add_component",
        f"{component['entity_id']} 对业务视图不可见",
    )

    # ---- network -------------------------------------------------------
    network_ops.init_network(session, created_at="2026-12-02T10:00:00+00:00")
    log.add("golden", "显式创建空网络", "network.init", f"{session.entity_id}/files/network.json")

    def node(**kwargs: Any) -> str:
        return network_ops.add_node(session, **kwargs)["node"]["node_id"]

    n_conclusion = node(
        type="structured",
        label="市场口径结论：以 IHS 2019 出厂口径为主锚",
        props={"part": "conclusions", "v0_conflict": "x-0001"},
        node_id="n-conclusion-market",
        created_at="2026-12-02T10:01:00+00:00",
    )
    n_species = node(
        type="structured",
        label="品种清单：只采用可确认品种（不引用存疑译名）",
        props={"part": "conclusions", "v0_conflict": "x-0002"},
        node_id="n-conclusion-species",
        created_at="2026-12-02T10:02:00+00:00",
    )
    source_nodes = {}
    for source_id, label, locator in (
        ("s-0003", "IHS Markit 2019 前 45 品种", "search/s-0003-ihs-top45-2019/meta.json"),
        ("s-0004", "QY Research 2023 市场规模", "search/s-0004-qyresearch-fungicides-2023/meta.json"),
        ("s-0005", "MRFR 2024 市场规模", "search/s-0005-mrfr-fungicides-2024/meta.json"),
    ):
        source_nodes[source_id] = node(
            type="source",
            label=label,
            props={"v0_source_id": source_id, "v0_path": locator},
            node_id=f"n-src-{source_id}",
            created_at="2026-12-02T10:03:00+00:00",
        )
    n_gap = node(
        type="gap",
        label="IHS 2019 第 8/12 位中文译名无法对应有效成分（v0 x-0002 未闭合）",
        props={"v0_conflict": "x-0002", "owner": "worker-a"},
        node_id="n-gap-fluconazole",
        created_at="2026-12-02T10:04:00+00:00",
    )
    log.add(
        "golden",
        "加节点（structured ×2 / source ×3 / gap ×1）",
        "network.add_node",
        "source 节点 props 记 v0 来源 id 与路径（无 url 可引用）",
    )

    for _source_id, source_node in source_nodes.items():
        network_ops.link(
            session,
            rel="basis",
            from_node=n_conclusion,
            to_node=source_node,
            note="口径不同，只作区间参考（v0 x-0001）",
            created_at="2026-12-02T10:05:00+00:00",
        )
    network_ops.link(
        session,
        rel="basis",
        from_node=n_species,
        to_node=source_nodes["s-0003"],
        note="品种清单取自 IHS 2019 前 15 品种中可确认者",
        created_at="2026-12-02T10:06:00+00:00",
    )
    network_ops.link(
        session,
        rel="contradiction",
        from_node=n_gap,
        to_node=n_species,
        note="存疑译名不进品种清单：gap 与清单结论保持显式张力",
        created_at="2026-12-02T10:07:00+00:00",
    )
    log.add(
        "golden",
        "连边（basis ×4 / contradiction ×1，反向 DAG）",
        "network.link",
        "结论 → 依据；gap ↔ 清单",
    )

    report = network_lint.lint_network(session)
    log.add(
        "golden",
        "网络体检",
        "network.lint",
        f"{report['status']}：{report['counts']['nodes']} 节点 / "
        f"{report['counts']['edges']} 边 / 开放矛盾 {report['open_contradiction_count']}",
    )

    # ---- 归档（结论切片） ----------------------------------------------
    published = archive_mod.publish(
        session,
        parts=["conclusions"],
        note="结论切片：市场口径 + 品种清单（供报告/其他 session 引用）",
    )
    log.add(
        "golden",
        "发布结论切片（部分归档 v1 = 结论节点 + basis 闭包）",
        "entity.archive.publish",
        f"{published['version']}：{published['nodes']} 节点（闭包 {published['closure_nodes']}）/ "
        f"{published['edges']} 边 / {published['lifecycle']}",
    )

    # ---- section 编排 ---------------------------------------------------
    section_payload = narrative_instantiate.instantiate(
        project,
        kind="section",
        template_id="ntl-session-section",
        title="杀菌剂机理调研（汇总）",
        slug="fungicide-programme",
        cites=[{"kind": "session", "id": session.entity_id, "note": "主线任务"}],
        date=DEMO_DATE,
    )
    section = refs.resolve_entity(str(Path(section_payload["entity_ref"])))
    _write(
        section.root / "body" / "index.md",
        """## 编排说明（纪要性=组合）

本 section 自身零标签；性质由持有拓扑决定：

- 主线任务 `task-20261202-mechanism-survey`：目标/进展/结论 + 调查登记 + 材料挂载。
- 材料库组件随宿主（业务视图不可见）；结论切片 v1 已发布，可供他人 cite。

推荐写法见 skill:minutes-thread（主 session 脉络 + 议题 session 集；会议变体见同 skill）。
""",
    )
    log.add(
        "golden",
        "建 section 并引用主线 session（跨级引用写入本级卡 cites[]）",
        "narrative.instantiate + cites",
        f"{section_payload['entity_id']} cites={len(section_payload['card']['cites'])}",
    )

    # ---- 体检 / 视图 ----------------------------------------------------
    session_report = check_mod.check_entity(session)
    section_report = check_mod.check_entity(section)
    listed = query_mod.list_sessions(project)
    view = views.project_view(project)
    coverage = views.coverage_matrix(project)
    project_report = check_mod.check_project(project)
    log.add(
        "golden",
        "实体体检 + 业务视图",
        "check_entity / check_project / views",
        f"session={session_report['status']} section={section_report['status']} "
        f"project={project_report['status']}；业务视图 session 数={len(listed['sessions'])}（组件不可见）",
    )

    return {
        "project": project,
        "project_id": project.project_id,
        "session": session,
        "session_id": session.entity_id,
        "section_id": section.entity_id,
        "component_id": component["entity_id"],
        "attached_files": [attached["filename"]],
        "attached_sha256": attached["sha256"],
        "archive": {
            "version": published["version"],
            "nodes": published["nodes"],
            "edges": published["edges"],
        },
        "network": {
            "nodes": report["counts"]["nodes"],
            "edges": report["counts"]["edges"],
            "open_contradictions": report["open_contradiction_count"],
        },
        "checks": {
            "session": session_report["status"],
            "section": section_report["status"],
            "project": project_report["status"],
        },
        "business_view_sessions": [row["session_id"] for row in listed["sessions"]],
        "coverage_rows": [row["session_id"] for row in coverage["rows"]],
        "view_totals": view["totals"],
    }


# ---------------------------------------------------------------------------
# 场景 B：MetaEngine（整理型 → 混合）
# ---------------------------------------------------------------------------


def _metaengine_topic_body() -> str:
    return """## 摘要

对齐红豆杉项目数据基础时，权威标品表最后一列被登记为 `no_ms2`（56 个 True），
但用户裁定它是表头错误，实际含义为 `has_ms2`；TaxaneSTD 合并输出只有 50 个 mol_id，
56 与 50 的差异仍未核对（v0 `synthesis/ledger.json` s-0005 → s-0008 → s-0009）。

## 正文

对齐议题实录（对话体；双方交替，见 skill:interactive-writing）：

首席研究员：这份标品表最后一列叫 no_ms2，但 56 个值都是 True，和 TaxaneSTD 合并出来的
50 个对不上。

主代理：两种解释——58 个化合物里 56 个没有 MS2，或者表头写反、实际是 56 个有 MS2。
前一种与后续用它做覆盖判断的用法矛盾。

首席研究员：表头是错的，实际就是 has_ms2。后面统一写「58 个化合物中 56 个
has_ms2=True」；50 的差异先留作待核对项。

主代理：收到。已把「表头错误 + 56/50 覆盖差异」分别登记为已裁定项与未闭合缺口。

## 参与方 {#participants}

- 首席研究员｜用户｜需求方：裁定表头语义，决定 50 个 mol_id 差异暂挂。
- 主代理｜研究助理｜执行方：核对数据、提出两种解释、登记缺口。

## 归档

（本话题不单独发布；结论进入「基线冻结」任务 session 与争论网络。）
"""


def _metaengine_task_body() -> str:
    return """## 摘要

把 v0 MetaEngine 项目的对齐结论冻结为可引用基线：layered story + 数据基础五层 +
工具栈边界（v0 `synthesis/ledger.json` r-0001 / r-0002 的 alignment 与 review 记录）。

## 正文

对齐不是「写报告」，是把确认过的事实冻结成基线快照，供后续研究按版本引用
（A19：归档=可演进版本切片；发布者/引用者解耦）。

## 目标 {#goal}

冻结当前对齐基线：故事主干、数据基础权威源、工具栈边界；未闭合项显式留缺口。

## 进展 {#progress}

- `r-0001`：双层故事结构（通用方法范式 + 紫杉烷科学应用）确认；`g-0001` alignment。
- `r-0002`：数据基础五层划分；权威标品表 = G 盘 TaxaneSTD 表（用户指定）。
- 表头语义由用户裁定（见话题 `ses-20261202-std-table-scope`）。

## 结论 {#conclusions}

- 基线：`synthesis/snapshots/storyline-aligned-v1/snapshot.json`（v0 已冻结）。
- 已裁定：`no_ms2` 为表头错误 → 58 个化合物中 56 个 has_ms2=True。
- 未闭合：56 个 has_ms2 与 TaxaneSTD 合并输出 50 个 mol_id 的覆盖差异（gap 节点）。

## 材料 {#materials}

- `metaengine-work-model.json`｜v0 `work-model/model.json` 摘录｜工作模型（20 项）
- `metaengine-storyline-snapshot.json`｜v0 `synthesis/snapshots/storyline-aligned-v1/snapshot.json` 摘录｜基线凭证

## 归档

（结论切片 v1 已发布：基线 + 已裁定项。）
"""


def run_metaengine(root: Path, space: Any, golden: Path | None, log: StepLog) -> dict[str, Any]:
    from study_arca import arca as arca_ops
    from study_arca import refs
    from study_arca.entity import archive as archive_mod
    from study_arca.entity import check as check_mod
    from study_arca.entity import instantiate as entity_instantiate
    from study_arca.network import lint as network_lint
    from study_arca.network import ops as network_ops
    from study_arca.narrative import instantiate as narrative_instantiate
    from study_arca.templates import registry as registry_mod
    from study_arca.templates import template as template_mod

    payload = arca_ops.new_project(
        space, title="紫杉烷基线对齐（P3.3 演示）", slug="metaengine", date=DEMO_DATE
    )
    project = refs.resolve_project(str(space.root / payload["project_id"]))
    log.add("MetaEngine", "建项目", "arca.new_project", payload["project_id"])

    registry = registry_mod.TemplateRegistry(project=project)
    register_builtins(registry)
    for data in PROJECT_TEMPLATES:
        registry.register(template_mod.parse_template(data), level="project")
    log.add(
        "MetaEngine",
        "注册模板（同批 builtin + 组合入口）",
        "templates.registry.register",
        "stp-interactive-topic / stp-work-task",
    )

    topic_payload = entity_instantiate.instantiate(
        project,
        template_id="stp-interactive-topic",
        title="标品表表头语义对齐",
        slug="std-table-scope",
        date=DEMO_DATE,
    )
    topic = refs.resolve_session(str(Path(topic_payload["entity_ref"])))
    _write(topic.root / "index.md", _metaengine_topic_body())
    log.add(
        "MetaEngine",
        "建话题 session（tag=topic ⊕ interactive，双方对话）",
        "entity.instantiate",
        f"{topic_payload['session_id']} features={topic_payload['features']}",
    )

    task_payload = entity_instantiate.instantiate(
        project,
        template_id="stp-work-task",
        title="对齐基线冻结",
        slug="baseline-freeze",
        date=DEMO_DATE,
    )
    task = refs.resolve_session(str(Path(task_payload["entity_ref"])))
    _write(task.root / "index.md", _metaengine_task_body())
    log.add(
        "MetaEngine",
        "建任务 session（tag=task ⊕ material，基线推进）",
        "entity.instantiate",
        f"{task_payload['session_id']} features={task_payload['features']}",
    )

    if golden is not None:
        work_model_file = golden / METAENGINE_DIR / "work-model" / "model.json"
        snapshot_file = (
            golden
            / METAENGINE_DIR
            / "synthesis"
            / "snapshots"
            / "storyline-aligned-v1"
            / "snapshot.json"
        )
        work_model_bytes = work_model_file.read_bytes()
        snapshot_bytes = snapshot_file.read_bytes()
        note = (
            f"golden:{work_model_file.relative_to(golden).as_posix()}"
            f" + {snapshot_file.relative_to(golden).as_posix()}"
        )
    else:
        work_model_bytes = (
            json.dumps(EXCERPT_METAENGINE_WORK_MODEL, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        snapshot_bytes = (
            json.dumps(EXCERPT_METAENGINE_SNAPSHOT, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        note = "内置摘录（夹具，两份内容不同）"
    first = _attach_file(task, "metaengine-work-model.json", work_model_bytes, "application/json")
    second = _attach_file(task, "metaengine-storyline-snapshot.json", snapshot_bytes, "application/json")
    log.add(
        "MetaEngine",
        "材料挂载 ×2（File + 受管登记；work-model 与基线快照是两份不同字节）",
        "演示绕行 _attach_file",
        f"{first['filename']} sha={first['sha256'][:12]}… / "
        f"{second['filename']} sha={second['sha256'][:12]}… 来源={note}",
    )

    network_ops.init_network(task, created_at="2026-12-02T11:00:00+00:00")
    network_ops.add_node(
        task,
        type="dispute",
        label="标品表表头语义：no_ms2 vs has_ms2",
        props={"v0_refs": ["s-0005", "s-0008", "s-0009"], "resolution": "用户裁定为表头错误"},
        refs=[{"kind": "session", "value": topic.entity_id, "note": "议题实录"}],
        node_id="n-dispute-header",
        created_at="2026-12-02T11:01:00+00:00",
    )
    n_literal = network_ops.add_node(
        task,
        type="structured",
        label="字面读法：58 个化合物中 56 个 no_ms2",
        props={"part": "conclusions", "position": "literal"},
        node_id="n-pos-literal",
        created_at="2026-12-02T11:02:00+00:00",
    )["node"]
    n_corrected = network_ops.add_node(
        task,
        type="structured",
        label="用户裁定：表头错误，实为 56 个 has_ms2=True",
        props={"part": "conclusions", "position": "corrected"},
        node_id="n-pos-corrected",
        created_at="2026-12-02T11:03:00+00:00",
    )["node"]
    n_gap = network_ops.add_node(
        task,
        type="gap",
        label="56 个 has_ms2 与 TaxaneSTD 合并输出 50 个 mol_id 的覆盖差异",
        props={"v0_refs": ["s-0009"], "status": "open"},
        node_id="n-gap-56-50",
        created_at="2026-12-02T11:04:00+00:00",
    )["node"]
    n_material = network_ops.add_node(
        task,
        type="material",
        label="对齐基线快照（storyline-aligned-v1）",
        props={"v0_snapshot": "synthesis/snapshots/storyline-aligned-v1/snapshot.json"},
        refs=[{"kind": "file", "value": second["sha256"], "note": "本 session files/ 内的快照摘录"}],
        node_id="n-mat-snapshot",
        created_at="2026-12-02T11:05:00+00:00",
    )["node"]
    log.add(
        "MetaEngine",
        "加节点（dispute / structured ×2 / gap / material）",
        "network.add_node",
        "dispute 节点 refs 指回议题 session；material 节点 refs 指 File 哈希",
    )

    network_ops.link(
        task,
        rel="contradiction",
        from_node=n_literal["node_id"],
        to_node=n_corrected["node_id"],
        note="同一列的表头语义互斥，用户裁定后者成立（v0 s-0009）",
        created_at="2026-12-02T11:06:00+00:00",
    )
    network_ops.link(
        task,
        rel="basis",
        from_node=n_gap["node_id"],
        to_node=n_corrected["node_id"],
        note="覆盖差异以已确认的 56 计数为前提",
        created_at="2026-12-02T11:07:00+00:00",
    )
    network_ops.link(
        task,
        rel="basis",
        from_node=n_corrected["node_id"],
        to_node=n_material["node_id"],
        note="裁定进入基线快照 v1",
        created_at="2026-12-02T11:08:00+00:00",
    )
    report = network_lint.lint_network(task)
    log.add(
        "MetaEngine",
        "连边（contradiction ×1 / basis ×2）+ 体检",
        "network.link / lint",
        f"{report['status']}：{report['counts']['nodes']} 节点 / "
        f"{report['counts']['edges']} 边 / 开放矛盾 {report['open_contradiction_count']}",
    )

    published = archive_mod.publish(task, parts=["conclusions"], note="基线 + 已裁定项（结论切片）")
    log.add(
        "MetaEngine",
        "发布结论切片（部分归档）",
        "entity.archive.publish",
        f"{published['version']}：{published['nodes']} 节点 / {published['lifecycle']}",
    )

    section_payload = narrative_instantiate.instantiate(
        project,
        kind="section",
        template_id="ntl-session-section",
        title="紫杉烷基线对齐（纪要）",
        slug="baseline-alignment",
        cites=[
            {"kind": "session", "id": topic.entity_id, "note": "主 session：议题脉络"},
            {"kind": "session", "id": task.entity_id, "note": "推进：基线冻结"},
        ],
        date=DEMO_DATE,
    )
    section = refs.resolve_entity(str(Path(section_payload["entity_ref"])))
    _write(
        section.root / "body" / "index.md",
        """## 编排说明（纪要=主 session + 议题 session 集）

- 主 session：`ses-20261202-std-table-scope`（脉络：对齐对话实录，双方标记）。
- 推进：`task-20261202-baseline-freeze`（目标/进展/结论 + 材料 + 争论网络）。
- 结构形态与推荐写法见 skill:minutes-thread（会议变体=多发言人/流程惯例）。

section 自身零标签：本 section 不声明「纪要」特征——纪要性是持有拓扑的自然结果。
""",
    )
    log.add(
        "MetaEngine",
        "建 section（主话题 session + 推进任务 session 同时持有）",
        "narrative.instantiate + cites",
        f"{section_payload['entity_id']} cites={len(section_payload['card']['cites'])}",
    )

    topic_report = check_mod.check_entity(topic)
    task_report = check_mod.check_entity(task)
    section_report = check_mod.check_entity(section)
    project_report = check_mod.check_project(project)
    log.add(
        "MetaEngine",
        "实体体检",
        "check_entity / check_project",
        f"topic={topic_report['status']} task={task_report['status']} "
        f"section={section_report['status']} project={project_report['status']}",
    )

    return {
        "project": project,
        "project_id": project.project_id,
        "topic_id": topic.entity_id,
        "task_id": task.entity_id,
        "section_id": section.entity_id,
        "network": {
            "nodes": report["counts"]["nodes"],
            "edges": report["counts"]["edges"],
            "open_contradictions": report["open_contradiction_count"],
        },
        "archive": {"version": published["version"], "nodes": published["nodes"]},
        "checks": {
            "topic": topic_report["status"],
            "task": task_report["status"],
            "section": section_report["status"],
            "project": project_report["status"],
        },
        "materials": [first["filename"], second["filename"]],
        "material_sha256": {
            first["filename"]: first["sha256"],
            second["filename"]: second["sha256"],
        },
    }


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def run_demo(
    workdir: Path | str, *, golden_root: Path | str | None = None, echo: bool = True
) -> dict[str, Any]:
    """跑两个场景，返回摘要（不依赖 CLI；测试直接调用）。"""

    from study_arca import arca as arca_ops
    from study_arca import refs

    root = Path(workdir).resolve()
    # 演示只允许新目录：--workdir 误指仓库/工作区父目录时，递归删除会毁树。
    # 语义选择「存在即拒」而不是「清理后重建」——演示本来就应该用新目录。
    if root.exists():
        raise FileExistsError(
            f"演示根目录已存在：{root}\n"
            "run_demo 只写新目录（不删除既有内容）；--workdir 请指向不存在的路径。"
        )
    root.mkdir(parents=True)

    golden = Path(golden_root).resolve() if golden_root is not None else None
    if golden is not None and not golden.is_dir():
        raise FileNotFoundError(f"golden 目录不存在：{golden}")

    arca_root = root / "arca"
    arca_ops.init_arca(arca_root, name="p33-demo", cache_path=root / "spaces.json")
    space_payload = arca_ops.create_space(
        arca_root, name="research", cache_path=root / "spaces.json"
    )
    space = refs.resolve_space(str(space_payload["space_ref"]))
    log = StepLog()
    log.add("golden", "建 arca 根容器 + Space", "arca.init_arca / create_space", space.space_id or "")

    result_fungicide = run_fungicide(root, space, golden, log)
    result_metaengine = run_metaengine(root, space, golden, log)
    result = {
        "workdir": str(root),
        "golden": str(golden) if golden is not None else None,
        "fungicide": {
            key: value
            for key, value in result_fungicide.items()
            if key not in ("project", "session")
        },
        "metaengine": {
            key: value for key, value in result_metaengine.items() if key != "project"
        },
        "steps": log.rows,
    }
    if echo:
        print("P3.3 端到端演示（A19 新范式）")
        print(f"演示根目录：{root}")
        print(f"golden：{golden if golden is not None else '（未使用；内置摘录字节）'}")
        print(log.render())
        print("\n=== 摘要 ===")
        print(
            json.dumps(
                {
                    "golden": {
                        "project": result_fungicide["project_id"],
                        "task": result_fungicide["session_id"],
                        "section": result_fungicide["section_id"],
                        "component": result_fungicide["component_id"],
                        "network": result_fungicide["network"],
                        "archive": result_fungicide["archive"],
                        "checks": result_fungicide["checks"],
                        "business_view_sessions": result_fungicide["business_view_sessions"],
                    },
                    "metaengine": {
                        "project": result_metaengine["project_id"],
                        "topic": result_metaengine["topic_id"],
                        "task": result_metaengine["task_id"],
                        "section": result_metaengine["section_id"],
                        "network": result_metaengine["network"],
                        "archive": result_metaengine["archive"],
                        "checks": result_metaengine["checks"],
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return result


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认 GBK：中文/箭头字符会炸，显式切 UTF-8（脚本输出即人读摘要）
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass
    parser = argparse.ArgumentParser(description="P3.3 业务编排端到端演示（A19 新范式）")
    parser.add_argument(
        "--workdir", default=None, help="演示根目录（必须不存在；缺省在系统临时目录下新建）"
    )
    parser.add_argument(
        "--golden",
        default=None,
        help=f"v0 golden 备份根目录（默认 {DEFAULT_GOLDEN}；不存在则用内置摘录）",
    )
    parser.add_argument("--no-golden", action="store_true", help="不读 golden，使用内置摘录字节")
    args = parser.parse_args(argv)

    if args.golden is not None:
        golden: Path | None = Path(args.golden)
    elif args.no_golden:
        golden = None
    else:
        golden = DEFAULT_GOLDEN if DEFAULT_GOLDEN.is_dir() else None

    # mkdtemp 返回已存在的空目录：run_demo 拒绝既有目录，因此再用一层不存在的 /run
    workdir = (
        Path(args.workdir)
        if args.workdir
        else Path(tempfile.mkdtemp(prefix="demo-p33-")) / "run"
    )
    run_demo(workdir, golden_root=golden, echo=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
