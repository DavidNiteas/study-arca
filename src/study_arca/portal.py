"""view 门户（V1 底座 + V2 内容）：把本 session 渲染成派生静态站。

门户**不是发布产物**，是 view session 的本地呈现入口；全部文件都是派生件，落在
``<session>/__cache__/portal/``（gitignored，可随时重建，`clean` 只删这一处）。

V1 底座 + V2 内容（网络 / 引用 / 材料 / 对象复制）：

| 命令 | 行为 |
|---|---|
| `sa view portal build <session>` | 读 session（只读）→ 写 `__cache__/portal/` |
| `sa view portal open <session>`  | 先 build，再用可注入 opener 打开 `index.html` |
| `sa view portal clean <session>` | 只删该 session 的门户目录（幂等，拒符号链接） |

落位（01 §6 裁定 / 补充裁定）：

```text
<session>/__cache__/portal/
├── index.html              # 概览 + 导航 + 网络(SVG) / 引用 / 材料段
├── pages/<part>.html       # 每个 part 一页（inline 切段 / 子页整页）
├── assets/<sha>            # 被正文/网络引用的对象（按 sha 复制；未引用不复制）
├── data/portal.json        # sa.portal/1 派生索引
└── style.css
```

读写口径（三条红线）：

1. **只读 session**：`load_model_lenient(verify_files=False)`——不逐文件回哈希、不写
   `.wiki/catalog.json`；除 `__cache__/portal/` 外**零写入**。唯一豁免：Space 根
   `.gitignore` 由 `ensure_space_gitignore` 幂等补齐 `**/__cache__/`（裁定 4，通常已
   `kept`，且发生在模型加载成功之后）。
2. **渲染不越权**：复用 :func:`render.parse_markdown` 的结构解析，行内一律走
   :func:`render.safe_inline`（`html.escape(quote=True)`）——现有 `_inline` 的
   `quote=False` 把裸 `"` 留在文本里，拼进属性即注入。
3. **幂等**：同一状态两次 build，除 `data/portal.json` 的 `built_at` 外字节一致；
   HTML 不含时间戳，重 rebuild 逐字节稳定。build 起始清空 `pages/` 与 `assets/`，
   不留旧页、旧对象。

V2 内容段：

- **网络**：`index.html` 内联 `<details>` + `view_svg.render_network_svg` 生成的 SVG；
  `portal.json.network` 记节点/边计数与按类型/关系分布。
- **引用**：读 `files/citations.json`，默认 `verify_status="not_checked"`；
  `--verify-citations` 才调 :func:`citation.verify_entity`（默认不解析 commit）。
- **材料**：列本 session manifest 全部条目，被引用复制者标 `copied`，上游引用标
  `reference-only`。
- **对象复制**：只复制被正文图片 / 网络 `kind=file` 引用解析到的对象到 `assets/<sha>`；
  源必须在 `__files__` 子树内、目标必须在门户目录内；总量超 50 MiB 只告警不阻断。
  正文图片解析顺序：所在页 manifest → 本 session 其它页 manifest（唯一命中）→ missing
  （同名多页命中不猜，记 `ambiguous_source`）；`http(s):` / `data:` 外链原样渲染、不算缺失。
- **缺失降级**：对象缺失 → 页面占位 + `missing_objects[]`（含原始引用串 `source`）；
  `ref` 条目 → `reference-only` 占位（不算 missing、不复制）。

文件名编码：part 名到 `pages/<slug>.html` 用**可逆编码**（`[a-z0-9-]` 原样、
`.`→`_2e`、`_`→`_5f`），不同 part 绝不折叠为同一路径；build 前再做一次 slug
去重，重复即 fail-closed。
"""

from __future__ import annotations

import html
import json
import os
import posixpath
import shutil
import stat
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from arca_wiki import fsops as wiki_fsops
from arca_wiki.adapters.filesystem import layout as wiki_layout
from arca_wiki.adapters.filesystem.layout import FILES_DIR, OBJECTS_DIR_NAME
from arca_wiki.adapters.filesystem.objects import is_lfs_pointer
from arca_wiki.core.content.file import STORAGE_OBJECTS

from . import citation, commit_reader, refs, render
from . import view_svg
from .entity import _substrate, card as card_mod, lifecycle
from .entity import page as page_mod
from .entity.errors import SessionError
from .network import model as network_model
from .network.errors import NetworkError
from .refs import SessionRef


PORTAL_SCHEMA = "sa.portal/1"
CACHE_DIRNAME = "__cache__"
PORTAL_DIRNAME = "portal"
PAGES_DIRNAME = "pages"
DATA_DIRNAME = "data"
ASSETS_DIRNAME = "assets"
INDEX_NAME = "index.html"
PORTAL_JSON_NAME = "portal.json"
STYLE_NAME = "style.css"

#: 被引用对象复制的总量告警阈值（裁定 6：超 50 MiB 只记 warning，不设硬上限）。
ASSET_TOTAL_WARN_BYTES = 50 * 1024 * 1024
#: 引用校验状态（默认不实时 verify，用 ``not_checked`` 占位）。
CITATION_NOT_CHECKED = "not_checked"


# ---------------------------------------------------------------------------
# 路径与解析
# ---------------------------------------------------------------------------


def portal_dir(session: SessionRef | str | Path) -> Path:
    """门户根：`<session>/__cache__/portal`（session 可直接给引用或目录）。"""

    resolved = _as_session(session)
    return resolved.root / CACHE_DIRNAME / PORTAL_DIRNAME


def _as_session(target: SessionRef | str | Path) -> SessionRef:
    if isinstance(target, SessionRef):
        return target
    return refs.resolve_session(target, start=Path.cwd())


#: 门户页文件名允许直接保留的字符（其余可逆编码）。`PART_RE` 已把 part 限为
#: 小写 ASCII（`[a-z0-9]` + `.`/`_`/`-`），所以这里只需稳定处理 `.` 与 `_`。
_SLUG_LITERAL = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")
#: 编码后 slug 的安全上限：Windows 单段文件名上限 255 字节，留足余量与 `.html` 后缀。
_MAX_SLUG_LEN = 120


def _slugify_part(part: str) -> str:
    """part → 门户页文件名基：**可逆编码**，不同 part 名绝不折叠为同一路径。

    保留 `[a-z0-9-]` 原样（常见名可读）；其余字符编码为 `_<2 位十六进制>`：
    `.`→`_2e`、`_`→`_5f`、大写→`_41`…。引入符 `_` 只作为转义起点出现（字面 `_` 自身
    编码为 `_5f`），因此编码是单射且可反解。`PART_RE` 已保证 part 为小写 ASCII，
    故 2 位十六进制足以覆盖全部输入字符。
    """

    out: list[str] = []
    for ch in part:
        if ch in _SLUG_LITERAL:
            out.append(ch)
        else:
            codepoint = ord(ch)
            if codepoint > 0xFF:
                raise SessionError(
                    f"part 名含非 ASCII 字符，门户无法安全编码：{part!r}"
                )
            out.append(f"_{codepoint:02x}")
    slug = "".join(out) or "part"
    if len(slug) > _MAX_SLUG_LEN:
        raise SessionError(
            f"part 名编码后 slug 过长（{len(slug)} > {_MAX_SLUG_LEN}）：{part!r}"
            "——Windows 单段文件名上限 255 字节，请缩短 part 名"
        )
    return slug


