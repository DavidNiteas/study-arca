"""实例引用完整性体检：把分散在各批的校验点**编排**成一份报告。

01 §2.9（生命周期/归档/引用语义）。**不发明新校验**——每一项都复用已闭合批次的判定：

| 项 | 来源批次 | 判据 |
|---|---|---|
| `card_schema` | | 卡白名单/字段/schema（:func:`study_arca.entity.card.validate_card`） |
| `card_file_hash` |（手改检测） | 卡的物理字节 sha256 vs `__files__/manifest.json` 的记录 |
| `parts` | 初审 P3-4 | 卡里每个 part 的 `page_id` 都要在 Page 树里（**WARN**：卡与物理树不一致） |
| `cites` | | `cites[]` 方向 + 目标存在性（:mod:`study_arca.entity.cites`） |
| `network` | | 迷你网络 lint（结构错误 fail / 悬空 refs warn / 开放矛盾 info） |
| `template` | | 卡钉住的模板摘要 vs 注册表生效摘要（漂移/已不在注册表 → **WARN**） |
| `features` |R | 卡 `features` 标签：依赖序（互动→话题…）+ 段落锚点存在性（缺席 **WARN**） |
| `component_lifecycle` |R | 组件卡出现 `lifecycle_inputs` → **FAIL**（状态必须派生自宿主） |
| `legacy_archive_input` | M3-A | 历史 `archived_at` 输入已忽略 → **WARN**（状态按 active；版本由 commit 表达） |
| `page_baseline` | 1.0.1 | 页面正文 vs `.wiki/page-baseline.json`（受管写背书）：不一致/未登记/基线缺失 → **WARN**（手改是允许的编辑方式，本项只如实报告偏离） |
| `preserved_fold` | 1.0.2 | folded 登记存在 → **skipped**（字节已外置，无字节可验；登记损坏才 WARN） |
| `app_contract` | 1.6.0 A2a | 卡 `features` 含 `app` → 校验 `__src__/app.json`（sa.app/1）；非法 **WARN**（存量 app 未补契约不阻断），detail 列关键错误 |

状态四态（机器可读）：`ok` / `warn` / `fail` / `skipped`（前置项不可用时无法判定）。
CLI 退出码只看 `fail`（与 `sa lint`、`sa network lint` 同口径：**发现问题不是崩溃**）。

不打印、不写盘：本模块是纯只读编排（`check_project` 也是），输出由 CLI 层决定。
"""

from __future__ import annotations

import hashlib
import json
import sys
from typing import Any, Iterable, Mapping

from .. import refs
from ..refs import ProjectRef
from arca_wiki.adapters.filesystem.layout import FILES_DIR
from . import _substrate, card as card_mod, cites as cites_mod
from .component import is_component_card
from .errors import CardError, SessionError
from .kinds import BOOK, CHAPTER, SECTION, SESSION, EntityKind


STATUS_ORDER = ("fail", "warn", "skipped", "ok")

STATUS_ICON = {"ok": "✓", "warn": "WARN", "fail": "✗", "skipped": "—"}


def _item(
    name: str, batch: str, status: str, detail: str, **extra: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "batch": batch,
        "status": status,
        "detail": detail,
    }
    payload.update(extra)
    return payload


def _overall(checks: Iterable[dict[str, Any]]) -> str:
    statuses = {check["status"] for check in checks}
    if "fail" in statuses:
        return "fail"
    if "warn" in statuses:
        return "warn"
    if "skipped" in statuses:
        return "skipped"
    return "ok"


def _check_card(entity: Any, kind: EntityKind) -> tuple[dict[str, Any], dict[str, Any] | None]:
    try:
        card = card_mod.load_card(entity)
    except CardError as exc:
        return _item("card_schema", "card", "fail", f"{kind.label} 卡不可用：{exc}"), None
    return _item("card_schema", "card", "ok", "卡字段/schema 与白名单一致"), card


