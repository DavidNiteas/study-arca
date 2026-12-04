"""派生视图（P3.2 ④）：**根页即索引** + 项目实体清单 + 收编覆盖矩阵。

设计权威：01 §2.2「根页即索引」（Space 根 Page 正文 = 项目登记，派生；与飞书同构）
+ 01 §2.9.3 引 v4 遗留概念「覆盖矩阵」+ A18（框架只给机制，不教下游做事）。

四个交付：

| 视图 | 落点 | 层 | 性质 |
|---|---|---|---|
| `project index <space>` | **Space 根页正文**的项目登记块 | 承载层 | 派生写入（受管刷新；只含登记事实） |
| `project view <project>` | **项目根页正文**的实体清单块 | 业务层 | 派生写入（受管刷新） |
| `project view --space <space>` | 不落盘 | 业务层 | **只读**视图（Space 业务汇总，JSON + stderr） |
| `project coverage <project>` | 不落盘 | 业务层 | **只读**视图（JSON + stderr 摘要） |

**分层口径（P3.2 hotfix，2026-12-02 用户裁定）**：Space 属于承载层（书架），根页是登记
入口，只允许出现**物理/登记事实**（名称、project_id、创建时间）；实体计数、lifecycle、
归档版本数等统计是业务层词汇，一律不得写进 Space 根页（否则组件 session 的透明性前提
被破坏）。业务统计的需求归 `project view`（项目级）与 `project view --space`（Space 级
只读汇总）——查询需求不等于页面需求，汇总不落盘就不污染承载层。

派生视图的写入口径（三条不变量）：

1. **只写「生成块」**：正文里用 `###### sa:generated:<name>:begin` /
   `###### sa:generated:<name>:end` 两行 H6 标题包住生成区域；块外的人工内容原样保留
   （根页/项目根页可能被业务写过导语）。为什么不用 HTML 注释：plain 页把 Raw HTML 判为
   「声明外语法」（`degraded_syntax` notice），视图一刷新就给整棵 Space 的 notice 添噪音；
   H6 是纯 Markdown 无损子集，生成块对承载层完全透明。
2. **正文不是受管 File**：手改 `index.md`（或整块删掉）**不报错**——它就是 plain 页的
   正文权威；下一次 `project index` / `project view` 受管重刷即覆盖生成块。
3. **幂等**：同一状态两次生成，字节一致（无时间戳、无随机、一切列表排序）；这是
   P1.5「投影永不手写」的确定性精神（视图 = 状态的纯函数）。

**读侧降档（P7.1）**：`project index` / `project view` / `project view --space` 的**读取**
用 `load_model_lenient(..., verify_files=False)` / `list_projects(..., verify_files=False)`
——跳过逐文件回读哈希（829MB Space 实测 2.2s → 1.0s），输出如实标注
`file_verify: "skipped"`。只读视图本就不承诺无损证明（一致性等级本就是 `mixed`），
降档不削弱既有承诺；`project index`/`project view` 的**写入**仍由 `save_space` 在落盘前
回读每个 File 字节比对声明（`_resolve_blobs`），不一致照样拒绝——失败封闭性不变。
`check` / `doctor` / `migrate verify` 不降档：它们的意义就是全量校验。
"""

from __future__ import annotations

import sys
from typing import Any, Iterable

from . import arca as arca_ops
from . import refs
from .entity import _substrate, card as card_mod, lifecycle
from .entity.component import is_component_card
from .entity.errors import SessionError
from .entity.kinds import BOOK, CHAPTER, SECTION, SESSION, EntityKind
from .refs import ProjectRef, SpaceRef

#: 生成块名（Space 根页的项目登记 / 项目根页的实体清单）
SPACE_INDEX_BLOCK = "space-index"
PROJECT_VIEW_BLOCK = "project-entities"

#: 视图里的固定顺序（四级）
VIEW_KINDS: tuple[EntityKind, ...] = (SESSION, SECTION, CHAPTER, BOOK)


def _begin(name: str) -> str:
    return f"###### sa:generated:{name}:begin"


def _end(name: str) -> str:
    return f"###### sa:generated:{name}:end"