def _page_rel(page_paths: Mapping[str, str], page_id: str) -> str | None:
    return page_paths.get(page_id)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Markdown → HTML（安全子集：复用 parse_markdown 的结构，行内走 safe_inline）
# ---------------------------------------------------------------------------


def _slice_section(text: str, part: str, title: str) -> tuple[str, int, str] | None:
    """从 `__index__.md` 按 part 锚点/标题切出该段。

    复用 :func:`entity.page._heading_matches` 的同一套判据（先认 `{#part}` 锚点，
    再退回人读标题前缀）；结束于下一个 `##`/`#` 标题。

    返回 ``(正文 Markdown, 标题行下标, 标题行文本)``；找不到返回 ``None``。标题行本身
    不进入正文（页面 h1 已给出 part 标题）。返回下标供 build 侧做「重复切片目标」检测。
    """

    lines = text.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if page_mod._heading_matches(line, part, title)),
        None,
    )
    if start is None:
        return None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("# ") or stripped.startswith("## "):
            end = index
            break
    return "\n".join(lines[start + 1 : end]), start, lines[start].strip()


def _strip_leading_heading(text: str, part: str, title: str) -> str:
    """子页正文若以同名 `##` 标题开头，去掉标题行（页面 h1 已给出 part 标题）。"""

    lines = text.splitlines()
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index < len(lines):
        candidate = lines[index].strip()
        if page_mod._heading_matches(lines[index], part, title) or candidate.startswith("## "):
            return "\n".join(lines[index + 1 :])
    return text


def _render_markdown(
    markdown: str,
    title: str,
    figure_renderer: Callable[[Mapping[str, Any]], str] | None = None,
) -> str:
    """把一段 Markdown 渲染为 HTML 块串（安全子集，不做 raw HTML 透传）。

    前置一个合成 ``# 标题``（文档标题，不输出）+ ``## 标题``（保证无标题正文也能被
    `parse_markdown` 收进 section）。合成 H1 让 ``title`` 已被占用，正文里**首个 `# `
    H1 不会被 `parse_markdown` 当成 document title 吞掉**；首个 section（合成
    `## 标题`）的标题不输出（页面本身已有 `<h1>`），正文自带的 `#` 降级为 `<h2>` 渲染。

    ``figure_renderer``：图片 block 的渲染回调（门户据此把正文图片解析到 manifest、
    复制对象或给缺失 / reference-only 占位）。缺省退回纯占位（不内联）。
    """

    lines = markdown.splitlines()
    first = next((line for line in lines if line.strip()), "")
    if first.strip().startswith("# ") and not first.strip().startswith("## "):
        # 首行即 `# H1`：降为 `##`。必须用 strip 后的内容重建，行首缩进不能掺进
        # 标题文本（否则会渲染出字面量 `#`）。
        index = lines.index(first)
        lines[index] = "## " + first.strip()[2:]
        markdown = "\n".join(lines)

    document = render.parse_markdown(f"# {title}\n\n## {title}\n\n{markdown}")
    chunks: list[str] = []
    for position, section in enumerate(document["sections"]):
        if position == 0:
            chunks.extend(_render_block(block, figure_renderer) for block in section["blocks"])
        else:
            chunks.append(
                f'<h2 class="subsection">{render.safe_inline(section["title"])}</h2>'
            )
            chunks.extend(_render_block(block, figure_renderer) for block in section["blocks"])
    return "\n".join(item for item in chunks if item)


def _render_block(
    block: Mapping[str, Any],
    figure_renderer: Callable[[Mapping[str, Any]], str] | None = None,
) -> str:
    """单个 block 的 HTML（与 `render._render_block` 同构，但行内/属性一律安全转义）。"""

    kind = block["type"]
    layer = html.escape(str(block.get("layer", "fact")), quote=True)
    attrs = f'data-layer="{layer}"'
    inline = render.safe_inline
    if kind == "heading":
        level = int(block["level"])
        return f'<h{level} class="subheading">{inline(block["text"])}</h{level}>'
    if kind == "paragraph":
        return f'<p class="block" {attrs}>{inline(block["text"])}</p>'
    if kind == "callout":
        return f'<div class="block callout" {attrs}><div>{inline(block["text"])}</div></div>'
    if kind == "list":
        tag = "ol" if block.get("ordered") else "ul"
        items = "".join(f"<li>{inline(item)}</li>" for item in block["items"])
        return f'<{tag} class="block" {attrs}>{items}</{tag}>'
    if kind == "table":
        head = "".join(f"<th>{inline(cell)}</th>" for cell in block["columns"])
        body = "".join(
            "<tr>" + "".join(f"<td>{inline(cell)}</td>" for cell in row) + "</tr>"
            for row in block["rows"]
        )
        return (
            f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>"
        )
    if kind == "figure":
        if figure_renderer is not None:
            return figure_renderer(block)
        source = html.escape(str(block.get("src", "")), quote=True)
        caption = inline(block.get("caption", ""))
        return (
            f'<figure class="block" {attrs}><div class="missing">'
            f"图片（门户未内联，源：{source}）</div>"
            f"<figcaption>{caption}</figcaption></figure>"
        )
    if kind == "code":
        return (
            f'<pre class="block" {attrs}><code>{html.escape(block["text"])}</code></pre>'
        )
    return ""


# ---------------------------------------------------------------------------
# 页面模板
# ---------------------------------------------------------------------------


