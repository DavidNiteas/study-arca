"""view 门户（V1 底座）：把本 session 渲染成派生静态站。

门户**不是发布产物**，是 view session 的本地呈现入口；全部文件都是派生件，落在
``<session>/__cache__/portal/``（gitignored，可随时重建，`clean` 只删这一处）。

V1 只做底座（网络 / 引用 / 材料 / SVG 留给 V2/V3）：

| 命令 | 行为 |
|---|---|
| `sa view portal build <session>` | 读 session（只读）→ 写 `__cache__/portal/` |
| `sa view portal open <session>`  | 先 build，再用可注入 opener 打开 `index.html` |
| `sa view portal clean <session>` | 只删该 session 的门户目录（幂等，拒符号链接） |

落位（01 §6 裁定 / 补充裁定）：

```text
<session>/__cache__/portal/
├── index.html              # 概览 + 导航（页头 based-on commit）
├── pages/<part>.html       # 每个 part 一页（inline 切段 / 子页整页）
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
   HTML 不含时间戳，重 rebuild 逐字节稳定。build 起始清空 `pages/`，不留旧页。

文件名编码：part 名到 `pages/<slug>.html` 用**可逆编码**（`[a-z0-9-]` 原样、
`.`→`_2e`、`_`→`_5f`），不同 part 绝不折叠为同一路径；build 前再做一次 slug
去重，重复即 fail-closed。
"""

from __future__ import annotations

import html
import json
import os
import shutil
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from arca_wiki import fsops as wiki_fsops
from arca_wiki.adapters.filesystem import layout as wiki_layout

from . import commit_reader, refs, render
from .entity import _substrate, card as card_mod, lifecycle
from .entity import page as page_mod
from .entity.errors import SessionError
from .refs import SessionRef


PORTAL_SCHEMA = "sa.portal/1"
CACHE_DIRNAME = "__cache__"
PORTAL_DIRNAME = "portal"
PAGES_DIRNAME = "pages"
DATA_DIRNAME = "data"
INDEX_NAME = "index.html"
PORTAL_JSON_NAME = "portal.json"
STYLE_NAME = "style.css"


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


def _render_markdown(markdown: str, title: str, base: Path) -> str:
    """把一段 Markdown 渲染为 HTML 块串（安全子集，不做 raw HTML 透传）。

    前置一个合成 ``# 标题``（文档标题，不输出）+ ``## 标题``（保证无标题正文也能被
    `parse_markdown` 收进 section）。合成 H1 让 ``title`` 已被占用，正文里**首个 `# `
    H1 不会被 `parse_markdown` 当成 document title 吞掉**；首个 section（合成
    `## 标题`）的标题不输出（页面本身已有 `<h1>`），正文自带的 `#` 降级为 `<h2>` 渲染。
    """

    lines = markdown.splitlines()
    first = next((line for line in lines if line.strip()), "")
    if first.strip().startswith("# ") and not first.strip().startswith("## "):
        # 首行即 `# H1`：降为 `##`，与合成 section 同层，避免任何歧义
        index = lines.index(first)
        lines[index] = "#" + lines[index]
        markdown = "\n".join(lines)

    document = render.parse_markdown(f"# {title}\n\n## {title}\n\n{markdown}")
    chunks: list[str] = []
    for position, section in enumerate(document["sections"]):
        if position == 0:
            chunks.extend(_render_block(block, base) for block in section["blocks"])
        else:
            chunks.append(
                f'<h2 class="subsection">{render.safe_inline(section["title"])}</h2>'
            )
            chunks.extend(_render_block(block, base) for block in section["blocks"])
    return "\n".join(item for item in chunks if item)


def _render_block(block: Mapping[str, Any], base: Path) -> str:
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
        caption = inline(block.get("caption", ""))
        source = html.escape(str(block.get("src", "")), quote=True)
        return (
            f'<figure class="block" {attrs}><div class="missing">'
            f"图片（门户 V1 不内联，源：{source}）</div>"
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
</dl></div>
<nav><h2>目录</h2><ol>
{nav_rows}
</ol></nav>
<footer>本门户为派生静态站（<code>__cache__/portal/</code>），可随内容重建；不替代发布产物。</footer>
</div>
</body>
</html>
"""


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
    session: SessionRef | str | Path, *, strict: bool = False
) -> dict[str, Any]:
    """构建门户（只读 session；只写 `__cache__/portal/`）。"""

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
    data_root = out_dir / DATA_DIRNAME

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
            content_html = _render_markdown(body, title, project.root)
        else:
            kind = "sub-page"
            body = _strip_leading_heading(record.content, part, title)
            content_html = _render_markdown(body, title, project.root)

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

    # build 起始清空 pages/（part 改名后不留旧页）。校验全部通过后才动手。
    # 裁定 4：这是门户唯一的目录外写入豁免——Space 根 `.gitignore` 幂等补齐
    # `**/__cache__/`（通常已 `kept`）；放在全部只读校验之后，失败不产生外部写。
    gitignore = wiki_layout.ensure_space_gitignore(str(space.root)).to_dict()
    if pages_root.exists():
        shutil.rmtree(pages_root)
    pages_root.mkdir(parents=True, exist_ok=True)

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
        "portal_dir": str(out_dir),
        "index": str(out_dir / INDEX_NAME),
        "page_count": len(pages_meta),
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

    用 `fsops.reparse_tag` 而非 `os.path.islink`：Windows junction 的 `islink` 为
    `False`，只有 `st_reparse_tag` 能看见。
    """

    try:
        return wiki_fsops.reparse_tag(str(path)) != 0
    except Exception:  # noqa: BLE001 - 兜底回退到 is_symlink
        return path.is_symlink()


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
    shutil.rmtree(target)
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
) -> dict[str, Any]:
    """先构建门户，再用 opener（默认 `webbrowser.open`）打开 `index.html`。"""

    report = build_portal(session, strict=strict)
    index_path = Path(report["index"]).resolve()
    uri = index_path.as_uri()
    open_with = opener or webbrowser.open
    result = open_with(uri)
    return {**report, "opened": uri, "opener_result": result}


__all__ = [
    "PORTAL_SCHEMA",
    "build_portal",
    "clean_portal",
    "open_portal",
    "portal_dir",
]