#: 「生成物形状」的行（用于识别半截块留下的正文残留）：
#: 标题 / 小标题 / 引用说明 / 表格行 / 列表项 / 空行。
#: 只有连续命中这些形状的行才会被当成残留回滚——业务正文（普通段落）一律不动。
_GENERATED_LINE_PREFIXES = ("## ", "### ", "> ", "|", "- ")


def _generated_shape(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith(_GENERATED_LINE_PREFIXES)


def _strip_stray(text: str, name: str) -> str:
    """清理半截块的标记与正文残留，只保留**第一对**完整 begin/end（P3.2 终修 P3-1）。

    半截形态有三种，都必须在下一次刷新收敛回单块：

    - **仅剩 end**（begin 被手工删掉）：删掉游离 end，并把它前面连续的「生成物形状」行
      一起删掉（那是旧块正文的残留）；遇到普通段落即停手（业务内容不动）；
    - **仅剩 begin**（end 被删掉）：删掉游离 begin 与其后连续的生成物形状行；
    - **多块并存**（旧实现每次刷新追加一块）：只保留第一对，其余整对连正文删除。

    正常状态（恰好一对）是**逐字节 no-op**——幂等靠这一点。
    """

    lines = text.split("\n")
    keep = [True] * len(lines)
    begin, end = _begin(name), _end(name)
    seen_pair = False
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped == begin:
            # 找它自己的 end（**从 begin 往后找**：旧实现从 0 找，才会把旧 end 当成
            # 新块的 end，进而 stop < start 走上追加路径）
            match = index + 1
            while match < len(lines) and lines[match].strip() != end:
                match += 1
            if match >= len(lines):
                # 仅剩 begin：删标记 + 其后连续的生成物形状行
                keep[index] = False
                cursor = index + 1
                while cursor < len(lines) and _generated_shape(lines[cursor]):
                    keep[cursor] = False
                    cursor += 1
                index = cursor
                continue
            if seen_pair:
                # 多块并存：其余整对连正文删除
                for cursor in range(index, match + 1):
                    keep[cursor] = False
            else:
                seen_pair = True
            index = match + 1
            continue
        if stripped == end:
            # 游离 end（前面没有成对的 begin）：删标记 + 前面连续的生成物形状行
            keep[index] = False
            cursor = index - 1
            while cursor >= 0 and keep[cursor] and _generated_shape(lines[cursor]):
                keep[cursor] = False
                cursor -= 1
            index += 1
            continue
        index += 1
    return "\n".join(line for position, line in enumerate(lines) if keep[position])


def merge_block(existing: str, name: str, body: str) -> str:
    """把 `body` 合并进 `existing` 的生成块（幂等；块外内容原样保留）。

    收敛契约（P3.2 终修 P3-1）：任何半截块形态（只留 begin / 只留 end / 整块删 /
    多块并存）都在**下一次刷新**回到且仅回到一个块；之后每次刷新字节不变。
    """

    block = f"{_begin(name)}\n{body.rstrip()}\n{_end(name)}"
    text = _strip_stray(existing or "", name)
    start = text.find(_begin(name))
    if start != -1:
        stop = text.find(_end(name), start)
        if stop != -1:
            head = text[:start]
            tail = text[stop + len(_end(name)) :]
            return head + block + tail
    if text.strip():
        return text.rstrip() + "\n\n" + block + "\n"
    return block + "\n"


def _page_text(model: Any, page_id: str) -> str:
    record = model.pages.get(page_id)
    if record is None:
        return ""
    content = record.content
    return content if isinstance(content, str) else ""


# ---------------------------------------------------------------------------
# 实体清点（view / index / coverage 共用）
# ---------------------------------------------------------------------------


def _entity_rows(project: ProjectRef) -> tuple[list[dict[str, Any]], list[str]]:
    """项目下四级实体的清单行（坏卡不中断，进 `problems`）。"""

    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for kind in VIEW_KINDS:
        for root in sorted(refs.iter_entity_dirs(project.root, kind.name)):
            try:
                card = card_mod.load_card(refs.resolve_entity(str(root)))
            except (SessionError, refs.RefError) as exc:
                problems.append(f"{kind.name} {root.name}：{exc}")
                continue
            if is_component_card(card):
                # 组件 session 继承宿主身份：业务视图感知不到（P3.1R §2.10.4 透明性）
                continue
            archive = card.get("archive") or {}
            current = archive.get("current")
            coverage = (archive.get("parts") or {}).get(current) if current else None
            rows.append(
                {
                    "kind": kind.name,
                    "entity_id": card[kind.id_field],
                    "title": card["title"],
                    "lifecycle": lifecycle.derive(card),
                    "archive_current": current,
                    "archive_versions": len(archive.get("versions") or []),
                    "archive_coverage": list(coverage) if coverage else None,
                }
            )
    rows.sort(key=lambda row: (row["kind"], row["entity_id"]))
    return rows, problems


def _totals(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    totals: dict[str, Any] = {
        "total": 0,
        "by_kind": {kind.name: 0 for kind in VIEW_KINDS},
        "by_lifecycle": {state: 0 for state in lifecycle.LIFECYCLE_VALUES},
        "archive_versions": 0,
    }
    for row in rows:
        totals["total"] += 1
        totals["by_kind"][row["kind"]] += 1
        totals["by_lifecycle"][row["lifecycle"]] += 1
        totals["archive_versions"] += row["archive_versions"]
    return totals


def _project_status_line(totals: dict[str, Any]) -> str:
    kinds = totals["by_kind"]
    states = totals["by_lifecycle"]
    return (
        f"{totals['total']} 个实体（session {kinds['session']} / section {kinds['section']}"
        f" / chapter {kinds['chapter']} / book {kinds['book']}）"
        f"｜活动 {states['active']}｜挂起 {states['suspended']}｜归档 {states['archived']}"
        f"｜归档版本 {totals['archive_versions']}"
    )


# ---------------------------------------------------------------------------
# Space 根页索引
# ---------------------------------------------------------------------------


def project_index_body(projects: list[dict[str, Any]]) -> str:
    """根页索引正文（**只含登记事实**：名称 / project_id / 创建时间）。

    业务统计（实体计数、lifecycle、归档版本）**不进本块**——Space 是承载层，
    业务汇总见 `sa project view --space`。
    """

    lines = [
        "## 项目登记",
        "",
        "> 本段由 `sa project index` 受管刷新；业务汇总见 `sa project view --space`。",
        "",
    ]
    if not projects:
        lines.append("- （暂无项目）")
    for row in projects:
        created = row.get("created_at")
        stamp = created[:10] if isinstance(created, str) and len(created) >= 10 else "未知"
        lines.append(f"- **{row['name']}** — `{row['project_id']}` — 创建 {stamp}")
    return "\n".join(lines) + "\n"


def space_index(
    space_ref: str | None = None, *, start: Any = None, cache_path: Any = None
) -> dict[str, Any]:
    """生成/刷新 Space 根页正文的项目登记（受管写 Page 正文）。

    只读各项目 `record.json` 的登记字段，**不遍历实体卡**——索引不承载业务状态，
    也不再为统计而付出整树加载的代价。
    """

    space = (
        space_ref
        if isinstance(space_ref, SpaceRef)
        else refs.resolve_space(space_ref, start=start, cache_path=cache_path)
    )
    listing = arca_ops.list_projects(space, verify_files=False)
    projects: list[dict[str, Any]] = [
        {
            "project_id": row["project_id"],
            "name": row["name"],
            "created_at": row.get("created_at"),
        }
        for row in sorted(listing["projects"], key=lambda item: item["project_id"])
    ]
    problems = [
        f"{item['code']}: {item['message']}"
        for item in listing.get("structure_errors") or []
    ]

    body = project_index_body(projects)
    model, page_paths, errors, _notices = _substrate.load_model_lenient(
        space, verify_files=False
    )
    if model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:3])
        raise SessionError(f"Space 物理树不可用，无法刷新根页索引（{space.root}）：{detail}")
    root_page_id = model.root_page_id
    existing = _page_text(model, root_page_id)
    merged = merge_block(existing, SPACE_INDEX_BLOCK, body)
    # P7.3：复用刚加载的 model（load_space 的 stat 目录 + 写前字节校验兜底），
    # 省掉写入面第二次全量 load
    receipt = _substrate.write_page_text(
        space, page_id=root_page_id, text=merged, model=model, page_paths=page_paths
    )
    relative = page_paths.get(root_page_id) or ""
    return {
        "status": "committed",
        "command": "project index",
        # P7.1 读侧降档：本次 load 跳过逐文件哈希回读；写入由 save_space 逐字节复核兜底
        "file_verify": "skipped",
        # P7.3：派生写入本轮只发布变了的产物；口径如实给在 write_verify 里
        "write_verify": receipt.get("save_verify"),
        "space_ref": str(space.root),
        "space_id": space.space_id,
        "root_page_id": root_page_id,
        "count": len(projects),
        "projects": projects,
        "problems": problems,
        "block": SPACE_INDEX_BLOCK,
        "page_revision": receipt["page_revision"],
        "content_sha256": receipt["content_sha256"],
        "content_bytes": receipt["content_bytes"],
        "root_page": f"{relative}/index.md" if relative else "index.md",
    }