_CSS = """\
:root{--ink:#1f2937;--muted:#6b7280;--line:#e5e7eb;--soft:#f8fafc;--accent:#2f5d8a}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--ink);line-height:1.75;font-size:15.5px;
font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif}
a{color:var(--accent)}
.wrap{max-width:960px;margin:0 auto;padding:36px 24px 72px}
.kicker{font-size:12px;letter-spacing:.14em;color:var(--accent);font-weight:700;text-transform:uppercase}
h1{font-size:30px;line-height:1.3;margin:8px 0 14px}
.meta{color:var(--muted);font-size:12.5px;display:flex;gap:14px;flex-wrap:wrap;margin-bottom:16px}
.card{border:1px solid var(--line);background:var(--soft);border-radius:10px;padding:14px 18px;margin:14px 0 26px}
.card dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0;font-size:13px}
.card dt{color:var(--muted)}
.card dd{margin:0}
nav ol{padding-left:22px;margin:8px 0}
nav li{margin:6px 0}
.part-kind{color:var(--muted);font-size:11px;margin-left:8px}
.crumbs{font-size:12.5px;color:var(--muted);margin-bottom:18px}
article h2{border-bottom:1px solid var(--line);padding-bottom:6px;margin:26px 0 12px}
article p{margin:10px 0}
.block{position:relative}
.callout{border-left:4px solid #c07a34;background:#fdfaf5;padding:10px 14px;border-radius:0 8px 8px 0;margin:12px 0}
code{background:#f3f4f6;padding:2px 5px;border-radius:4px;font-size:90%}
pre{background:#0f172a;color:#e5e7eb;padding:14px 16px;border-radius:8px;overflow:auto;font-size:12.5px}
pre code{background:none;padding:0;color:inherit}
.table-wrap{overflow:auto;margin:12px 0;border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{background:var(--soft)}
.missing{padding:18px;border:1px dashed #cbd5e1;color:var(--muted);border-radius:8px}
.muted{color:var(--muted)}
section.network,section.citations,section.materials,section.missing-objects{margin:26px 0}
section h2{border-bottom:1px solid var(--line);padding-bottom:6px}
details.network-details{border:1px solid var(--line);border-radius:8px;padding:10px 14px;background:var(--soft)}
details.network-details summary{cursor:pointer;font-weight:700;color:var(--ink)}
.network-figure{overflow:auto;margin:12px 0}
.network-svg{max-width:100%;height:auto}
.network-stats{display:flex;gap:18px;flex-wrap:wrap;color:var(--muted);font-size:12px}
.status{font-size:11px;padding:1px 7px;border-radius:999px;background:#eef0f3;color:#374151}
.status-ok,.status-copied{background:#e6f5f0;color:#2f7a67}
.status-drifted,.status-reference-only{background:#faf0e2;color:#c07a34}
.status-broken{background:#fbe9e9;color:#b23b3b}
.status-unreadable,.status-not_checked,.status-unused{background:#eef0f3;color:#6b7280}
.ref-meta{color:var(--muted);font-size:11px}
.reference-only{padding:14px;border:1px dashed #c9b28a;background:#fdfaf5;color:#8a6a34;border-radius:8px}
.missing-objects ul{color:#b23b3b;font-size:13px}
footer{border-top:1px solid var(--line);margin-top:44px;padding-top:14px;color:var(--muted);font-size:11.5px}
"""


def _render_index(
    *,
    title: str,
    session_id: str,
    project_id: str,
    based_on_commit: str | None,
    template_id: str | None,
    template_version: str | None,
    lifecycle_state: str,
    pages_meta: list[dict[str, Any]],
    network_svg: str | None,
    network_summary: Mapping[str, Any],
    citations: list[dict[str, Any]],
    materials: list[dict[str, Any]],
    missing_objects: list[dict[str, Any]],
    asset_count: int,
) -> str:
    commit_text = (
        f"<code>{html.escape(based_on_commit[:12])}</code>" if based_on_commit else "（未提交）"
    )
    nav_rows = "\n".join(
        f'<li><a href="{html.escape(page["path"], quote=True)}">'
        f'{render.safe_inline(page["title"])}</a>'
        f'<span class="part-kind">{html.escape(page["kind"])}</span></li>'
        for page in pages_meta
    ) or "<li>（本 session 没有 part）</li>"
    template_text = html.escape(str(template_id or "—"))
    if template_version:
        template_text += f"@{html.escape(str(template_version))}"

    if network_svg is None:
        network_section = (
            '<p class="muted">本 session 未初始化网络（<code>sa network init</code> 可创建）。</p>'
        )
    else:
        by_type = " ".join(
            f"<code>{html.escape(str(key))}</code>×{int(value)}"
            for key, value in network_summary.get("by_type", {}).items()
        ) or "—"
        by_rel = " ".join(
            f"<code>{html.escape(str(key))}</code>×{int(value)}"
            for key, value in network_summary.get("by_rel", {}).items()
        ) or "—"
        network_section = (
            '<details class="network-details">'
            f'<summary>网络图（{int(network_summary.get("nodes", 0))} 节点 / '
            f'{int(network_summary.get("edges", 0))} 边）</summary>'
            f'<div class="network-figure">{network_svg}</div>'
            f'<div class="network-stats"><span>按类型：{by_type}</span>'
            f'<span>按关系：{by_rel}</span></div>'
            "</details>"
        )

    citations_rows = "\n".join(
        "<tr>"
        f'<td>{html.escape(str(item.get("source_project") or "—"))}</td>'
        f'<td><code>{html.escape(str(item.get("commit") or ""))[:12]}</code></td>'
        f'<td>{int(item.get("node_count", 0))}</td>'
        f'<td>{html.escape(_blob_summary(item.get("blobs") or []))}</td>'
        f'<td><span class="status status-{html.escape(str(item.get("verify_status")))}">'
        f'{html.escape(str(item.get("verify_status")))}</span></td>'
        "</tr>"
        for item in citations
    )
    citations_table = (
        "<table><thead><tr><th>源项目</th><th>commit</th><th>节点数</th>"
        f"<th>blob</th><th>校验</th></tr></thead><tbody>{citations_rows}</tbody></table>"
        if citations
        else '<p class="muted">无引用记录（<code>files/citations.json</code> 不存在或为空）。</p>'
    )

    material_rows = "\n".join(
        "<tr>"
        f'<td>{html.escape(str(item.get("filename") or ""))}</td>'
        f'<td><code>{html.escape(str(item.get("file_id") or ""))}</code></td>'
        f'<td><code>{html.escape(str(item.get("media_type") or ""))}</code></td>'
        f'<td>{int(item.get("size", 0))} B</td>'
        f'<td>{html.escape(str(item.get("storage") or ""))}</td>'
        f'<td><span class="status status-{_material_status_class(item)}">'
        f"{html.escape(_material_status_text(item))}</span>"
        f"{_material_ref_text(item)}</td>"
        "</tr>"
        for item in materials
    )
    materials_table = (
        "<table><thead><tr><th>文件</th><th>FileId</th><th>类型</th><th>大小</th>"
        f"<th>存储</th><th>状态</th></tr></thead><tbody>{material_rows}</tbody></table>"
        if materials
        else '<p class="muted">manifest 中没有材料条目。</p>'
    )

    missing_section = ""
    if missing_objects:
        items = "\n".join(
            "<li>"
            f'<code>{html.escape(str(item.get("filename") or ""))}</code>'
            f' <code>{html.escape(str(item.get("sha256") or "?"))[:12]}</code>'
            f' · {html.escape(str(item.get("reason") or ""))}'
            f' · 引用：{html.escape(", ".join(item.get("referenced_by") or []))}'
            "</li>"
            for item in missing_objects
        )
        missing_section = f'<section class="missing-objects"><h2>缺失对象</h2><ul>{items}</ul></section>'

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{render.safe_inline(title)} · 门户</title>
<link rel="stylesheet" href="{STYLE_NAME}">
</head>
<body>
<div class="wrap">
<div class="kicker">STUDY ARCA · VIEW 门户</div>
<h1>{render.safe_inline(title)}</h1>
<div class="meta"><span>基于 commit {commit_text}</span><span>{html.escape(session_id)}</span></div>
<div class="card"><dl>
<dt>项目</dt><dd>{html.escape(project_id)}</dd>
<dt>模板</dt><dd>{template_text}</dd>
<dt>生命周期</dt><dd>{html.escape(lifecycle_state)}</dd>
<dt>parts</dt><dd>{len(pages_meta)} 页</dd>
<dt>对象</dt><dd>{asset_count} 份被引用对象</dd>
</dl></div>
<nav><h2>目录</h2><ol>
{nav_rows}
</ol></nav>
<section class="network"><h2>网络</h2>
{network_section}
</section>
<section class="citations"><h2>引用</h2>
{citations_table}
</section>
<section class="materials"><h2>材料</h2>
{materials_table}
</section>
{missing_section}
<footer>本门户为派生静态站（<code>__cache__/portal/</code>），可随内容重建；不替代发布产物。</footer>
</div>
</body>
</html>
"""


def _blob_summary(blobs: list[Any]) -> str:
    states: dict[str, int] = {}
    for item in blobs:
        state = item.get("state") if isinstance(item, Mapping) else None
        key = str(state or "unknown")
        states[key] = states.get(key, 0) + 1
    if not states:
        return "—"
    return f"{len(blobs)}（" + "，".join(f"{key}×{value}" for key, value in sorted(states.items())) + "）"


def _material_status_text(item: Mapping[str, Any]) -> str:
    if item.get("reference_only"):
        return "reference-only"
    if item.get("copied"):
        return "copied"
    return "未引用"


def _material_status_class(item: Mapping[str, Any]) -> str:
    if item.get("reference_only"):
        return "reference-only"
    if item.get("copied"):
        return "copied"
    return "unused"


def _material_ref_text(item: Mapping[str, Any]) -> str:
    ref = item.get("ref")
    if not isinstance(ref, Mapping):
        return ""
    project = html.escape(str(ref.get("project") or ""))
    commit = html.escape(str(ref.get("commit") or "")[:12])
    return f'<span class="ref-meta"> · ref {project}@{commit}</span>'


def _render_part_page(*, title: str, part: str, page_id: str, content_html: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{render.safe_inline(title)} · 门户</title>
<link rel="stylesheet" href="../{STYLE_NAME}">
</head>
<body>
<div class="wrap">
<div class="crumbs"><a href="../{INDEX_NAME}">← 返回门户</a></div>
<h1>{render.safe_inline(title)}</h1>
<div class="meta"><span>part <code>{html.escape(part)}</code></span><span>page <code>{html.escape(page_id)}</code></span></div>
<article>
{content_html}
</article>
</div>
</body>
</html>
"""