def _check_file_hash(entity: Any, kind: EntityKind) -> dict[str, Any]:
    """受管文件哈希：卡字节 sha256 vs `__files__/manifest.json` 的**声明**（手改卡的唯一可检出点）。

    为什么读 manifest 声明而不是模型的 `FileRecord.sha256`：承载层在 `verify_files`
    失败时，模型里的记录会带**实际**字节摘要（差异只留在 `errors` 里）；体检要的是
    「声明 vs 实际」这一对，直接读声明最不容易被同化。
    """

    manifest_path = entity.root / FILES_DIR / "manifest.json"
    if not manifest_path.is_file():
        return _item(
            "card_file_hash",
            "card",
            "warn",
            f"没有 __files__/manifest.json（{manifest_path}）；卡不在受管文件索引里",
        )
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _item("card_file_hash", "card", "fail", f"manifest 不可读：{exc}")
    entries = data.get("files") if isinstance(data, Mapping) else None
    if not isinstance(entries, list):
        return _item("card_file_hash", "card", "fail", "manifest.files 不是数组")
    declared = None
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        path = str(entry.get("path") or "").replace("\\", "/")
        if path.split("/")[-1] == kind.card_filename:
            declared = entry
            break
    if declared is None:
        return _item(
            "card_file_hash",
            "card",
            "warn",
            f"manifest 没有登记 {kind.card_filename}（卡不在受管文件索引里）",
        )
    try:
        payload = entity.card_path.read_bytes()
    except OSError as exc:
        return _item("card_file_hash", "card", "fail", f"卡文件不可读：{exc}")
    actual = hashlib.sha256(payload).hexdigest()
    expected = str(declared.get("sha256") or "")
    expected_size = declared.get("size")
    if actual != expected or (
        isinstance(expected_size, int) and expected_size != len(payload)
    ):
        return _item(
            "card_file_hash",
            "card",
            "fail",
            f"卡文件字节与受管声明不一致（手改）：实际 {actual[:12]}…/{len(payload)}B ≠ "
            f"声明 {expected[:12] or '?'}…/{expected_size}B；文件 {kind.card_filename}",
            expected=expected,
            actual=actual,
        )
    return _item("card_file_hash", "card", "ok", f"受管哈希一致（{expected[:12]}…）")


def _check_parts(
    card: dict[str, Any], kind: EntityKind, model: Any
) -> dict[str, Any]:
    if model is None:
        return _item("parts", "card", "skipped", "Space 模型不可用，无法核对落点")
    missing = [part for part, descriptor in card["parts"].items() if descriptor["page_id"] not in model.pages]
    if missing:
        return _item(
            "parts",
            "card",
            "warn",
            f"{len(missing)} 个 part 的落点页不在 Page 树中：{missing}（卡与物理树不一致）",
            missing=missing,
        )
    return _item("parts", "card", "ok", f"{len(card['parts'])} 个 part 落点齐全")


def _check_cites(card: dict[str, Any], kind: EntityKind, project: ProjectRef | None) -> dict[str, Any]:
    if not kind.supports_cites:
        return _item("cites", "cites", "ok", "本级卡无 cites 字段（session 不支持跨级引用）")
    entries = card.get("cites") or []
    issues = cites_mod.check(card, project, kind)
    if issues:
        return _item(
            "cites",
            "cites",
            "fail",
            f"{len(issues)} 条跨级引用不成立：" + "；".join(issues),
            issues=issues,
        )
    return _item("cites", "cites", "ok", f"{len(entries)} 条跨级引用指向的下级实体都存在")


def _check_network(entity: Any) -> dict[str, Any]:
    from ..network import lint as network_lint
    from ..network.errors import NetworkError

    if not entity.network_path.exists():
        return _item("network", "network", "ok", "无迷你网络（未 init，可选）")
    try:
        report = network_lint.lint_network(entity)
    except NetworkError as exc:
        return _item("network", "network", "fail", f"网络 lint 无法执行：{exc}")
    if report["errors"]:
        return _item(
            "network",
            "network",
            "fail",
            f"{len(report['errors'])} 条结构错误：" + "；".join(report["errors"][:3]),
            network_status=report["status"],
        )
    if report["warnings"]:
        return _item(
            "network",
            "network",
            "warn",
            f"{len(report['warnings'])} 条告警：" + "；".join(report["warnings"][:3]),
            network_status=report["status"],
        )
    counts = report.get("counts") or {}
    return _item(
        "network",
        "network",
        "ok",
        f"结构成立（{counts.get('nodes', 0)} 节点 / {counts.get('edges', 0)} 边，"
        f"开放矛盾 {report['open_contradiction_count']}）",
        network_status=report["status"],
    )