# ---------------------------------------------------------------------------
# Space 级业务汇总（只读；原根页索引的业务内容迁到这里）
# ---------------------------------------------------------------------------


def space_view(
    space_ref: str | None = None, *, start: Any = None, cache_path: Any = None
) -> dict[str, Any]:
    """Space 级业务汇总（**只读，不落盘**）：各项目实体计数 + lifecycle 统计。

    这是查询需求的去处，不是页面需求：结果只走 JSON + stderr，不写 Space 根页，
    承载层因此不必认识「实体 / 活动 / 归档」这些业务词汇。
    """

    space = (
        space_ref
        if isinstance(space_ref, SpaceRef)
        else refs.resolve_space(space_ref, start=start, cache_path=cache_path)
    )
    listing = arca_ops.list_projects(space, verify_files=False)
    problems = [
        f"{item['code']}: {item['message']}"
        for item in listing.get("structure_errors") or []
    ]
    aggregate: dict[str, Any] = {
        "total": 0,
        "by_kind": {kind.name: 0 for kind in VIEW_KINDS},
        "by_lifecycle": {state: 0 for state in lifecycle.LIFECYCLE_VALUES},
        "archive_versions": 0,
    }
    projects: list[dict[str, Any]] = []
    for row in sorted(listing["projects"], key=lambda item: item["project_id"]):
        project = ProjectRef(space_ref=space, project_id=row["project_id"])
        entity_rows, row_problems = _entity_rows(project)
        problems.extend(f"{row['project_id']}: {item}" for item in row_problems)
        totals = _totals(entity_rows)
        aggregate["total"] += totals["total"]
        aggregate["archive_versions"] += totals["archive_versions"]
        for kind_name, value in totals["by_kind"].items():
            aggregate["by_kind"][kind_name] += value
        for state, value in totals["by_lifecycle"].items():
            aggregate["by_lifecycle"][state] += value
        projects.append(
            {
                "project_id": row["project_id"],
                "name": row["name"],
                "totals": totals,
            }
        )
    return {
        "status": "ok",
        "command": "project view",
        "scope": "space",
        "file_verify": "skipped",
        "space_id": space.space_id,
        "space_ref": str(space.root),
        "project_count": len(projects),
        "count": aggregate["total"],
        "totals": aggregate,
        "projects": projects,
        "problems": problems,
        "note": (
            "只读视图：Space 级业务汇总不落盘；承载层根页只登记物理/登记事实"
            "（project index），业务统计走本视图（按需查询）"
        ),
    }