def _rich_placeholder(source_page: str | None, href: str | None) -> str:
    if source_page and href:
        link = (
            f'<p><a href="{html.escape(href, quote=True)}">打开原文件 '
            f"<code>{html.escape(source_page)}/__content__.json</code></a></p>"
        )
    else:
        link = "<p>原文件位置未知。</p>"
    return (
        '<div class="missing"><p>该 part 是 rich 页（<code>__content__.json</code>）。</p>'
        "<p>V1 门户暂不渲染富文本 AST，降级为占位提示 + 原文件链接（裁定 7）。</p>"
        f"{link}</div>"
    )


# ---------------------------------------------------------------------------
# 网络 / 引用 / 材料 / 对象（V2）
# ---------------------------------------------------------------------------


def _load_network(sess: SessionRef, warnings: list[str]) -> dict[str, Any] | None:
    """读本 session 网络；未初始化返回 None（门户不因缺网络失败）。"""

    try:
        return network_model.load_network(sess)
    except network_model.NetworkMissingError:
        return None
    except NetworkError as exc:  # 坏结构：降级为「无网络」+ 告警，不崩门户
        warnings.append(f"网络不可读，门户跳过网络段：{exc}")
        return None


def _network_summary(network: Mapping[str, Any] | None) -> dict[str, Any]:
    nodes = [item for item in (network or {}).get("nodes") or [] if isinstance(item, Mapping)]
    edges = [item for item in (network or {}).get("edges") or [] if isinstance(item, Mapping)]
    by_type: dict[str, int] = {}
    by_rel: dict[str, int] = {}
    for node in nodes:
        key = str(node.get("type") or "unknown")
        by_type[key] = by_type.get(key, 0) + 1
    for edge in edges:
        key = str(edge.get("rel") or "unknown")
        by_rel[key] = by_rel.get(key, 0) + 1
    return {
        "nodes": len(nodes),
        "edges": len(edges),
        "by_type": {key: by_type[key] for key in sorted(by_type)},
        "by_rel": {key: by_rel[key] for key in sorted(by_rel)},
    }


def _load_citations(
    sess: SessionRef, verify: bool, warnings: list[str]
) -> list[dict[str, Any]]:
    """读 `files/citations.json`；默认不调 `verify_entity`（不解析 commit）。"""

    try:
        records = citation.load_records(sess)
    except citation.CitationError as exc:
        warnings.append(f"引用记录不可读，门户跳过引用段：{exc}")
        return []

    status_map: dict[tuple[str, str], str] = {}
    if verify and records:
        try:
            result = citation.verify_entity(sess)
        except Exception as exc:  # noqa: BLE001 - 校验失败不应崩门户
            warnings.append(f"引用校验失败：{exc}")
            result = None
        for entry in (result or {}).get("entries") or []:
            status_map[(str(entry.get("source_project")), str(entry.get("commit")))] = str(
                entry.get("status") or CITATION_NOT_CHECKED
            )

    citations: list[dict[str, Any]] = []
    for record in records:
        source_project = record.get("source_project")
        commit = record.get("commit")
        status = (
            status_map.get((str(source_project), str(commit)), CITATION_NOT_CHECKED)
            if verify
            else CITATION_NOT_CHECKED
        )
        blobs = [dict(item) for item in record.get("blobs") or [] if isinstance(item, Mapping)]
        citations.append(
            {
                "source_project": source_project,
                "commit": commit,
                "text_tree_hash": record.get("text_tree_hash"),
                "node_count": len(record.get("node_ids") or []),
                "blobs": blobs,
                "verify_status": status,
            }
        )
        if verify and status != "ok":
            warnings.append(
                f"引用 {source_project}@{str(commit)[:12]} 校验状态：{status}"
            )
    citations.sort(
        key=lambda item: (str(item.get("source_project") or ""), str(item.get("commit") or ""))
    )
    return citations


def _record_source_path(
    space_root: Path, page_rel: str, record: Any
) -> tuple[Path, Path] | None:
    """记录 → (物理源路径, 允许的源根)。`path` 为相对 `__files__/` 的逻辑名。

    - `storage=objects`：源 = Page 自持对象区 `__files__/objects/ab/cd/<sha>`；源根 = objects 目录；
    - 其它（text）：源 = `__files__/<path>` 物化视图；源根 = `__files__` 目录。
    `ref != None`（上游引用）没有本地字节，返回 None（调用方按 reference-only 处理）。
    """

    if getattr(record, "ref", None) is not None:
        return None
    page_dir = space_root / page_rel if page_rel else space_root
    files_dir = page_dir / FILES_DIR
    if getattr(record, "storage", None) == STORAGE_OBJECTS:
        objects_root = files_dir / OBJECTS_DIR_NAME
        sha = record.sha256
        return objects_root / sha[:2] / sha[2:4] / sha, objects_root
    logical = getattr(record, "path", None) or record.filename
    return files_dir / logical, files_dir