def _check_template(card: dict[str, Any], project: ProjectRef | None) -> dict[str, Any]:
    from .query import template_drift

    if card.get("template_id") is None:

        return _item(
            "template",
            "archive",
            "ok",
            "无模板（按元类骨架直接实例化；编排层不发业务模板）",
        )
    drift = template_drift(card, project)
    if drift is None:
        return _item("template", "archive", "ok", "钉住的模板摘要与注册表生效摘要一致")
    if drift["drift"] == "unregistered":
        return _item(
            "template",
            "archive",
            "warn",
            f"模板 {card['template_id']}@{card['template_version']} 已不在注册表中，"
            f"钉住的摘要 {drift['pinned'][:12]}… 无法复核",
            drift=drift,
        )
    return _item(
        "template",
        "archive",
        "warn",
        f"模板 {card['template_id']}@{card['template_version']} 内容已漂移："
        f"{drift['pinned'][:12]}… ≠ {drift['current'][:12]}…",
        drift=drift,
    )


def _page_has_anchor(content: Any, anchor: str) -> bool:
    """页正文里是否有约定锚点。

    Plain 页的正文是 Markdown 字符串：锚点 = 字面量 `{#<anchor>}`（块锚点的约定字面量
    方案；Plain profile 本身没有 AST block_id）。Rich 页的正文是 AST Document：直接查
    `block_ids`（同一锚点值，未来切 Rich 不用改契约）。
    """

    if isinstance(content, str):
        return f"{{#{anchor}}}" in content
    try:
        from arca_wiki.core.content import ast as wiki_ast

        if isinstance(content, wiki_ast.Document):
            return anchor in wiki_ast.block_ids(content)
    except Exception:
        return False
    return False


def _check_legacy_archive_input(card: dict[str, Any]) -> dict[str, Any]:
    """历史 `archived_at` 输入的可观测降级（warn）：状态按 active 计，版本由 commit 表达。"""

    inputs = card.get("lifecycle_inputs")
    legacy = isinstance(inputs, Mapping) and inputs.get("archived_at") is not None
    if legacy:
        return _item(
            "legacy_archive_input",
            "lifecycle",
            "warn",
            "历史归档输入已忽略（archived_at 不再派生状态，按 active 计）；"
            "版本由 git commit 表达",
        )
    return _item(
        "legacy_archive_input",
        "lifecycle",
        "ok",
        "无历史归档输入",
    )


def _check_features(card: dict[str, Any], model: Any) -> dict[str, Any]:
    """特征标签体检：依赖序 + 段落契约（标记存在性，warn 级）。"""

    from .features import FEATURE_ORDER, contracted_sections, dependency_issues

    labels = list(card.get("features") or [])
    if not labels:
        return _item("features", "features", "ok", "未启用特征标签（无标签路由）")
    unknown = [label for label in labels if label not in FEATURE_ORDER]
    if unknown:
        return _item(
            "features",
            "features",
            "fail",
            f"卡里有未知特征标签：{unknown}（受控词汇 {'/'.join(FEATURE_ORDER)}）",
            unknown=unknown,
        )
    missing: list[str] = []
    if model is not None:
        for part in contracted_sections(labels):
            descriptor = card["parts"].get(part)
            if descriptor is None:
                missing.append(part)
                continue
            page = model.pages.get(descriptor["page_id"])
            if page is None or not _page_has_anchor(page.content, part):
                missing.append(part)
    issues = dependency_issues(labels)
    if issues:
        return _item(
            "features",
            "features",
            "warn",
            "标签依赖不成立（先验谱系根，再查段落）：" + "；".join(issues),
            dependency_issues=issues,
            missing=missing,
        )
    if model is None:

        return _item(
            "features",
            "features",
            "skipped",
            "Space 模型不可用，无法核对段落锚点（依赖序已通过）",
        )
    if missing:
        return _item(
            "features",
            "features",
            "warn",
            f"启用的标签缺少规范化段落锚点：{missing}"
            "（内容可空，标记缺席才违规；锚点字面量 {#<part>}）",
            missing=missing,
        )
    return _item(
        "features",
        "features",
        "ok",
        f"标签 {'/'.join(labels)} 的依赖与段落锚点齐全",
    )