def space_view_lines(report: dict[str, Any]) -> list[str]:
    """Space 级业务汇总的人读摘要（stderr）。"""

    lines = [
        f"== Space 业务汇总 {report['space_id']}：{report['project_count']} 个项目 / "
        f"{report['count']} 个实体 =="
    ]
    for row in report["projects"]:
        lines.append(f"  {row['project_id']}（{row['name']}）：{_project_status_line(row['totals'])}")
    lines.append(f"  [合计] {_project_status_line(report['totals'])}")
    if report["problems"]:
        lines.append(f"  [WARN] {len(report['problems'])} 项读取问题：{report['problems'][:3]}")
    if report.get("file_verify") == "skipped":
        lines.append("  [INFO] 只读视图：本次 load 跳过逐文件哈希校验（file_verify=skipped）")
    return lines


def print_space_view(report: dict[str, Any]) -> None:
    for line in space_view_lines(report):
        print(line, file=sys.stderr)


# ---------------------------------------------------------------------------
# 项目实体清单
# ---------------------------------------------------------------------------


def _archive_phrase(row: dict[str, Any]) -> str:
    """归档摘要（P3.3 W12）：把「已发布切片」与「生命周期」拆成两个维度。

    旧文案 `归档 v1（共 1 版）· active` 易被读成「归档了为什么还活动」；部分归档只声明
    「这一片可以拿去用」，不改 lifecycle。新文案：`已发布 v1（部分：conclusions）`。
    """

    current = row.get("archive_current")
    if not current:
        return "无归档切片"
    coverage = row.get("archive_coverage")
    scope = f"部分：{', '.join(coverage)}" if coverage else "全部"
    return f"已发布 {current}（{scope}）"