def _source_is_safe(source: Path, root: Path) -> bool:
    """源路径必须落在授权的 `__files__` 子树内（拒 `..`/盘符逃逸）。"""

    try:
        source.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True


#: 判 LFS 指针只读开头这么多字节（规范指针 ≤ 1 KiB；前缀判读不需要整份）
_POINTER_HEAD_BYTES = 1024


def _is_lfs_pointer_file(path: Path) -> bool:
    """工作树对象是否落在**未拉取的 LFS 指针**上（只读文件头，不读 `.git/lfs`）。"""

    try:
        with path.open("rb") as handle:
            head = handle.read(_POINTER_HEAD_BYTES)
    except OSError:
        return False
    return is_lfs_pointer(head)


def _match_manifest_file(records: list[Any], src: str, page_rel: str) -> Any:
    """把正文图片 `src`（相对所在页目录）解析到该页 manifest 条目。"""

    raw = (src or "").strip().replace("\\", "/")
    if not raw:
        return None
    candidate = posixpath.normpath(posixpath.join(page_rel or ".", raw))
    files_prefix = (page_rel + "/" if page_rel else "") + FILES_DIR + "/"
    if candidate.startswith(files_prefix):
        logical = candidate[len(files_prefix) :]
        for record in records:
            if (record.path or record.filename) == logical:
                return record
        basename = posixpath.basename(logical)
        for record in records:
            if record.filename == basename:
                return record
    # 退回：直接按 manifest 逻辑名 / 文件名匹配
    for record in records:
        if record.path and record.path == raw.lstrip("./"):
            return record
        if record.filename == posixpath.basename(raw):
            return record
    return None


def _is_external_image(src: str) -> bool:
    """外链图片（`http(s):` / `data:`）：不落 manifest，直接按原 src 渲染，不算缺失。"""

    value = (src or "").strip().lower()
    return value.startswith(("http://", "https://", "data:"))


class _PortalAssets:
    """收集「被引用对象」→ 复制到 `assets/<sha>`；记录缺失与引用占位。"""

    def __init__(
        self,
        *,
        space_root: Path,
        page_paths: Mapping[str, str],
        files_by_page: Mapping[str, list[Any]],
        files_by_sha: Mapping[str, Any],
        assets_root: Path,
        out_dir: Path,
        warnings: list[str],
    ) -> None:
        self.space_root = space_root
        self.page_paths = page_paths
        self.files_by_page = files_by_page
        self.files_by_sha = files_by_sha
        self.assets_root = assets_root
        self.out_dir = out_dir
        self.warnings = warnings
        self.assets: dict[str, dict[str, Any]] = {}
        self.sources: dict[str, tuple[Path, Path]] = {}
        self.missing: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        self.total_bytes = 0

    # -- 引用登记 ---------------------------------------------------------
    def _add_ref(self, entry: dict[str, Any], ref_id: str) -> None:
        referenced = entry.setdefault("referenced_by", [])
        if ref_id not in referenced:
            referenced.append(ref_id)

    def _record_missing(
        self, *, sha: str, filename: str, reason: str, ref_id: str, source: str
    ) -> None:
        key = (sha, filename, reason, source)
        entry = self.missing.get(key)
        if entry is None:
            entry = {
                "sha256": sha,
                "filename": filename,
                "reason": reason,
                "source": source,
                "referenced_by": [],
            }
            self.missing[key] = entry
        self._add_ref(entry, ref_id)

    def _register_asset(self, record: Any, source: Path, source_root: Path, ref_id: str) -> None:
        sha = record.sha256
        entry = self.assets.get(sha)
        if entry is None:
            entry = {
                "sha256": sha,
                "path": f"{ASSETS_DIRNAME}/{sha}",
                "file_id": record.file_id,
                "filename": record.filename,
                "media_type": record.media_type,
                "size": int(record.size),
                "storage": record.storage,
                "ref": dict(record.ref) if getattr(record, "ref", None) else None,
                "referenced_by": [],
            }
            self.assets[sha] = entry
            self.sources[sha] = (source, source_root)
        self._add_ref(entry, ref_id)

    # -- 解析 -------------------------------------------------------------
    def _match_across_pages(self, src: str, page_id: str) -> Any:
        """在**本 session 其它页**的 manifest 里找图：唯一命中才算数。

        返回记录 / ``"ambiguous"``（多命中，不猜）/ ``None``。两阶段匹配：
        先按 `__files__/` 之后的**逻辑路径**唯一匹配，再退回**文件名末段**唯一匹配；
        仍有多页同名 → ambiguous。
        """

        raw = (src or "").strip().replace("\\", "/")
        if not raw:
            return None
        basename = posixpath.basename(raw) or raw
        logical = raw.split(FILES_DIR + "/", 1)[1] if (FILES_DIR + "/") in raw else raw
        logical = logical.lstrip("./")
        logical_basename = posixpath.basename(logical) or logical or basename

        def _collect(predicate) -> dict[tuple[str, str], Any]:
            found: dict[tuple[str, str], Any] = {}
            for other_id in sorted(self.files_by_page):
                if other_id == page_id:
                    continue
                for record in self.files_by_page[other_id]:
                    if predicate(record):
                        found[(record.owner_page_id, record.file_id)] = record
            return found

        # 阶段 1：逻辑路径唯一匹配（同一逻辑路径在多页出现也算歧义）
        by_logical = _collect(lambda record: (record.path or record.filename) == logical)
        if len(by_logical) == 1:
            return next(iter(by_logical.values()))
        if len(by_logical) > 1:
            return "ambiguous"

        # 阶段 2：文件名末段唯一匹配
        by_basename = _collect(
            lambda record: record.filename in (logical_basename, basename)
        )
        if len(by_basename) == 1:
            return next(iter(by_basename.values()))
        if len(by_basename) > 1:
            return "ambiguous"
        return None

    def resolve_image(self, src: str, page_id: str, part: str) -> tuple[str, Any, str, str]:
        """正文图片 → (状态, 记录, sha, filename)。

        状态：`external`（外链原样渲染）/ `asset` / `reference-only` / `missing`。
        解析顺序：所在页 manifest → 本 session 其它页 manifest（唯一命中）→ missing。
        """

        if _is_external_image(src):
            return "external", None, "", src

        raw = (src or "").strip()
        page_rel = self.page_paths.get(page_id) or ""
        records = self.files_by_page.get(page_id, [])
        basename = posixpath.basename((src or "").replace("\\", "/")) or (src or "")
        record = _match_manifest_file(records, src, page_rel)
        if record is None:
            record = self._match_across_pages(src, page_id)
            if record == "ambiguous":
                self._record_missing(
                    sha="",
                    filename=basename,
                    reason="ambiguous_source",
                    ref_id=f"part:{part}",
                    source=raw,
                )
                return "missing", None, "", basename
        if record is None:
            self._record_missing(
                sha="",
                filename=basename,
                reason="not_in_manifest",
                ref_id=f"part:{part}",
                source=raw,
            )
            return "missing", None, "", basename
        if getattr(record, "ref", None) is not None:
            return "reference-only", record, record.sha256, record.filename
        record_page_rel = self.page_paths.get(record.owner_page_id) or page_rel
        located = _record_source_path(self.space_root, record_page_rel, record)
        if located is None:
            return "reference-only", record, record.sha256, record.filename
        source, source_root = located
        if not _source_is_safe(source, source_root) or not source.is_file():
            self._record_missing(
                sha=record.sha256,
                filename=record.filename,
                reason="object_missing",
                ref_id=f"part:{part}",
                source=raw,
            )
            return "missing", record, record.sha256, record.filename
        if _is_lfs_pointer_file(source):
            # 未拉取的 LFS 指针：按缺失占位处理，但 reason 与 object_missing 区分（可恢复）
            self._record_missing(
                sha=record.sha256,
                filename=record.filename,
                reason="not_fetched",
                ref_id=f"part:{part}",
                source=raw,
            )
            return "missing", record, record.sha256, record.filename
        self._register_asset(record, source, source_root, f"part:{part}")
        return "asset", record, record.sha256, record.filename

    def resolve_file_ref(self, sha: str, ref_id: str) -> str:
        """网络节点 file ref（sha）→ 状态：asset / reference-only / missing。"""

        record = self.files_by_sha.get(sha)
        if record is None:
            self._record_missing(
                sha=sha,
                filename="",
                reason="not_in_manifest",
                ref_id=ref_id,
                source=sha,
            )
            return "missing"
        if getattr(record, "ref", None) is not None:
            return "reference-only"
        page_rel = self.page_paths.get(record.owner_page_id) or ""
        located = _record_source_path(self.space_root, page_rel, record)
        if located is None:
            return "reference-only"
        source, source_root = located
        if not _source_is_safe(source, source_root) or not source.is_file():
            self._record_missing(
                sha=record.sha256,
                filename=record.filename,
                reason="object_missing",
                ref_id=ref_id,
                source=sha,
            )
            return "missing"
        if _is_lfs_pointer_file(source):
            self._record_missing(
                sha=record.sha256,
                filename=record.filename,
                reason="not_fetched",
                ref_id=ref_id,
                source=sha,
            )
            return "missing"
        self._register_asset(record, source, source_root, ref_id)
        return "asset"

    def collect_network_refs(self, network: Mapping[str, Any]) -> None:
        # 解析按 sha 去重（assets 字典天然去重），但**每个节点引用都要登记** referenced_by。
        for node in network.get("nodes") or []:
            if not isinstance(node, Mapping):
                continue
            node_id = str(node.get("node_id") or "")
            for ref in node.get("refs") or []:
                if not isinstance(ref, Mapping) or ref.get("kind") != "file":
                    continue
                sha = ref.get("value")
                if not isinstance(sha, str) or not sha:
                    continue
                self.resolve_file_ref(sha, f"network:{node_id}")

    # -- 落盘 -------------------------------------------------------------
    def copy_to_disk(self) -> None:
        self.assets_root.mkdir(parents=True, exist_ok=True)
        assets_root_resolved = self.assets_root.resolve()
        out_dir_resolved = self.out_dir.resolve()
        if not assets_root_resolved.is_relative_to(out_dir_resolved):
            raise SessionError(f"对象复制目录越界（不在门户目录内）：{self.assets_root}")
        for sha in sorted(self.assets):
            source, source_root = self.sources[sha]
            target = self.assets_root / sha
            if target.resolve().parent != assets_root_resolved:
                raise SessionError(f"对象复制目标越界（不在门户 assets/ 内）：{target}")
            if not _source_is_safe(source, source_root):
                raise SessionError(f"对象复制源越界（不在 __files__ 内）：{source}")
            shutil.copyfile(source, target)
            self.total_bytes += target.stat().st_size
        if self.total_bytes > ASSET_TOTAL_WARN_BYTES:
            mib = self.total_bytes / (1024 * 1024)
            limit_mib = ASSET_TOTAL_WARN_BYTES / (1024 * 1024)
            self.warnings.append(
                f"被引用对象总量 {mib:.1f} MiB 超过 {limit_mib:g} MiB 阈值"
                "（裁定 6：只告警不阻断）"
            )

    def asset_list(self) -> list[dict[str, Any]]:
        return [self.assets[sha] for sha in sorted(self.assets)]

    def missing_list(self) -> list[dict[str, Any]]:
        ordered = sorted(
            self.missing.values(),
            key=lambda item: (
                item["sha256"],
                item["filename"],
                item["reason"],
                item["source"],
            ),
        )
        for item in self.missing.values():
            label = item["filename"] or (item["sha256"][:12] if item["sha256"] else "?")
            self.warnings.append(
                f"对象缺失（{item['reason']}）：{label}，引用 {item['referenced_by']}"
            )
        return ordered


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    _write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------------------
# build / clean / open
# ---------------------------------------------------------------------------