def _check_app_contract(entity: Any, card: dict[str, Any]) -> dict[str, Any] | None:
    """app 契约体检（1.6.0 A2a）：卡 `features` 含 `app` 时校验 `__src__/app.json`。

    非法 → **WARN** 而非 FAIL：存量 app session 可能还没写启动契约，阻断体检会把
    「还没补契约」升级成结构错误；本项只如实报告偏离，不判死。契约校验本身是
    fail-closed 的（聚合全部错误），见 :func:`study_arca.app.contract.load_contract`。
    """

    labels = card.get("features") or []
    if "app" not in labels:
        return None
    from ..app import contract as app_contract

    try:
        app_contract.load_contract(entity.root)
    except app_contract.AppContractError as exc:
        errors = list(exc.errors)
        detail = f"{len(errors)} 条契约错误：" + "；".join(errors[:3])
        if len(errors) > 3:
            detail += f"…（共 {len(errors)} 条）"
        return _item("app_contract", "features", "warn", detail, errors=errors)
    return _item(
        "app_contract",
        "features",
        "ok",
        f"{app_contract.SRC_DIR}/{app_contract.APP_CONTRACT_NAME} 契约合法（{app_contract.APP_SCHEMA}）",
    )


def _check_component(card: dict[str, Any]) -> dict[str, Any]:
    """组件卡铁律：组件卡不得存 lifecycle_inputs（fail 级）。"""

    if is_component_card(card):
        if "lifecycle_inputs" in card:
            return _item(
                "component_lifecycle",
                "features",
                "fail",
                "组件 session 的卡出现 lifecycle_inputs：组件无自身生命周期，状态必须沿 "
                "parent 链派生自宿主（双向铁律 4）",
            )
        return _item(
            "component_lifecycle",
            "features",
            "ok",
            "组件卡不存 lifecycle_inputs（状态派生自宿主）",
        )
    if "lifecycle_inputs" not in card:
        return _item(
            "component_lifecycle",
            "features",
            "warn",
            "非组件卡缺少 lifecycle_inputs（生命周期输入无法派生；老卡或手工构造）",
        )
    return _item("component_lifecycle", "features", "ok", "非组件卡有生命周期输入域")


_MISSING = object()


def check_entity(
    entity: Any,
    *,
    model: Any = _MISSING,
    page_paths: Mapping[str, str] | None = None,
    space_note: str = "",
    deep: bool = False,
) -> dict[str, Any]:
    """单实体体检：返回 `{kind, entity_id, status, checks[]}`（只读，不打印）。

    P2-2（终修）：``model``/``page_paths`` 可由 :func:`check_project` 传入——
    项目级体检已加载过一次 Space，逐实体再 ``load_model_lenient`` 会 N 次全量扫描
    （实测 145–296s）。独立调用（不传 model）仍自行加载，语义不变。
    """

    kind = card_mod.kind_spec_for(entity)
    project = getattr(entity, "project_ref", None)
    if model is _MISSING:
        model = None
        page_paths = {}
        if project is not None:
            try:
                model, page_paths, errors, _notices = _substrate.load_model_lenient(
                    project.space_ref, deep=deep
                )
                if errors:
                    space_note = (
                        f"Space 物理树有 {len(errors)} 条结构错误（"
                        + "; ".join(f"{item.code}" for item in errors[:3])
                        + "）"
                    )
            except SessionError as exc:
                space_note = str(exc)
    else:
        page_paths = dict(page_paths or {})

    card_item, card = _check_card(entity, kind)
    checks: list[dict[str, Any]] = [card_item]
    if card is None:
        for name, batch in (
            ("card_file_hash", "card"),
            ("parts", "card"),
            ("cites", "cites"),
            ("network", "network"),
            ("template", "archive"),
            ("features", "features"),
            ("component_lifecycle", "features"),
            ("legacy_archive_input", "lifecycle"),
        ):
            checks.append(_item(name, batch, "skipped", "卡不可用，无法检查"))
    else:
        checks.append(_check_file_hash(entity, kind))
        checks.append(_check_parts(card, kind, model))
        checks.append(_check_cites(card, kind, project))
        checks.append(_check_network(entity))
        checks.append(_check_template(card, project))
        checks.append(_check_features(card, model))
        app_contract = _check_app_contract(entity, card)
        if app_contract is not None:
            checks.append(app_contract)
        checks.append(_check_component(card))
        checks.append(_check_legacy_archive_input(card))

    payload: dict[str, Any] = {
        "kind": kind.name,
        "entity_id": entity.entity_id,
        "entity_ref": str(entity.root),
        "status": _overall(checks),
        "checks": checks,
    }
    if kind.name == "session":
        payload["session_id"] = entity.entity_id
    if space_note:
        payload["space_note"] = space_note
    return payload