def project_view_body(rows: list[dict[str, Any]], totals: dict[str, Any]) -> str:
    """项目根页的实体清单正文（确定性渲染）。"""

    lines = [
        "## 实体清单",
        "",
        "> 本段由 `sa project view` 受管刷新（派生视图，块外内容原样保留）。",
        "",
        "| 级 | 总数 | 活动 | 挂起 | 归档 | 归档版本 |",
        "|---|---|---|---|---|---|",
    ]
    for kind in VIEW_KINDS:
        kind_rows = [row for row in rows if row["kind"] == kind.name]
        states = {state: 0 for state in lifecycle.LIFECYCLE_VALUES}
        versions = 0
        for row in kind_rows:
            states[row["lifecycle"]] += 1
            versions += row["archive_versions"]
        lines.append(
            f"| {kind.name} | {len(kind_rows)} | {states['active']} | {states['suspended']}"
            f" | {states['archived']} | {versions} |"
        )
    lines.append(
        f"| **合计** | {totals['total']} | {totals['by_lifecycle']['active']} | "
        f"{totals['by_lifecycle']['suspended']} | {totals['by_lifecycle']['archived']} | "
        f"{totals['archive_versions']} |"
    )
    if rows:
        lines.append("")
        for kind in VIEW_KINDS:
            kind_rows = [row for row in rows if row["kind"] == kind.name]
            if not kind_rows:
                continue
            lines.append(f"### {kind.name}")
            for row in kind_rows:
                lines.append(
                    f"- `{row['entity_id']}` {row['title']} ｜ "
                    f"{_archive_phrase(row)}｜ lifecycle: {row['lifecycle']}"
                )
            lines.append("")
        lines.pop()
    else:
        lines.append("")
        lines.append("- （项目内暂无实体）")
    return "\n".join(lines) + "\n"