def build_portal(
    session: SessionRef | str | Path,
    *,
    strict: bool = False,
    verify_citations: bool = False,
) -> dict[str, Any]:
    """构建门户（只读 session；只写 `__cache__/portal/`）。

    V2：网络内联 SVG、引用摘要、材料清单、被引用对象复制（`assets/<sha>`）、
    缺失 / reference-only 降级。``verify_citations`` 才调 `citation.verify_entity`
    实时校验 commit；默认只读静态摘要（`not_checked`）。
    """

    sess = _as_session(session)
    project = sess.project_ref
    if project is None:
        raise SessionError(
            f"session {sess.session_id} 缺少所属项目，无法构建门户（需要 project_ref）"
        )
    space = project.space_ref

    model, page_paths, errors, _notices = _substrate.load_model_lenient(
        space, verify_files=False
    )
    if model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:3])
        raise SessionError(f"Space 物理树不可用，无法构建门户：{detail}")

    # 裁定 4 的 `.gitignore` 补齐放到所有只读校验之后、任何写入之前（见下）。
    warnings: list[str] = [f"{item.code}: {item.message}" for item in errors]

    try:
        card = card_mod.load_card(sess)
    except Exception as exc:  # noqa: BLE001 - 统一转成业务错误
        raise SessionError(f"session 卡不可读，无法构建门户：{exc}") from exc

    based_on_commit = commit_reader.head_commit(project.root)
    if based_on_commit is None:
        warnings.append("项目不是 git 仓库或没有 commit：门户 based_on_commit 为空")

    out_dir = portal_dir(sess)
    pages_root = out_dir / PAGES_DIRNAME
    assets_root = out_dir / ASSETS_DIRNAME
    data_root = out_dir / DATA_DIRNAME
    cache_dir = sess.root / CACHE_DIRNAME

    # P3：build 也要像 clean 一样拒绝重解析点（junction/symlink），避免写穿门户边界。
    # 目录级（cache/out/pages/assets/data）。
    for guard_path in (cache_dir, out_dir, pages_root, assets_root, data_root):
        if _is_reparse_link(guard_path):
            raise SessionError(
                f"拒绝在重解析点（symlink/junction）下构建门户：{guard_path}"
            )
    # 文件级落点（index/style/portal.json）：拒 symlink/junction，也拒硬链接（写穿外部文件）。
    for leaf in (
        out_dir / INDEX_NAME,
        out_dir / STYLE_NAME,
        data_root / PORTAL_JSON_NAME,
    ):
        if _is_reparse_link(leaf) or _is_hardlink(leaf):
            raise SessionError(
                f"拒绝在重解析点/硬链接上写入门户文件：{leaf}"
            )

    card_title = str(card.get("title") or sess.session_id)
    template_id = card.get("template_id")
    template_version = card.get("template_version")
    state = lifecycle.derive(card)

    parts = card.get("parts") or {}

    # P1 二次防线：先算全部 slug，任何重复即 fail-closed（绝不静默覆盖）。
    slugs: dict[str, str] = {}
    slug_owner: dict[str, str] = {}
    collisions: dict[str, list[str]] = {}
    for part in parts:
        slug = _slugify_part(part)
        slugs[part] = slug
        if slug in slug_owner:
            collisions.setdefault(slug, [slug_owner[slug]]).append(part)
        else:
            slug_owner[slug] = part
    if collisions:
        detail = "; ".join(f"{slug} ← {names}" for slug, names in collisions.items())
        raise SessionError(f"门户页文件名冲突（slug 重复，拒绝覆盖）：{detail}")

    # 本 session 的 Page 子树（根页 + 卡里各 part 的页），用于汇总 manifest 条目。
    session_rel = _substrate.rel_posix(space.root, sess.root)
    session_page_ids: set[str] = set()
    for descriptor in parts.values():
        page_id = descriptor.get("page_id")
        if page_id:
            session_page_ids.add(page_id)
    root_page_id = next(
        (pid for pid, rel in page_paths.items() if rel == session_rel), None
    )
    if root_page_id is not None:
        session_page_ids.add(root_page_id)

    files_by_page: dict[str, list[Any]] = {}
    model_files = getattr(model, "files", None) or {}
    for record in model_files.values():
        if record.owner_page_id in session_page_ids:
            files_by_page.setdefault(record.owner_page_id, []).append(record)
    for bucket in files_by_page.values():
        bucket.sort(key=lambda item: (item.filename, item.file_id))
    # 网络 file ref 可能指向本 session 之外的页；按全 space 的 manifest 兜底解析（同 sha 同内容）。
    files_by_sha: dict[str, Any] = {}
    for record in sorted(
        model_files.values(), key=lambda item: (item.owner_page_id, item.filename, item.file_id)
    ):
        files_by_sha.setdefault(record.sha256, record)

    assets = _PortalAssets(
        space_root=space.root,
        page_paths=page_paths,
        files_by_page=files_by_page,
        files_by_sha=files_by_sha,
        assets_root=assets_root,
        out_dir=out_dir,
        warnings=warnings,
    )

    network_data = _load_network(sess, warnings)
    network_summary = _network_summary(network_data)
    network_svg = (
        view_svg.render_network_svg(network_data) if network_data is not None else None
    )
    if network_data is not None:
        assets.collect_network_refs(network_data)

    citations = _load_citations(sess, verify_citations, warnings)

    def _figure_renderer(page_id: Any, part: str) -> Callable[[Mapping[str, Any]], str]:
        def render_figure(block: Mapping[str, Any]) -> str:
            src = str(block.get("src", ""))
            caption_text = str(block.get("caption", ""))
            caption = render.safe_inline(caption_text)
            alt = html.escape(caption_text, quote=True)
            layer = html.escape(str(block.get("layer", "fact")), quote=True)
            status, _record, sha, filename = assets.resolve_image(src, page_id, part)
            escaped_src = html.escape(src, quote=True)
            if status == "asset":
                return (
                    f'<figure class="block" data-layer="{layer}">'
                    f'<img src="../{ASSETS_DIRNAME}/{sha}" alt="{alt}">'
                    f"<figcaption>{caption}</figcaption></figure>"
                )
            if status == "external":
                return (
                    f'<figure class="block" data-layer="{layer}">'
                    f'<img class="external" src="{escaped_src}" alt="{alt}">'
                    f"<figcaption>{caption}</figcaption></figure>"
                )
            if status == "reference-only":
                body = (
                    '<div class="reference-only">图片为上游引用（reference-only），'
                    f"本门户不复制：<code>{html.escape(filename)}</code></div>"
                )
            else:
                body = (
                    '<div class="missing">图片缺失（未在 manifest 找到对象，或对象字节不在位）：'
                    f"<code>{escaped_src}</code></div>"
                )
            return (
                f'<figure class="block" data-layer="{layer}">{body}'
                f"<figcaption>{caption}</figcaption></figure>"
            )

        return render_figure

    # 预扫 inline 切片目标：同一页同一 heading 被多个 part 认领 → 告警（P2）。
    slice_claims: dict[tuple[str, int], list[tuple[str, str]]] = {}
    plan: list[dict[str, Any]] = []
    for part, descriptor in parts.items():
        page_id = descriptor.get("page_id")
        section = descriptor.get("section")
        title = page_mod._part_display_title(sess, card, part)
        record = model.pages.get(page_id)
        source_page = _page_rel(page_paths, page_id) if page_id else None
        rel_path = f"{PAGES_DIRNAME}/{slugs[part]}.html"
        inline = section is not None
        figure_renderer = _figure_renderer(page_id, part)

        if record is None:
            kind = "missing"
            content_html = (
                '<div class="missing">该 part 的页面不在物理树中（page_id：'
                f"<code>{html.escape(str(page_id))}</code>）。</div>"
            )
            warnings.append(f"part {part}：页 {page_id} 不在模型中，正文留占位")
        elif not isinstance(record.content, str):
            kind = "rich"
            inline = False
            href = None
            if source_page is not None:
                source_abs = space.root / source_page / "__content__.json"
                href = Path(os.path.relpath(source_abs, pages_root)).as_posix()
            content_html = _rich_placeholder(source_page, href)
            warnings.append(
                f"part {part}：rich 页（__content__.json），V1 降级为占位 + 链接"
            )
        elif inline:
            kind = "inline"
            sliced = _slice_section(record.content, part, title)
            if sliced is None:
                warnings.append(
                    f"part {part}：inline 段在页 {page_id} 中找不到锚点/标题，正文为空"
                )
                body = ""
            else:
                body, start, heading = sliced
                slice_claims.setdefault((page_id, start), []).append((part, heading))
            content_html = _render_markdown(body, title, figure_renderer)
        else:
            kind = "sub-page"
            body = _strip_leading_heading(record.content, part, title)
            content_html = _render_markdown(body, title, figure_renderer)

        plan.append(
            {
                "part": part,
                "page_id": page_id,
                "path": rel_path,
                "title": title,
                "kind": kind,
                "inline": inline,
                "source_page": source_page,
                "content_html": content_html,
            }
        )

    for (page_id, start), claims in slice_claims.items():
        if len(claims) < 2:
            continue
        names = ", ".join(part for part, _heading in claims)
        heading = claims[0][1]
        warnings.append(
            f"inline 切片目标重复：parts [{names}] 都解析到页 {page_id} 第 {start + 1} 行"
            f" heading「{heading}」——内容会重复展示，请补 `{{#part}}` 锚点或改标题"
        )

    # build 起始清空 pages/ 与 assets/（part 改名 / 引用变化后不留旧页、旧对象）。
    # 裁定 4：这是门户唯一的目录外写入豁免——Space 根 `.gitignore` 幂等补齐
    # `**/__cache__/`（通常已 `kept`）；放在全部只读校验之后，失败不产生外部写。
    gitignore = wiki_layout.ensure_space_gitignore(str(space.root)).to_dict()
    for directory in (pages_root, assets_root):
        try:
            if directory.exists():
                shutil.rmtree(directory)
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # rmtree/mkdir 失败归一为业务错误，不冒 traceback
            raise SessionError(f"门户派生目录准备失败（{directory}）：{exc}") from exc

    try:
        assets.copy_to_disk()
    except OSError as exc:
        raise SessionError(f"被引用对象复制失败：{exc}") from exc

    pages_meta: list[dict[str, Any]] = []
    written: list[str] = []
    for item in plan:
        page_html = _render_part_page(
            title=item["title"],
            part=item["part"],
            page_id=str(item["page_id"]),
            content_html=item["content_html"],
        )
        _write_text(out_dir / item["path"], page_html)
        written.append(item["path"])
        pages_meta.append(
            {
                "kind": item["kind"],
                "part": item["part"],
                "page_id": item["page_id"],
                "path": item["path"],
                "title": item["title"],
                "inline": item["inline"],
                "source_page": item["source_page"],
            }
        )

    asset_entries = assets.asset_list()
    written.extend(entry["path"] for entry in asset_entries)
    missing_entries = assets.missing_list()

    materials: list[dict[str, Any]] = []
    for page_id in sorted(session_page_ids):
        for record in files_by_page.get(page_id, []):
            materials.append(
                {
                    "file_id": record.file_id,
                    "filename": record.filename,
                    "size": int(record.size),
                    "storage": record.storage,
                    "ref": dict(record.ref) if record.ref else None,
                    "page_id": page_id,
                    "copied": record.sha256 in assets.assets,
                    "reference_only": record.ref is not None,
                }
            )
    materials.sort(key=lambda item: (item["filename"], item["file_id"]))

    _write_text(out_dir / STYLE_NAME, _CSS)
    written.append(STYLE_NAME)

    _write_text(
        out_dir / INDEX_NAME,
        _render_index(
            title=card_title,
            session_id=sess.session_id,
            project_id=project.project_id,
            based_on_commit=based_on_commit,
            template_id=template_id,
            template_version=template_version,
            lifecycle_state=state,
            pages_meta=pages_meta,
            network_svg=network_svg,
            network_summary=network_summary,
            citations=citations,
            materials=materials,
            missing_objects=missing_entries,
            asset_count=len(asset_entries),
        ),
    )
    written.append(INDEX_NAME)

    portal_json = {
        "schema": PORTAL_SCHEMA,
        "built_at": _now(),
        "project_id": project.project_id,
        "session_id": sess.session_id,
        "based_on_commit": based_on_commit,
        "pages": pages_meta,
        "assets": asset_entries,
        "missing_objects": missing_entries,
        "citations": citations,
        "network": network_summary,
        "materials": materials,
        "warnings": warnings,
    }
    _write_json(data_root / PORTAL_JSON_NAME, portal_json)
    written.append(f"{DATA_DIRNAME}/{PORTAL_JSON_NAME}")

    status = "warn" if warnings else "ok"
    return {
        **portal_json,
        "status": status,
        "command": "view portal build",
        "strict": bool(strict),
        "verify_citations": bool(verify_citations),
        "portal_dir": str(out_dir),
        "index": str(out_dir / INDEX_NAME),
        "page_count": len(pages_meta),
        "asset_count": len(asset_entries),
        "missing_count": len(missing_entries),
        "citation_count": len(citations),
        "files": written,
        "gitignore": gitignore,
    }