def check_project(project: ProjectRef, *, deep: bool = False) -> dict[str, Any]:
    """遍历项目下四级实体逐个体检，给汇总（只读）。

        `deep=True`：强制逐文件重哈希（忽略 `.wiki/catalog.json` 的 stat 命中），
        用于「我要一份当场算出来的证明」的场合；默认走 stat 目录（回执 `file_verify`
        如实标 `catalog` 与 `hash_at`，不是无损证明）。

        1.0.1：另给 `page_baseline` 一项——页面正文 vs「上次受管写背书」的逻辑摘要。
        它不是 `--deep` 专属：正文在 load 时总是全读，`--deep` 只影响 File 字节的口径。
        偏离（手改或篡改）→ **WARN**，不是 FAIL：plain 页的 `__index__.md` 就是正文权威，
        手改是产品允许的编辑方式；下一次受管写把当前态背书为新基线。
    """

    if not isinstance(project, ProjectRef):
        raise SessionError(f"project 必须是 ProjectRef：{project!r}")

    model = None
    page_paths: dict[str, str] = {}
    space_item: dict[str, Any]
    errors: list[Any]
    space_errors: list[Any] = []
    notices: list[Any]
    verify_summary: dict[str, Any] | None = None
    page_summary: dict[str, Any] | None = None
    try:
        result = _substrate.load_space_result(project.space_ref, deep=deep)
        verify_summary = result.file_verify
        page_summary = result.page_verify
        model = result.model
        page_paths = dict(result.page_paths)
        file_paths = _substrate.file_paths_for_model(model, page_paths)
        errors, space_errors = _substrate.split_project_errors(
            list(result.errors), project.project_id, page_paths, file_paths
        )
        notices = list(result.notices)
    except SessionError as exc:
        errors, notices = [], []
        space_item = _item("space_model", "space", "fail", str(exc))
    else:
        if model is None:
            # 「宁可报缺失，不可误报完整」：Space 产不出模型（如重复 PageId 拒绝快照）时，
            # 不能因为 errors 为空就报 ok——那会把结构拒绝伪装成通过。与
            # `sa blob status` 的 `model is None` 守卫同口径，一律判 fail。
            detail_items = list(errors) + list(notices)
            detail = "；".join(
                f"{item.code}: {item.message}" for item in detail_items[:5]
            ) or "Space 快照不可用（model=None）"
            codes = sorted({item.code for item in detail_items})
            space_item = _item(
                "space_model",
                "space",
                "fail",
                f"Space 快照不可用（model=None）：{detail}",
                errors=len(errors),
                space_errors=len(space_errors),
                codes=codes,
            )
        elif errors:
            space_item = _item(
                "space_model",
                "space",
                "fail",
                f"本项目有 {len(errors)} 条结构错误："
                + "；".join(f"{item.code}: {item.message}" for item in errors[:3]),
                errors=len(errors),
                space_errors=len(space_errors),
            )
        else:
            space_item = _item(
                "space_model",
                "space",
                "ok",
                f"Space 模型可用（notices {len(notices)}）"
                f"；其它项目/不可归属的结构错误 {len(space_errors)} 条（不降级本项目）",
                errors=0,
                space_errors=len(space_errors),
            )

    rows: list[dict[str, Any]] = []
    for kind in (SESSION, SECTION, CHAPTER, BOOK):
        for root in sorted(refs.iter_entity_dirs(project.root, kind.name)):
            try:
                ref = refs.resolve_entity(str(root))
            except (refs.RefError, SessionError) as exc:
                rows.append(
                    {
                        "kind": kind.name,
                        "entity_id": root.name,
                        "entity_ref": str(root),
                        "status": "fail",
                        "checks": [
                            _item("card_schema", "card", "fail", str(exc))
                        ],
                    }
                )
                continue
            rows.append(check_entity(ref, model=model, page_paths=page_paths, deep=deep))

    counts = {status: 0 for status in STATUS_ORDER}
    by_kind: dict[str, dict[str, int]] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        bucket = by_kind.setdefault(
            row["kind"], {status: 0 for status in STATUS_ORDER}
        )
        bucket[row["status"]] += 1
    space_checks = [_check_page_baseline(page_summary)]
    fold_item = _check_preserved_fold(project)
    if fold_item is not None:
        space_checks.append(fold_item)
    overall = "fail" if space_item["status"] == "fail" else _overall(
        [{"status": row["status"]} for row in rows]
        + [space_item]
        + space_checks
    )
    return {
        "project_id": project.project_id,
        "project_ref": str(project.root),
        "status": overall,
        "counts": counts,
        "by_kind": by_kind,
        "space": space_item,
        "space_errors": [
            f"{item.code}: {item.message}" for item in space_errors[:20]
        ],
        "space_checks": space_checks,
        "file_verify": verify_summary,
        "page_verify": page_summary,
        "entities": rows,
    }