def project_view(project: ProjectRef) -> dict[str, Any]:
    """生成/刷新项目根页正文的实体清单段落（**受管写 Page 正文，不是只读**）。

    警示（P3-7）：本函数会 `write_page_text` 刷新根页的受管块，**改变 Space 语义
    哈希**；只读汇总请用 ``project_view_space``/``coverage_matrix``。P4.4 基线快照
    前后不要把它当只读命令混用。
    """

    if not isinstance(project, ProjectRef):
        raise SessionError(f"project 必须是 ProjectRef：{project!r}")
    rows, problems = _entity_rows(project)
    totals = _totals(rows)
    body = project_view_body(rows, totals)

    record = refs.read_project_record(project.root)
    root_page_id = record.get("root_page_id")
    model, _page_paths, errors, _notices = _substrate.load_model_lenient(
        project.space_ref, verify_files=False
    )
    if model is None or not isinstance(root_page_id, str) or root_page_id not in model.pages:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:3])
        raise SessionError(
            f"项目根页不可用（root_page_id={root_page_id!r}）：{project.root}"
            + (f"（{detail}）" if detail else "")
        )
    existing = _page_text(model, root_page_id)
    merged = merge_block(existing, PROJECT_VIEW_BLOCK, body)
    receipt = _substrate.write_page_text(
        project.space_ref,
        page_id=root_page_id,
        text=merged,
        model=model,
        page_paths=_page_paths,
    )
    return {
        "status": "committed",
        "command": "project view",
        "file_verify": "skipped",
        "write_verify": receipt.get("save_verify"),
        "project_id": project.project_id,
        "project_ref": str(project.root),
        "root_page_id": root_page_id,
        "count": totals["total"],
        "totals": totals,
        "entities": rows,
        "problems": problems,
        "block": PROJECT_VIEW_BLOCK,
        "page_revision": receipt["page_revision"],
        "content_sha256": receipt["content_sha256"],
        "content_bytes": receipt["content_bytes"],
    }


# ---------------------------------------------------------------------------
# 覆盖矩阵（只读）
# ---------------------------------------------------------------------------


def _narrative_entities(project: ProjectRef) -> list[Any]:
    found: list[Any] = []
    for kind in (SECTION, CHAPTER, BOOK):
        for root in sorted(refs.iter_entity_dirs(project.root, kind.name)):
            try:
                found.append(refs.resolve_entity(str(root)))
            except (SessionError, refs.RefError):
                continue
    return found


def _network_signals(entity: Any) -> tuple[dict[str, Any], str | None]:
    """读一个叙事实体的迷你网络，产出 `(session_id -> 信号, 问题说明)`。"""

    from .network import model as net_model
    from .network.errors import NetworkError

    if not entity.network_path.exists():
        return {}, None
    try:
        network = net_model.load_network(entity)
    except NetworkError as exc:
        return {}, f"{entity.kind} {entity.entity_id} 的网络不可用：{exc}"
    signals: dict[str, dict[str, list[str]]] = {}
    for node in network["nodes"]:
        for entry in node.get("refs") or []:
            if entry.get("kind") != "session":
                continue
            bucket = signals.setdefault(
                entry["value"], {"net_refs": [], "forks": []}
            )
            if entity.entity_id not in bucket["net_refs"]:
                bucket["net_refs"].append(entity.entity_id)
        source = node.get("forked_from")
        if isinstance(source, dict) and source.get("session_id"):
            bucket = signals.setdefault(
                source["session_id"], {"net_refs": [], "forks": []}
            )
            label = f"{entity.entity_id}@{source.get('archive_version') or '?'}"
            if label not in bucket["forks"]:
                bucket["forks"].append(label)
    return signals, None