def _stat_tree(root: Path) -> tuple[int, int]:
    count = 0
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink():
            continue
        if path.is_file():
            count += 1
            total += path.stat().st_size
    return count, total


def _is_reparse_link(path: Path) -> bool:
    """路径是否是重解析点（symlink / junction / 其它 reparse）。

    先看 `is_symlink()`（POSIX 上 `reparse_tag` 恒为 0，只有它能看见 symlink），
    再用 `fsops.reparse_tag` 补 Windows junction（`islink` 对 junction 为 `False`）。
    """

    try:
        if path.is_symlink():
            return True
    except OSError:  # pragma: no cover - 权限/竞态
        pass
    try:
        return wiki_fsops.reparse_tag(str(path)) != 0
    except Exception:  # noqa: BLE001 - 兜底回退到 is_symlink
        return path.is_symlink()


def _is_hardlink(path: Path) -> bool:
    """文件级落点是否为硬链接（`st_nlink > 1`）：防 `mklink /H` 写穿到外部文件。"""

    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and getattr(info, "st_nlink", 1) > 1


def clean_portal(session: SessionRef | str | Path) -> dict[str, Any]:
    """删除该 session 的门户目录（幂等；拒绝符号链接/junction、边界校验）。"""

    sess = _as_session(session)
    cache_dir = sess.root / CACHE_DIRNAME
    target = cache_dir / PORTAL_DIRNAME

    if _is_reparse_link(cache_dir) or _is_reparse_link(target):
        raise SessionError(f"拒绝清理重解析点（symlink/junction）：{target}")
    # 边界：门户目录必须落在本 session 的 `__cache__/portal` 之下。
    try:
        target.resolve().relative_to(sess.root.resolve())
    except ValueError as exc:
        raise SessionError(f"清理落点越界（不在 session 内）：{target}") from exc

    if not target.exists():
        return {
            "status": "ok",
            "command": "view portal clean",
            "session_id": sess.session_id,
            "portal_dir": str(target),
            "removed": False,
            "reason": "not-found",
            "files": 0,
            "bytes": 0,
        }

    files, total = _stat_tree(target)
    try:
        shutil.rmtree(target)
    except OSError as exc:  # 归一为业务错误，不冒 traceback
        raise SessionError(f"门户目录清理失败（{target}）：{exc}") from exc
    return {
        "status": "ok",
        "command": "view portal clean",
        "session_id": sess.session_id,
        "portal_dir": str(target),
        "removed": True,
        "reason": "removed",
        "files": files,
        "bytes": total,
    }


def open_portal(
    session: SessionRef | str | Path,
    *,
    opener: Callable[[str], Any] | None = None,
    strict: bool = False,
    verify_citations: bool = False,
) -> dict[str, Any]:
    """先构建门户，再用 opener（默认 `webbrowser.open`）打开 `index.html`。"""

    report = build_portal(
        session, strict=strict, verify_citations=verify_citations
    )
    index_path = Path(report["index"]).resolve()
    uri = index_path.as_uri()
    open_with = opener or webbrowser.open
    result = open_with(uri)
    return {**report, "opened": uri, "opener_result": result}


__all__ = [
    "ASSET_TOTAL_WARN_BYTES",
    "PORTAL_SCHEMA",
    "build_portal",
    "clean_portal",
    "open_portal",
    "portal_dir",
]