def _check_preserved_fold(project: ProjectRef) -> dict[str, Any] | None:
    """折叠态标注（1.0.2）：preserved 字节外置后**无字节可验 → skipped**，不 WARN/FAIL。

    判据只读项目根页的 ``preserved-folded.json``（``sa.preserved-fold/1``）：登记存在即
    表明这些路径已不在本 Space 的字节管理范围；篡改/损坏语义只对登记文件本身成立
    （登记坏了才是问题 → WARN，因为它让外置引用失去可核对性）。
    """

    path = project.root / FILES_DIR / "preserved-folded.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _item(
            "preserved_fold",
            "fold",
            "warn",
            f"折叠登记不可读（{exc}）：外置 preserved 引用无法核对；重跑 `sa migrate fold` 可重建",
        )
    if not isinstance(data, dict) or data.get("schema") != "sa.preserved-fold/1":
        return _item(
            "preserved_fold",
            "fold",
            "warn",
            "折叠登记 schema 不符（应为 sa.preserved-fold/1）；重跑 `sa migrate fold` 可重建",
        )
    entries = [item for item in data.get("entries") or () if isinstance(item, dict)]
    total = sum(int(item.get("file_count") or 0) for item in entries)
    return _item(
        "preserved_fold",
        "fold",
        "skipped",
        f"{len(entries)} 棵树已折叠至外部 fixtures（{total} 个源文件；字节不在本 Space 管理范围）"
        "；重建：`sa migrate fold --restore --fixtures <fixtures-root>`",
        folded=len(entries),
        source_files=total,
    )