def coverage_matrix(project: ProjectRef) -> dict[str, Any]:
    """哪些 session 已被叙事层收编、哪些还没有（**只读**；A18：不产出编排建议）。

    判定规则（三层信号，任一成立即「已收编」）：

    1. `cites`：某个 section/chapter/book 的卡 `cites[]` 直指该 session（含跨项目写法）；
    2. `net_refs`：某个叙事实体的迷你网络里有节点 `refs` 指向该 session；
    3. `forks`：某个叙事实体的迷你网络里有节点 `forked_from.session_id` 是该 session
       （最严格的一层：内容级收编，且记着具体归档版本）。

    三条并列给出，**不合并成一个打分**——「结构上引了」与「内容里真用了」是两件事，
    视图只报事实，判断归业务（A18）。
    """

    if not isinstance(project, ProjectRef):
        raise SessionError(f"project 必须是 ProjectRef：{project!r}")

    sessions: list[dict[str, Any]] = []
    for root in sorted(refs.iter_entity_dirs(project.root, "session")):
        try:
            candidate = refs.resolve_entity(str(root))
            card = card_mod.load_card(candidate)
        except (SessionError, refs.RefError) as exc:
            sessions.append(
                {
                    "session_id": root.name,
                    "title": None,
                    "lifecycle": "unknown",
                    "archive_versions": 0,
                    "error": str(exc),
                    "signals": {"cites": [], "net_refs": [], "forks": []},
                    "covered": False,
                }
            )
            continue
        if is_component_card(card):
            # 透明性：组件不是业务 session，覆盖矩阵看不见它
            continue
        archive = card.get("archive") or {}
        sessions.append(
            {
                "session_id": card["session_id"],
                "title": card["title"],
                "lifecycle": lifecycle.derive(card),
                "archive_versions": len(archive.get("versions") or []),
                "archive_current": archive.get("current"),
                "signals": {"cites": [], "net_refs": [], "forks": []},
                "covered": False,
            }
        )

    by_id = {row["session_id"]: row for row in sessions}
    problems: list[str] = []

    for entity in _narrative_entities(project):
        try:
            card = card_mod.load_card(entity)
        except SessionError as exc:
            problems.append(f"{entity.kind} {entity.entity_id} 的卡不可用：{exc}")
            continue
        for entry in card.get("cites") or []:
            if entry.get("kind") != "session":
                continue
            project_id = entry.get("project_id")
            if project_id not in (None, project.project_id):
                continue
            row = by_id.get(entry.get("id"))
            if row is not None and entity.entity_id not in row["signals"]["cites"]:
                row["signals"]["cites"].append(entity.entity_id)
        signals, problem = _network_signals(entity)
        if problem:
            problems.append(problem)
        for session_id, bucket in signals.items():
            row = by_id.get(session_id)
            if row is None:
                continue
            for key in ("net_refs", "forks"):
                for item in bucket[key]:
                    if item not in row["signals"][key]:
                        row["signals"][key].append(item)

    for row in sessions:
        for key in ("cites", "net_refs", "forks"):
            row["signals"][key].sort()
        row["covered_by"] = sorted(
            {
                item
                for key in ("cites", "net_refs", "forks")
                for item in row["signals"][key]
            }
        )
        row["covered"] = bool(row["covered_by"])

    uncovered = [row["session_id"] for row in sessions if not row["covered"]]
    by_signal = {
        key: sum(1 for row in sessions if row["signals"][key]) for key in ("cites", "net_refs", "forks")
    }
    return {
        "status": "ok",
        "command": "project coverage",
        "project_id": project.project_id,
        "project_ref": str(project.root),
        "sessions": len(sessions),
        "covered": len(sessions) - len(uncovered),
        "uncovered": uncovered,
        "by_signal": by_signal,
        "rows": sessions,
        "problems": problems,
        "note": "只读视图：只报哪些 session 已被叙事层收编，不产出编排建议（A18）",
    }


def coverage_lines(report: dict[str, Any]) -> list[str]:
    """覆盖矩阵的人读摘要（stderr）。"""

    lines = [
        f"== 覆盖矩阵 {report['project_id']}：{report['covered']}/{report['sessions']} 个 session "
        f"已被叙事层收编（cites {report['by_signal']['cites']} / 网络 refs "
        f"{report['by_signal']['net_refs']} / fork {report['by_signal']['forks']}）=="
    ]
    for row in report["rows"]:
        mark = "已收编" if row["covered"] else "未收编"
        lines.append(
            f"  {row['session_id']} · {row['lifecycle']} · 归档 {row['archive_versions']} 版"
            f" · {mark}"
            + (f"（{', '.join(row['covered_by'])}）" if row["covered_by"] else "")
        )
    if report["problems"]:
        lines.append(f"  [WARN] {len(report['problems'])} 项读取问题：{report['problems'][:3]}")
    return lines


def print_coverage(report: dict[str, Any]) -> None:
    for line in coverage_lines(report):
        print(line, file=sys.stderr)


__all__ = [
    "PROJECT_VIEW_BLOCK",
    "SPACE_INDEX_BLOCK",
    "VIEW_KINDS",
    "coverage_lines",
    "coverage_matrix",
    "merge_block",
    "print_coverage",
    "print_space_view",
    "project_index_body",
    "project_view",
    "project_view_body",
    "space_index",
    "space_view",
    "space_view_lines",
]