def _check_page_baseline(page_verify: dict[str, Any] | None) -> dict[str, Any]:
    """页面正文 vs 受管写背书（1.0.1）：偏离是 WARN，不判死。

    为什么不是 FAIL：plain 页的 `__index__.md` **就是**正文权威，手改是 docs 语义允许的
    编辑方式（下一次受管写会按当前态背书）。本项要消灭的是「静默接受」——偏离必须
    被看见、且说得清是「与上次背书不同」，而不是冒充结构错误。
    """

    if not page_verify:
        return _item(
            "page_baseline", "baseline", "skipped", "Space 未加载，无法比对页面正文基线"
        )
    status = page_verify.get("status")
    if status == "absent":
        return _item(
            "page_baseline",
            "baseline",
            "warn",
            "页面正文基线未建立（上一次受管写未登记）：跑一次受管写（如 sa project view）建立；"
            "建立前无法按基线检出正文漂移",
        )
    if status != "ok":
        return _item(
            "page_baseline",
            "baseline",
            "warn",
            f"页面正文基线不可读（{page_verify.get('reason') or 'unknown'}）：本次不比对；"
            "下一次受管写会重建",
        )
    drifted = int(page_verify.get("drifted") or 0)
    unendorsed = int(page_verify.get("unendorsed") or 0)
    stale = int(page_verify.get("stale") or 0)
    checked = int(page_verify.get("checked") or 0)
    sample = list(page_verify.get("drifted_pages") or [])[:3]
    if drifted or unendorsed or stale:
        parts: list[str] = []
        if drifted:
            parts.append(f"{drifted} 页正文与上次受管写背书不一致（手改或篡改）")
        if unendorsed:
            parts.append(f"{unendorsed} 页未在基线中登记")
        if stale:
            parts.append(f"{stale} 条基线条目已不在树中")
        suffix = f"；示例 {sample}" if sample else ""
        return _item(
            "page_baseline",
            "baseline",
            "warn",
            "；".join(parts)
            + suffix
            + "。手改是允许的编辑方式：下一次受管写即按当前态重新背书",
            drifted=drifted,
            unendorsed=unendorsed,
            stale=stale,
        )
    stamp = page_verify.get("endorsed_at") or "未记录时间"
    return _item(
        "page_baseline",
        "baseline",
        "ok",
        f"{checked} 页正文与上次受管写背书一致（背书时间 {stamp}）",
    )


def report_lines(report: dict[str, Any]) -> list[str]:
    """人读摘要：单实体一份逐项行；项目级给每实体一行 + 汇总行。"""

    lines: list[str] = []
    if "checks" in report:
        head = f"{report['kind']} {report['entity_id']}"
        lines.append(f"== {head} · {report['status']} ==")
        for check in report["checks"]:
            icon = STATUS_ICON.get(check["status"], check["status"])
            lines.append(f"  {icon:4} {check['name']:14} [{check['batch']}] {check['detail']}")
        if report.get("space_note"):
            lines.append(f"  [空间] {report['space_note']}")
        return lines

    space = report["space"]
    lines.append(
        f"== project {report['project_id']} · {report['status']}（"
        f"fail {report['counts'].get('fail', 0)} / warn {report['counts'].get('warn', 0)}"
        f" / skipped {report['counts'].get('skipped', 0)} / ok {report['counts'].get('ok', 0)}）=="
    )
    lines.append(
        f"  {STATUS_ICON.get(space['status'], space['status']):4} {space['name']:14} "
        f"[{space['batch']}] {space['detail']}"
    )
    for check in report.get("space_checks") or ():
        icon = STATUS_ICON.get(check["status"], check["status"])
        lines.append(
            f"  {icon:4} {check['name']:14} [{check['batch']}] {check['detail']}"
        )
    for row in report["entities"]:
        icon = STATUS_ICON.get(row["status"], row["status"])
        failing = [item["name"] for item in row["checks"] if item["status"] in ("fail", "warn")]
        suffix = f"（{', '.join(failing)}）" if failing else ""
        lines.append(
            f"  {icon:4} {row['kind']:8} {row['entity_id']} · {row['status']}{suffix}"
        )
    return lines


def print_report(report: dict[str, Any]) -> None:
    """把体检结果打到 stderr（stdout 留给单行 JSON）。"""

    for line in report_lines(report):
        print(line, file=sys.stderr)


__all__ = [
    "STATUS_ICON",
    "STATUS_ORDER",
    "check_entity",
    "check_project",
    "print_report",
    "report_lines",
]
