"""sa 命令行入口（console script ``sa`` / ``python -m study_arca``）。"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .refs import PROJECT_RECORD_NAME, RefError
from .evidence import lint_project
from .docx_render import DOCX_AVAILABLE, RenderDependencyError, render_docx
from .install import (
    PASS,
    SKILL_PACKAGE,
    DocsExportConflict,
    InstallDependencyError,
    agent_init,
    doctor,
    doctor_payload,
    export_docs,
    inject_skills,
    program_workspaces,
)
from .dialect import dialect_status, import_dialect, init_user_dialect, promote_dialect
from .pack import pack_release
from .program import (
    check_program,
    init_program,
    program_index,
    program_status,
)
from .render import build_document, render_html, write_document
from .synthesis import (
    apply_records as apply_synthesis_records,
    build_synthesis_report,
    create_snapshot,
    init_synthesis,
    render_alignment_record,
    synthesis_status,
    validate_synthesis,
)
from .project import (
    EVIDENCE_GRADES,
    ProjectError,
    add_source,
    add_sources_batch,
    new_project,
    status_counts,
)
from .workspace import (
    PROVIDED_AUTHORITY,
    PROVIDED_ROLES,
    PROVIDED_VERIFICATION,
    REFERENCE_RELATIONS,
    WORK_ORDER_STATUS,
    WORKSPACE_TYPES,
    add_provided_input,
    add_reference,
    create_work_order,
    load_work_orders,
    set_work_order_status,
    validate_references,
    verify_reference_authorities,
    workspace_status,
)


DEPRECATED_NO_EQUIVALENT = {
    "program init": (
        "Program 的独立物理形态已消解：根容器改用显式 `sa arca init <dir>`（01 §2.2 arca 规则 1）"
        "；本入口不转发。"
    ),
    "program attach": (
        "Space 归属改由显式成员制登记：`sa space create <arca_ref> --name <short-name>` 写 arca.json members"
        "；git submodule 挂载退役，本入口不转发。"
    ),
    "program set-distribution": (
        "发布舱（local/cloneable）已随 Program 形态弃用，发布链改走 wheel+skill"
        "；无等价动作，本入口不转发。"
    ),
    "program clone": (
        "clone/submodule 传输已弃用，跨机器分发由发布链承担；无等价命令，本入口不转发。"
    ),
    "program bundle": (
        "bundle 迁移包由导出/发布链替代；无等价命令，本入口不转发。"
    ),
    "render pptx": (
        "PPT 渲染由 deck 链承担：`sa deck build`（DeckPlan/RenderLayout → 原生 PPTX）；本入口不转发。"
    ),
}


def _reject_deprecated(entry: str) -> int:
    """废弃入口的硬失败：打印指引到 stderr，返回退出码 1（拒绝，不是用法错误）。"""

    print(f"[ERROR] `{entry}` 已废弃：{DEPRECATED_NO_EQUIVALENT[entry]}", file=sys.stderr)
    return 1


def _emit(payload) -> None:
    """新 CLI 的统一输出：**单行 JSON**（机器可读，全命令一致）。"""

    print(json.dumps(payload, ensure_ascii=False))


def _print_temp_clean(payload: dict) -> None:
    """机会式 `__temp__` 清理的人读摘要（不改变退出码）。"""

    removed = payload.get("removed") or []
    errors = payload.get("errors") or []
    if removed:
        print(
            f"[sa temp] 已清理过期临时项 {len(removed)} 个（{payload.get('bytes', 0)} B）",
            file=sys.stderr,
        )
    for error in errors:
        print(f"[sa temp] 清理未完成：{error}", file=sys.stderr)


def _load_json_option(
    inline: str | None,
    file_path: str | None,
    flag: str,
    expected: type,
) -> object | None:
    """`--props`（内联 JSON）/ `--props-file`（JSON 文件）二选一 → 解析后的对象。

    a：`sa network add-node` 需要传 `props`/`refs` 这类小 JSON 结构。内联 JSON 在
        PowerShell 里转义痛苦，故给文件通道；两者互斥，形态不符即退出码 2（语义拒绝）。
    """

    if inline is not None and file_path is not None:
        raise ProjectError(f"{flag} 与 {flag}-file 只能给一个")
    value = inline
    if file_path is not None:
        try:
            value = Path(file_path).read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise ProjectError(f"{flag}-file 不可读：{file_path}（{exc}）") from exc
    if value is None:
        return None
    try:
        data = json.loads(value)
    except ValueError as exc:
        raise ProjectError(f"{flag} 必须是合法 JSON：{exc}") from exc
    label = {dict: "JSON 对象", list: "JSON 数组"}.get(expected, expected.__name__)
    if not isinstance(data, expected):
        raise ProjectError(f"{flag} 必须是{label}")
    return data


def _parse_cli_date(text: str | None) -> datetime | None:
    """`--date YYYY-MM-DD` → datetime；空 = 用真实时钟。

        为什么钉日期：id 的日期段（`<prefix>-YYYYMMDD-<slug>`）在演示/迁移复现时要可断言。
    """

    if text is None:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ProjectError(
            f"--date 形态非法：{text!r}（应为 YYYY-MM-DD，如 2026-12-02）"
        ) from exc


def _print_report(report, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(
            {"errors": report.errors, "warnings": report.warnings, "infos": report.infos},
            ensure_ascii=False,
            indent=2,
        ))
        return
    for message in report.errors:
        print(f"[ERROR] {message}")
    for message in report.warnings:
        print(f"[WARN ] {message}")
    for message in report.infos:
        print(f"[INFO ] {message}")
    print(
        f"\n汇总：{len(report.errors)} error / {len(report.warnings)} warn / "
        f"{len(report.infos)} info"
    )


def cmd_new(args) -> int:
    """`sa new` 兼容别名（01 §2.8 有等价类）：弃用提示 + 语义转发到 `sa project new`。"""

    from . import arca as arca_ops

    print(
        "[DEPRECATED] `sa new` 已废弃：请改用 `sa project new <space_ref> --title ...`（1.1 移除）",
        file=sys.stderr,
    )
    if args.program:
        raise ProjectError(
            "`sa new --program` 语义已消解：Program 物理形态退役（01 §2.2/§2.8）；"
            "建 arca/Space 用 `sa arca init` / `sa space create`，再在 Space 内执行 `sa project new`"
        )
    if args.root and not (Path(args.root) / ".wiki" / "space.json").is_file():
        raise ProjectError(
            f"`sa new --root` 只接受 Space 目录（需 .wiki/space.json）：{args.root}；"
            "建 arca/Space 用 `sa arca init` / `sa space create`"
        )
    if args.workspace_type != "research" or args.workflow != "cycle":
        print(
            "[WARN] --type/--workflow 已无意义（kind 退役，模板选择归 P3）；本次已忽略",
            file=sys.stderr,
        )
    date = datetime.strptime(args.date, "%Y-%m-%d") if args.date else None
    try:
        payload = arca_ops.new_project(
            args.root,
            title=(args.title or args.slug),
            slug=args.slug,
            date=date,
        )
    except (arca_ops.ArcaError, RefError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_arca(args) -> int:
    """`sa arca init`：显式创建 arca（目录 + arca.json；可选 --space 建首个 Space）。"""

    from . import arca as arca_ops

    if args.action != "init":
        raise ProjectError(f"未知 arca 操作：{args.action}")
    try:
        payload = arca_ops.init_arca(
            args.directory, name=args.name, space=args.space, force=args.force
        )
    except (arca_ops.ArcaError, RefError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_space(args) -> int:
    """`sa space create`：建 Space（wiki `init_space`）+ arca members + 本机短名缓存。"""

    from . import arca as arca_ops

    if args.action != "create":
        raise ProjectError(f"未知 space 操作：{args.action}")
    if not args.name:
        raise ProjectError("space create 需要 --name <短名>")
    try:
        payload = arca_ops.create_space(
            args.arca_ref, name=args.name, path=args.path, force=args.force
        )
    except (arca_ops.ArcaError, RefError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_verify(args) -> int:
    """`sa verify`：既有项目体检 + 版本链「文本/blob 分离」侦查。"""

    from . import refs, tempdirs, version_control
    from .entity import check as check_mod
    from .version_verify import inspect_version_chain, report_lines as vc_report_lines

    raw = args.project
    target = Path(raw).resolve() if raw else Path.cwd()
    if raw and not target.exists():
        raise ProjectError(f"项目目录不存在：{target}")
    project_ref = None
    project_root = target
    if (target / PROJECT_RECORD_NAME).is_file():
        try:
            project_ref = refs.resolve_project(str(target))
        except RefError as exc:
            raise ProjectError(f"项目记录不可解析：{target}（{exc}）") from exc
        project_root = project_ref.root

    if args.install_hooks:
        if not ((project_root / PROJECT_RECORD_NAME).is_file() or (project_root / ".git").exists()):
            raise ProjectError(
                "hook 安装需要 v1 项目目录（__record__.json）或 git 仓库："
                f"{project_root}"
            )
        installed = version_control.ensure_hooks(project_root)
        _emit(
            {
                "status": "installed",
                "command": "verify --install-hooks",
                "project_root": str(project_root),
                **installed,
            }
        )
        return 0

    check = (
        check_mod.check_project(project_ref, deep=args.deep)
        if project_ref is not None
        else None
    )
    version_chain = inspect_version_chain(project_root, deep=args.deep)
    temp_clean = None
    if project_ref is not None:
        try:
            temp_clean = tempdirs.clean_project_temp(project_root)
        except Exception as exc:  # noqa: BLE001 - 机会式清理，绝不阻断体检
            temp_clean = {"removed": [], "bytes": 0, "errors": [str(exc)]}
    if args.json:
        print(
            json.dumps(
                {
                    "check": check,
                    "version_chain": version_chain,
                    "temp_clean": temp_clean,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if check is not None:
            check_mod.print_report(check)
        else:
            print(
                "[sa verify] 非 v1 项目：跳过既有项目体检，仅做版本链侦查",
                file=sys.stderr,
            )
        for line in vc_report_lines(version_chain):
            print(line, file=sys.stderr)
        if temp_clean is not None:
            _print_temp_clean(temp_clean)
    if version_chain["status"] != "ok":
        return 1
    if check is not None and check.get("status") == "fail":
        return 1
    return 0


def cmd_blob(args) -> int:
    """`sa blob status|switch|dedup|prune`：blob 分发诊断、模式迁移与 LFS 运维动作。

        `status`：按 manifest 统计四态（present/not_fetched/folded/missing），回执带
        项目 `blob_transport` 模式与 `allow_hardlinks`（lfs-dedup）；结构错误只按**本项目**
        收敛（同 Space 其它项目的坏页不降级本项目），无法归属的错误进 `space_errors`。
        退出码：有 missing → 1；仅 not_fetched → 0（可恢复，提示 `git lfs pull`）。

        `switch`：切 `local` / `lfs-swap` / `lfs-dedup`（后者先实测 dedup 机制；**仅 macOS /
        Linux 生效，Windows 不支持**，默认拒绝，可 `--allow-unsupported` 覆盖）。
        只改工作树/索引与 `.gitattributes`/`.gitignore`/record，**不 commit**。

        `dedup`：仅 `lfs-dedup` 模式；在项目根执行 `git lfs dedup` 并回执（不 commit）。
        **仅 macOS / Linux 生效，Windows 不支持**。
        `prune`：两种 LFS 模式；执行 `git lfs prune` 回收缓存（`local` 明确拒绝）。
    """

    from . import blob_transport
    from .blob_status import BlobStatusError, inspect_blob_status, report_lines

    raw = args.project
    target = Path(raw).resolve() if raw else Path.cwd()
    if raw and not target.exists():
        raise ProjectError(f"项目目录不存在：{target}")
    if not (target / PROJECT_RECORD_NAME).is_file():
        raise ProjectError(
            f"blob {args.action} 需要 v1 项目目录（含 {PROJECT_RECORD_NAME}）：{target}"
        )

    if args.action == "switch":
        mode = args.mode
        if not mode:
            raise ProjectError(
                "blob switch 需要 <mode>：local / lfs-swap / lfs-dedup"
            )
        try:
            receipt = blob_transport.switch_mode(
                target, mode, allow_unsupported=bool(getattr(args, "allow_unsupported", False))
            )
        except blob_transport.BlobTransportError as exc:
            raise ProjectError(str(exc)) from exc
        if args.json:
            _emit(receipt)
        else:
            for line in blob_transport.report_lines(receipt):
                print(line, file=sys.stderr)
        return 0

    if args.action in ("dedup", "prune"):
        try:
            receipt = (
                blob_transport.run_dedup(target)
                if args.action == "dedup"
                else blob_transport.run_prune(target)
            )
        except blob_transport.BlobTransportError as exc:
            raise ProjectError(str(exc)) from exc
        if args.json:
            _emit(receipt)
        else:
            for line in blob_transport.action_report_lines(receipt):
                print(line, file=sys.stderr)
        return 0 if receipt.get("status") == "ok" else 1

    try:
        report = inspect_blob_status(str(target))
    except BlobStatusError as exc:
        raise ProjectError(str(exc)) from exc
    if args.json:
        _emit(report)
    else:
        for line in report_lines(report):
            print(line, file=sys.stderr)
    return 1 if report["state"] == "error" or report["counts"]["missing"] else 0


def cmd_project(args) -> int:
    """`sa project new|list|index|view|check|coverage`。

        `new`/`list` = 最小根页 + __record__.json；`index` = Space 根页登记索引（ ④，
        只含登记事实）；`view` = 项目根页实体清单，
        `view --space` = Space 级业务汇总；`check` = 项目级体检；
        `coverage` = 收编覆盖矩阵。
    """

    from . import arca as arca_ops
    from . import refs as refs_mod
    from . import tempdirs
    from . import views as views_mod
    from .entity import check as check_mod
    from .entity.errors import SessionError

    try:
        if args.space_view and args.action != "view":
            raise ProjectError("`--space` 只用于 `project view --space <space_ref>`")
        if args.action == "new":
            if not args.title:
                raise ProjectError("project new 需要 --title")
            payload = arca_ops.new_project(args.space_ref, title=args.title, slug=args.slug)
        elif args.action == "list":

            payload = arca_ops.list_projects(
                args.space_ref,
                verify_files=bool(getattr(args, "deep", False)),
                deep=bool(getattr(args, "deep", False)),
            )
        elif args.action == "index":
            payload = views_mod.space_index(args.space_ref)
        elif args.action == "view":
            if args.space_view:
                if args.space_ref:
                    raise ProjectError(
                        "project view 的 `--space` 与项目引用不可同时给出"
                    )
                report = views_mod.space_view(args.space_view)
                views_mod.print_space_view(report)
                _emit(report)
                return 0
            payload = views_mod.project_view(refs_mod.resolve_project(args.space_ref))
        elif args.action == "coverage":
            project = refs_mod.resolve_project(args.space_ref)
            report = views_mod.coverage_matrix(project)
            views_mod.print_coverage(report)
            _emit(report)
            return 0
        elif args.action == "check":
            project = refs_mod.resolve_project(args.space_ref)
            report = check_mod.check_project(project, deep=bool(getattr(args, "deep", False)))
            try:
                temp_clean = tempdirs.clean_project_temp(project.root)
            except Exception as exc:  # noqa: BLE001 - 机会式清理，绝不阻断体检
                temp_clean = {"removed": [], "bytes": 0, "errors": [str(exc)]}
            report = {**report, "temp_clean": temp_clean}
            check_mod.print_report(report)
            if temp_clean["removed"] or temp_clean["errors"]:
                _print_temp_clean(temp_clean)
            _emit({"status": report["status"], "command": "project check", **report})
            return 1 if report["status"] == "fail" else 0
        elif args.action == "ensure":
            from . import blob_transport, project_ensure, version_control

            try:
                receipt = project_ensure.ensure(args.space_ref)
            except version_control.VersionControlError as exc:
                raise ProjectError(str(exc)) from exc
            except blob_transport.BlobTransportError as exc:
                raise ProjectError(str(exc)) from exc
            if getattr(args, "json_out", False):
                _emit(receipt)
            else:
                for line in project_ensure.report_lines(receipt):
                    print(line, file=sys.stderr)
            return 0 if receipt["status"] in ("ok", "changed") else 1
        elif args.action == "reconcile":
            from .entity import reconcile as reconcile_mod

            result = reconcile_mod.reconcile(
                args.space_ref,
                apply=bool(getattr(args, "apply", False)),
                page_ids=getattr(args, "pages", None),
                all_pages=bool(getattr(args, "all_pages", False)),
            )
            if not getattr(args, "json_out", False):
                for line in reconcile_mod.report_lines(result):
                    print(line)
            _emit(result)
            return 0
        elif args.action == "large-text":
            from . import large_text

            if not args.space_ref:
                raise ProjectError("project large-text 需要 <path>（项目内相对路径或文件）")
            payload = large_text.register(
                args.space_ref,
                reason=args.reason or "",
                project=getattr(args, "project_root", None),
                sha256=getattr(args, "sha256", None),
                size=getattr(args, "size", None),
            )
        else:
            raise ProjectError(f"未知 project 操作：{args.action}")
    except (arca_ops.ArcaError, RefError, SessionError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_file(args) -> int:
    """`sa file restore`：按 manifest 声明摘要把输入字节写回 Page 对象区。"""

    from . import refs
    from .entity import _substrate

    if args.action != "restore":
        raise ProjectError(f"未知 file 操作：{args.action}")
    input_path = Path(args.input)
    if not input_path.is_file():
        raise ProjectError(f"--input 不是文件：{input_path}")
    if args.target:
        target = Path(args.target)
        if (target / PROJECT_RECORD_NAME).is_file():
            space = refs.resolve_project(target).space_ref
        else:
            space = refs.resolve_space(str(target))
    else:
        space = refs.find_ancestor_space(input_path.parent) or refs.find_ancestor_space()
        if space is None:
            raise ProjectError("无法从 --input/当前目录推断 Space；请显式给 <space|project>")
    result = _substrate.restore_object(
        space,
        page_id=args.page,
        file_id=args.file,
        payload=input_path.read_bytes(),
    )
    _emit({"status": "committed", "command": "file restore", **result})
    return 0


def cmd_migrate(args) -> int:
    """`sa migrate verify <report>` / `fold <space>` / `repair-aliases <space|project>` /
    `layout-v2 <project>`。

        verify = 迁移报告四层复验；fold = 把 Space 内 preserved zip/manifest
        字节折叠到外部 fixtures（1.0.2，幂等；``--restore`` 回填）；repair-aliases =
        二次 apply 后 preserved alias 悬空修复（按 domain → ``legacy-<domain>`` 树对齐）；
        layout-v2 = 旧页面布局（page.json/files/record.json）→ ``__xxx__`` 薄转换器。
    """

    if args.action == "layout-v2":
        from .migrate.layout_v2 import LayoutMigrationError, migrate_layout_v2, report_lines

        if not args.target:
            raise ProjectError("migrate layout-v2 需要项目目录/项目 id")
        try:
            result = migrate_layout_v2(
                args.target,
                dry_run=args.dry_run,
                strict=getattr(args, "strict", False),
            )
        except LayoutMigrationError as exc:
            raise ProjectError(str(exc)) from exc
        if not args.json:
            for line in report_lines(result):
                print(line)
        _emit(result)
        status = result.get("status")
        if status == "conflict":
            return 2
        if status == "failed":
            return 1
        return 0

    if args.action == "verify":
        from .migrate.verify import VerifyError, report_lines as verify_lines, verify_report

        if not args.target:
            raise ProjectError("migrate verify 需要迁移报告路径")
        try:
            result = verify_report(
                args.target, sample=args.sample, fixture_root=args.fixtures
            )
        except VerifyError as exc:
            raise ProjectError(str(exc)) from exc
        for line in verify_lines(result):
            print(line)
        _emit(result)
        return 1 if result["status"] == "fail" else 0

    if args.action == "fold":
        from .migrate.fold import FoldError, fold_preserved, report_lines, restore_preserved

        if not args.target:
            raise ProjectError("migrate fold 需要 Space 目录/短名")
        try:
            if args.restore:
                if not args.fixtures:
                    raise ProjectError("migrate fold --restore 需要 --fixtures <fixtures-root>")
                result = restore_preserved(
                    args.target,
                    fixture_root=args.fixtures,
                    project_ids=args.project,
                    dry_run=args.dry_run,
                )
            else:
                result = fold_preserved(
                    args.target,
                    report=args.report_path,
                    fixture_root=args.fixtures,
                    project_ids=args.project,
                    dry_run=args.dry_run,
                )
        except FoldError as exc:
            raise ProjectError(str(exc)) from exc
        if not args.json:
            for line in report_lines(result):
                print(line)
        _emit(result)
        return 0

    if args.action == "repair-aliases":
        from .migrate.repair import RepairError, repair_aliases, report_lines as repair_lines

        if not args.target:
            raise ProjectError("migrate repair-aliases 需要 Space 目录/短名或项目目录")
        try:
            result = repair_aliases(
                args.target, project_ids=args.project, dry_run=args.dry_run
            )
        except RepairError as exc:
            raise ProjectError(str(exc)) from exc
        if not args.json:
            for line in repair_lines(result):
                print(line)
        _emit(result)
        return 0

    raise ProjectError(f"未知 migrate 操作：{args.action}")


def cmd_session(args) -> int:
    """`sa session new|add-component|list|show|cite|suspend|resume|check|attach|write-body`。

     元类 + 生命周期操作/体检（版本由 git commit 承载）。
    R：`add-component` 在宿主下挂组件 session（材料库首个物种；显式创建不自动铺）。
        输出遵循 惯例：成功为**单行 JSON**；语义拒绝走 `ProjectError`（退出码 2）；
        `check` 发现问题（fail）退码 1（与 `sa lint` 同口径：问题不是崩溃）。
    """

    from . import refs as refs_mod
    from .entity import check as check_mod
    from .entity import page as page_mod
    from .entity.errors import SessionError
    from .network.errors import NetworkError
    from .session import instantiate as session_instantiate
    from .session import lifecycle as session_lifecycle
    from .session import query as session_query

    try:
        if args.action == "new":
            if not args.template:
                raise ProjectError("session new 需要 --template <stp-id>（先定义再使用）")
            if not args.title:
                raise ProjectError("session new 需要 --title")
            project = refs_mod.resolve_project(args.target)
            parent_ref = None
            if args.parent:
                parent_ref = refs_mod.resolve_session(args.parent, project=project)
            else:


                try:
                    enclosing = refs_mod.find_ancestor_session(Path.cwd())
                except RefError:
                    enclosing = None
                if enclosing is not None:
                    print(
                        f"[INFO] 当前位于 session {enclosing.session_id} 目录内；"
                        "本次已建为项目顶层 session。要挂到父 session 下请显式给 "
                        f"`--parent {enclosing.session_id}`（子 session 的物理落点随父）",
                        file=sys.stderr,
                    )
            payload = session_instantiate.instantiate(
                project,
                template_id=args.template,
                title=args.title,
                slug=args.slug,
                template_version=args.template_version,
                parent=parent_ref,
                date=_parse_cli_date(args.date),
            )
            payload = {"status": "committed", "command": "session new", **payload}
        elif args.action == "add-component":
            if not args.template:
                raise ProjectError(
                    "session add-component 需要 --template <cmp-id>（组件模板，component:true）"
                )
            if not args.title:
                raise ProjectError("session add-component 需要 --title")
            host = refs_mod.resolve_session(args.target)
            payload = session_instantiate.add_component(
                host,
                template_id=args.template,
                title=args.title,
                slug=args.slug,
                template_version=args.template_version,
            )
            payload = {"status": "committed", "command": "session add-component", **payload}
        elif args.action == "list":
            project = refs_mod.resolve_project(args.target)
            payload = {"status": "ok", "command": "session list", **session_query.list_sessions(project)}
        elif args.action == "show":
            session = refs_mod.resolve_session(args.target)
            payload = {"status": "ok", "command": "session show", **session_query.show_session(session)}
        elif args.action == "attach":
            if not args.attach_source:
                raise ProjectError("session attach 需要 <path>（要挂进该页 __files__/ 的本地文件）")
            session = refs_mod.resolve_session(args.target)
            payload = page_mod.attach_file(
                session,
                args.attach_source,
                name=args.as_name,
                page_id=args.page,
            )
            payload = {"status": "committed", "command": "session attach", **payload}
        elif args.action == "write-body":
            if args.body_file is not None and args.stdin:
                raise ProjectError("session write-body 的 --file 与 --stdin 只能给一个")
            if args.body_file is None and not args.stdin:
                raise ProjectError("session write-body 需要 --file <md> 或 --stdin")
            if args.body_file is not None:
                text = Path(args.body_file).read_text(encoding="utf-8")
            else:
                text = sys.stdin.read()
            session = refs_mod.resolve_session(args.target)
            payload = page_mod.write_body(
                session,
                text,
                part=args.part_name,
                expected_revision=args.expected_revision,
            )
            payload = {"status": "committed", "command": "session write-body", **payload}
        elif args.action in ("suspend", "resume"):
            session = refs_mod.resolve_session(args.target)
            if args.action == "suspend":
                payload = session_lifecycle.suspend(session, note=args.note)
            else:
                payload = session_lifecycle.resume(session)
            payload = {"status": "committed", "command": f"session {args.action}", **payload}
        elif args.action == "check":
            session = refs_mod.resolve_session(args.target)
            report = check_mod.check_entity(session)
            check_mod.print_report(report)
            _emit({"command": "session check", **report})
            return 1 if report["status"] == "fail" else 0
        elif args.action == "cite":
            from . import citation, commit_reader

            target = refs_mod.resolve_session(args.target)
            if args.verify:
                verify = citation.verify_entity(target)
                _emit({"command": "session cite --verify", **verify})
                return 1 if verify["status"] == "broken" else 0
            if not args.source:
                raise ProjectError("session cite 需要 --from <project>@<commit>")
            project_spec, commit_spec = commit_reader.split_ref(args.source)
            project_ref = commit_reader.resolve_project(
                project_spec, space=target.project_ref.space_ref
            )
            try:
                payload = citation.cite_from_commit(
                    target, project_ref, commit_spec, args.node
                )
            except citation.CitationError as exc:
                raise ProjectError(str(exc)) from exc
            payload = {"status": "committed", "command": "session cite", **payload}
        else:
            raise ProjectError(f"未知 session 操作：{args.action}")
    except (SessionError, RefError, NetworkError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_narrative(args) -> int:
    """`sa section|chapter|book new|list|show|cite|suspend|resume|check|attach|write-body`。

     叙事元类 + 生命周期/体检/引用修订（`cite-add`/`cite-remove`）/commit 引用。
        与 session 命令族对称；实现是四级共用的一份（`study_arca.entity.*`），本函数只做
        kind 绑定与回执组装。输出纪律同：成功为**单行 JSON**；语义拒绝走 `ProjectError`
        （退出码 2）；`check` 的 fail 退码 1。
    """

    from . import refs as refs_mod
    from .entity import check as check_mod
    from .entity import page as page_mod
    from .entity.errors import SessionError
    from .network.errors import NetworkError
    from .narrative import cites as narrative_cites
    from .narrative import lifecycle as narrative_lifecycle
    from .narrative import query as narrative_query
    from .narrative.instantiate import instantiate as narrative_instantiate

    kind = args.entity_kind

    try:
        if args.action == "new":
            if not args.title:
                raise ProjectError(f"{kind} new 需要 --title")
            project = refs_mod.resolve_project(args.target)
            cite_entries = narrative_cites.normalize(
                project, narrative_cites.parse_specs(args.cite), host_kind=kind
            )
            payload = narrative_instantiate(
                project,
                kind=kind,
                template_id=args.template,
                title=args.title,
                slug=args.slug,
                template_version=args.template_version,
                cites=cite_entries or None,
                date=_parse_cli_date(args.date),
            )
            payload = {"status": "committed", "command": f"{kind} new", **payload}
        elif args.action == "list":
            project = refs_mod.resolve_project(args.target)
            payload = {
                "status": "ok",
                "command": f"{kind} list",
                **narrative_query.list_entities(project, kind),
            }
        elif args.action == "show":
            entity = refs_mod.resolve_entity(args.target, kind=kind)
            payload = {
                "status": "ok",
                "command": f"{kind} show",
                **narrative_query.show_entity(entity),
            }
        elif args.action == "attach":
            if not args.attach_source:
                raise ProjectError(f"{kind} attach 需要 <path>（要挂进该页 __files__/ 的本地文件）")
            entity = refs_mod.resolve_entity(args.target, kind=kind)
            payload = page_mod.attach_file(
                entity,
                args.attach_source,
                name=args.as_name,
                page_id=args.page,
            )
            payload = {"status": "committed", "command": f"{kind} attach", **payload}
        elif args.action == "write-body":
            if args.body_file is not None and args.stdin:
                raise ProjectError(f"{kind} write-body 的 --file 与 --stdin 只能给一个")
            if args.body_file is None and not args.stdin:
                raise ProjectError(f"{kind} write-body 需要 --file <md> 或 --stdin")
            if args.body_file is not None:
                text = Path(args.body_file).read_text(encoding="utf-8")
            else:
                text = sys.stdin.read()
            entity = refs_mod.resolve_entity(args.target, kind=kind)
            payload = page_mod.write_body(
                entity,
                text,
                part=args.part_name,
                expected_revision=args.expected_revision,
            )
            payload = {"status": "committed", "command": f"{kind} write-body", **payload}
        elif args.action in ("suspend", "resume"):
            entity = refs_mod.resolve_entity(args.target, kind=kind)
            if args.action == "suspend":
                payload = narrative_lifecycle.suspend(entity, note=args.note)
            else:
                payload = narrative_lifecycle.resume(entity)
            payload = {"status": "committed", "command": f"{kind} {args.action}", **payload}
        elif args.action == "check":
            entity = refs_mod.resolve_entity(args.target, kind=kind)
            report = check_mod.check_entity(entity)
            check_mod.print_report(report)
            _emit({"command": f"{kind} check", **report})
            return 1 if report["status"] == "fail" else 0
        elif args.action in ("cite-add", "cite-remove"):
            if not args.cite:
                raise ProjectError(
                    f"{kind} {args.action} 需要 --cite <kind>:<id>[:<project_id>]"
                )
            entity = refs_mod.resolve_entity(args.target, kind=kind)
            if args.action == "cite-add":
                payload = narrative_cites.add(entity, args.cite, note=args.note)
            else:
                payload = narrative_cites.remove(entity, args.cite)
            payload = {"status": "committed", "command": f"{kind} {args.action}", **payload}
        elif args.action == "cite":
            from . import citation, commit_reader

            target = refs_mod.resolve_entity(args.target, kind=kind)
            if args.verify:
                verify = citation.verify_entity(target)
                _emit({"command": f"{kind} cite --verify", **verify})
                return 1 if verify["status"] == "broken" else 0
            if not args.source:
                raise ProjectError(f"{kind} cite 需要 --from <project>@<commit>")
            project_spec, commit_spec = commit_reader.split_ref(args.source)
            project_ref = commit_reader.resolve_project(
                project_spec, space=target.project_ref.space_ref
            )
            try:
                payload = citation.cite_from_commit(
                    target, project_ref, commit_spec, args.node
                )
            except citation.CitationError as exc:
                raise ProjectError(str(exc)) from exc
            payload = {"status": "committed", "command": f"{kind} cite", **payload}
        else:
            raise ProjectError(f"未知 {kind} 操作：{args.action}")
    except (SessionError, RefError, NetworkError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_network(args) -> int:
    """`sa network init|show|lint|trace|fork`：推理网络。

        输出遵循 惯例：成功为**单行 JSON**；语义拒绝走 `ProjectError`（退出码 2）。
        `lint` 发现结构错误时退出码 1（对齐 `sa lint`：错误不是崩溃）；开放矛盾是报告项，
        **不**影响退出码。
    """

    from . import refs as refs_mod
    from .network import lint as network_lint
    from .network import ops as network_ops
    from .network import view as network_view
    from .network.errors import NetworkError

    try:
        if args.action == "init":
            entity = refs_mod.resolve_entity(args.target)
            payload = network_ops.init_network(entity)
            payload = {"status": "committed", "command": "network init", **payload}
        elif args.action == "show":
            entity = refs_mod.resolve_entity(args.target)
            payload = network_view.show_network(entity)
            payload = {"status": "ok", "command": "network show", **payload}
        elif args.action == "lint":
            entity = refs_mod.resolve_entity(args.target)
            report = network_lint.lint_network(entity)
            _emit({"command": "network lint", **report})
            return 1 if report["errors"] else 0
        elif args.action == "trace":
            if not args.node:
                raise ProjectError("network trace 需要 --node <node_id>")
            entity = refs_mod.resolve_entity(args.target)
            payload = network_view.trace_network(entity, args.node)
            payload = {"status": "ok", "command": "network trace", **payload}
        elif args.action == "fork":
            if not args.source:
                raise ProjectError("network fork 需要 --from <源实体>")
            if not args.node:
                raise ProjectError("network fork 需要 --node <源网络里的节点 id>")
            target = refs_mod.resolve_entity(args.target)
            source = refs_mod.resolve_entity(args.source)
            payload = network_ops.fork(
                target, source, args.node, deepcopy=args.deepcopy
            )
            payload = {"status": "committed", "command": "network fork", **payload}
        elif args.action == "add-node":
            if not args.node_type:
                raise ProjectError("network add-node 需要 --type <节点类型>")
            if not args.label:
                raise ProjectError("network add-node 需要 --label <人读标签>")
            entity = refs_mod.resolve_entity(args.target)
            props = _load_json_option(args.props, args.props_file, "--props", dict)
            node_refs = _load_json_option(args.refs, None, "--refs", list)
            payload = network_ops.add_node(
                entity,
                type=args.node_type,
                label=args.label,
                props=props,
                refs=node_refs,
                node_id=args.node_id,
            )
            payload = {"status": "committed", "command": "network add-node", **payload}
        elif args.action == "link":
            for flag, value in (
                ("--rel", args.rel),
                ("--from-node", args.from_node),
                ("--to-node", args.to_node),
            ):
                if not value:
                    raise ProjectError(f"network link 需要 {flag}")
            entity = refs_mod.resolve_entity(args.target)
            payload = network_ops.link(
                entity,
                rel=args.rel,
                from_node=args.from_node,
                to_node=args.to_node,
                note=args.note,
            )
            payload = {"status": "committed", "command": "network link", **payload}
        elif args.action == "retract":
            if not args.node:
                raise ProjectError("network retract 需要 --node <node_id>")
            entity = refs_mod.resolve_entity(args.target)
            payload = network_ops.retract(entity, args.node)
            payload = {"status": "committed", "command": "network retract", **payload}
        else:
            raise ProjectError(f"未知 network 操作：{args.action}")
    except (NetworkError, RefError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_template(args) -> int:
    """`sa template register|list`：session-like 模板的两级注册表（项目级 / arca 级）。"""

    from . import refs as refs_mod
    from .templates import registry as template_registry
    from .templates import template as template_mod
    from .session.errors import SessionError

    try:
        target = Path(str(args.target))
        if target.is_dir() and (target / refs_mod.ARCA_META_NAME).is_file():
            registry = template_registry.TemplateRegistry(arca=refs_mod.resolve_arca(target))
            default_level = "arca"
        else:
            registry = template_registry.TemplateRegistry(project=refs_mod.resolve_project(args.target))
            default_level = "project"

        if args.action == "register":
            if not args.file:
                raise ProjectError("template register 需要 --file <模板 JSON>")
            try:
                data = json.loads(Path(args.file).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ProjectError(f"模板文件不可读或不是合法 JSON：{args.file}（{exc}）") from exc
            template = template_mod.parse_template(data)
            payload = registry.register(
                template, level=args.level or default_level, force=args.force
            )
            for warning in payload.get("warnings") or []:
                tag = "[INFO]" if "继承深度" in warning else "[WARN]"
                print(f"{tag} {warning}", file=sys.stderr)
            if payload.get("overwritten"):
                previous = payload.get("previous_sha256") or "<未知>"
                print(
                    f"[WARN] 已覆盖同版本模板 {payload['template_id']}@{payload['version']}："
                    f"sha256 {previous[:12]}… → {(payload.get('sha256') or '')[:12]}…。"
                    "此后**新实例**的语义随之改变；既有实例卡里的 template_sha256 与当前文件"
                    "不一致时 `sa session show` 会报漂移警告（历史实例不会自动更新）",
                    file=sys.stderr,
                )
            payload = {"status": "committed", "command": "template register", **payload}
        else:
            payload = {"status": "ok", "command": "template list", **registry.rows()}
    except (SessionError, RefError) as exc:
        raise ProjectError(str(exc)) from exc
    _emit(payload)
    return 0


def cmd_pack(args) -> int:
    output = pack_release(Path(args.project), args.version, force=args.force)
    print(f"已打包：{output}")
    return 0


def cmd_dialect(args) -> int:
    if args.action == "init":
        from .project import REPO_ROOT
        print(f"已初始化用户方言：{init_user_dialect(REPO_ROOT)}")
        return 0
    if args.action == "status":
        from .project import REPO_ROOT
        print(json.dumps(
            dialect_status(REPO_ROOT, args.workspace),
            ensure_ascii=False,
            indent=2,
        ))
        return 0
    if args.action == "import":
        if not args.workspace or not args.source:
            raise ProjectError("dialect import 需要 --workspace 和 --source")
        print(f"已导入工作区方言：{import_dialect(args.workspace, args.source)}")
        return 0
    if args.action == "promote":
        if not args.workspace or not args.scope:
            raise ProjectError("dialect promote 需要 --workspace 和 --scope")
        from .project import REPO_ROOT
        promoted = promote_dialect(
            REPO_ROOT,
            args.workspace,
            scope=args.scope,
            output=args.output,
        )
        print(f"已生成方言晋升结果：{promoted}")
        return 0
    raise ProjectError(f"未知 dialect 操作：{args.action}")


def cmd_source(args) -> int:
    if args.batch:
        batch_path = Path(args.batch)
        if not batch_path.exists():
            print(f"[ERROR] 找不到批量文件：{batch_path}", file=sys.stderr)
            return 2
        try:
            payload = json.loads(batch_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"[ERROR] 批量文件不是合法 JSON：{exc}", file=sys.stderr)
            return 2
        items = payload.get("sources") if isinstance(payload, dict) else payload
        created = add_sources_batch(Path(args.project), items)
        print(f"已建 {len(created)} 条来源：")
        for path in created:
            print(f"  {path.name}")
        return 0

    required = {
        "--title": args.title,
        "--tool": args.tool,
        "--locator": args.locator,
        "--publisher": args.publisher,
    }
    missing = [flag for flag, value in required.items() if not value]
    if missing:
        print(f"[ERROR] 缺少参数：{', '.join(missing)}（或用 --batch）", file=sys.stderr)
        return 2

    dest = add_source(
        Path(args.project),
        title=args.title,
        tool=args.tool,
        locator=args.locator,
        publisher=args.publisher,
        grade=args.grade,
        query=args.query,
        source_type=args.type,
        license_text=args.license,
        notes=args.notes,
        slug=args.slug,
    )
    print(f"已建来源：{dest}")
    print("请补充 extracted.md 的摘录与口径，并把原始文件放入 raw/。")
    return 0


def cmd_lint(args) -> int:
    report = lint_project(
        Path(args.project),
        stale_days=args.stale_days,
        report_path=args.report,
    )
    _print_report(report, args.json)
    if report.errors:
        return 1
    if args.strict and report.warnings:
        return 1
    return 0


def cmd_status(args) -> int:
    counts = status_counts(Path(args.project))
    counts["workspace"] = workspace_status(Path(args.project))
    cycle = None
    if (Path(args.project) / "research/cycle.json").exists():
        from .cycle import cycle_status
        cycle = cycle_status(Path(args.project))
        counts["research_cycle"] = cycle
    if args.json:
        print(json.dumps(counts, ensure_ascii=False, indent=2))
        return 0
    print(f"项目：{counts['id']}  {counts['title']}")
    print(f"工作区类型：{counts['workspace'].get('workspace_type') or 'legacy'}")
    print(f"状态：{counts['status']}")
    print(f"工单：{counts['workspace']['work_orders']} "
          f"(待处理 {counts['workspace']['work_orders_open']})")
    print(f"首席研究员材料：{counts['workspace']['provided_inputs']}  "
          f"引用：{counts['workspace']['references']}")
    if counts["workspace"].get("workspace_type") == "research":
        print(f"来源：{counts['sources']}  "
              f"(E1={counts['grades']['E1']} E2={counts['grades']['E2']} "
              f"E3={counts['grades']['E3']} E4={counts['grades']['E4']})")
        print(f"结论：{counts['claims']}  "
              f"(high={counts['confidence']['high']} "
              f"medium={counts['confidence']['medium']} low={counts['confidence']['low']})")
        print(f"基准事实：{counts['facts']}  冲突：{counts['conflicts']} "
              f"(未决 {counts['conflicts_unresolved']})")
    if cycle is not None:
        print(f"研究循环：{len(cycle['rounds'])} 轮；{sum(a['status'] == 'open' for a in cycle['actions'])} 个待处理任务；当前约定 {cycle['current_agreement']}")
    if counts.get("waivers"):
        print(f"Gate waiver：{counts['waivers']} 项")
    return 0


def cmd_temp(args) -> int:
    """`sa temp clean`：清理项目内过期 `__temp__`（默认 1 天）。"""

    from datetime import timedelta

    from . import refs as refs_mod
    from . import tempdirs

    if args.action != "clean":
        raise ProjectError(f"未知 temp 操作：{args.action}")
    raw = args.project
    target = Path(raw).resolve() if raw else Path.cwd()
    try:
        project = refs_mod.resolve_project(str(target))
    except RefError as exc:
        raise ProjectError(f"temp clean 需要项目目录：{target}（{exc}）") from exc
    days = args.older_than if args.older_than is not None else 1
    if days < 0:
        raise ProjectError(f"--older-than 必须是非负整数天：{days}")
    result = tempdirs.clean_project_temp(project.root, timedelta(days=days))
    payload = {
        "status": "ok" if not result["errors"] else "partial",
        "command": "temp clean",
        "project_id": project.project_id,
        "project_root": str(project.root),
        "older_than_days": days,
        "removed": len(result["removed"]),
        "bytes": result["bytes"],
        "paths": result["removed"],
        "errors": result["errors"],
    }
    if not args.json:
        _print_temp_clean(result)
    _emit(payload)
    return 1 if result["errors"] else 0


def cmd_work(args) -> int:
    project = Path(args.project)
    if args.action == "new":
        if not args.title or not args.goal:
            raise ProjectError("work new 需要 --title 和 --goal")
        path = create_work_order(project, args.title, args.goal, status=args.status)
        print(f"已创建工单：{path}")
        return 0
    if args.action == "status":
        if not args.id or not args.status:
            raise ProjectError("work status 需要 --id 和 --status")
        path = set_work_order_status(project, args.id, args.status)
        print(f"已更新工单：{path}")
        return 0
    orders = load_work_orders(project)
    if args.json:
        print(json.dumps(orders, ensure_ascii=False, indent=2))
    elif not orders:
        print("当前工作区没有工单")
    else:
        for order in orders:
            print(f"{order['id']}  {order['status']:<8}  {order['title']}")
    return 0


def cmd_input(args) -> int:
    if args.action != "add":
        raise ProjectError(f"未知 input 操作：{args.action}")
    destination, item = add_provided_input(
        Path(args.project),
        args.file,
        role=args.role,
        authority=args.authority,
        verification=args.verification,
    )
    print(f"已登记首席研究员材料：{item['id']}  {destination}")
    return 0


def cmd_program(args) -> int:
    if args.action in {
        "init",
        "attach",
        "set-distribution",
        "clone",
        "bundle",
    }:
        return _reject_deprecated(f"program {args.action}")
    if args.action == "status":
        status = program_status(args.path)
        print(json.dumps(status, ensure_ascii=False, indent=2) if args.json else
              f"{status['id']}  {status['distribution']}  {len(status['submodules'])} 个子模块")
        return 0
    if args.action == "check":
        errors, warnings = check_program(args.path, require_cloneable=args.require_cloneable)
        for message in errors:
            print(f"[ERROR] {message}")
        for message in warnings:
            print(f"[WARN ] {message}")
        print(f"program check：{len(errors)} error / {len(warnings)} warn")
        return 1 if errors else 0
    if args.action == "index":
        data = program_index(args.path)
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(text, encoding="utf-8")
            print(f"已生成 program 索引：{output}")
        else:
            print(text, end="")
        return 0
    raise ProjectError(f"未知 program 操作：{args.action}")


def cmd_ref(args) -> int:
    if args.action == "add":
        if not args.source_workspace or not args.artifact or not args.relation:
            raise ProjectError("ref add 需要 --source-workspace、--artifact 和 --relation")
        path, manifest = add_reference(
            Path(args.project),
            args.source_workspace,
            args.artifact,
            relation=args.relation,
            artifact_id=args.artifact_id,
        )
        print(f"已物化引用：{manifest['id']}  {path}")
        return 0
    errors = validate_references(Path(args.project))
    if args.action == "verify":
        if not args.search_root:
            raise ProjectError("ref verify 需要 --search-root")
        for status in verify_reference_authorities(Path(args.project), args.search_root):
            print(
                f"{status['id']}: {status['authority_state']} "
                f"target={status['target_workspace']} "
                f"pin={status['target_commit'] or '-'} "
                f"current={status['current_commit'] or '-'}"
            )
    for message in errors:
        print(f"[ERROR] {message}")
    print(f"引用检查：{len(errors)} error")
    return 1 if errors else 0


def cmd_synthesis(args) -> int:
    project = Path(args.project)
    if args.action == "init":
        print(init_synthesis(project))
        return 0
    if args.action == "validate":
        errors = validate_synthesis(project)
        for message in errors:
            print(f"[ERROR] {message}")
        print(f"synthesis：{len(errors)} error")
        return 1 if errors else 0
    if args.action == "status":
        value = synthesis_status(project)
        if args.json:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        else:
            print(f"当前模型：{value['model_sha256']}")
            for round_record in value["rounds"]:
                topic = round_record.get("topic_title") or round_record["goal"]
                print(
                    f"{round_record['id']}  {round_record['status']:<6}  "
                    f"{topic}  process={round_record.get('process') or 'legacy'}  "
                    f"route={round_record['decision']}"
                )
                if any(round_record.get(field) for field in (
                    "design_proposals",
                    "design_decisions",
                    "advisory_panels",
                    "specialist_tasks",
                )):
                    print(
                        "  design: "
                        f"proposals={round_record['design_proposals']} "
                        f"decisions={round_record['design_decisions']} "
                        f"panels={round_record['advisory_panels']} "
                        f"specialists={round_record['specialist_tasks']}"
                    )
                if round_record.get("children"):
                    print(f"  children: {', '.join(round_record['children'])}")
                for question in round_record["questions"]:
                    print(
                        f"  {question['id']}  {question['priority']:<6}  "
                        f"{question['answer']:<10}  {question['text']}"
                    )
            for snapshot in value["snapshots"]:
                print(
                    f"snapshot {snapshot['id']}  {snapshot['round']}  "
                    f"{snapshot['baseline_kind']}  {snapshot['label']}"
                )
        return 0
    if args.action == "apply":
        if not args.file:
            raise ProjectError("synthesis apply 需要 --file JSON 记录文件")
        try:
            records = json.loads(Path(args.file).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ProjectError(f"无法读取 synthesis 记录：{exc}") from exc
        print(f"已追加 {apply_synthesis_records(project, records)} 条记录")
        return 0
    if args.action == "snapshot":
        if not args.id or not args.label or not args.round:
            raise ProjectError("synthesis snapshot 需要 --id、--label 和 --round")
        print(create_snapshot(
            project,
            args.id,
            args.label,
            args.round,
            baseline_kind=args.baseline,
        ))
        return 0
    if args.action == "alignment":
        if not args.round:
            raise ProjectError("synthesis alignment 需要 --round")
        print(render_alignment_record(project, args.round))
        return 0
    if args.action == "decision":
        if not args.round or not args.id or not args.decision or not args.rationale:
            raise ProjectError("synthesis decision 需要 --round、--id、--decision 和 --rationale")
        record = {
            "id": args.id,
            "type": "decision",
            "round": args.round,
            "actor": "principal",
            "decision": args.decision,
            "rationale": args.rationale,
            "materials": args.material or [],
        }
        if args.target_topic:
            record["target_topic"] = args.target_topic
        if args.target_title:
            record["target_title"] = args.target_title
        if args.resume_when:
            record["resume_when"] = args.resume_when
        apply_synthesis_records(project, record)
        print(f"已登记 {args.round} 的循环决定：{args.decision}")
        return 0
    if args.action == "build":
        outputs = build_synthesis_report(
            project,
            docx=args.docx,
            snapshot_id=args.snapshot,
        )
        for kind, path in outputs.items():
            print(f"{kind}: {path}")
        return 0
    raise ProjectError(f"未知 synthesis 操作：{args.action}")


def cmd_cycle(args) -> int:
    from .cycle import init_cycle, capture, apply_records, cycle_status, read_json, validate
    project = Path(args.project)
    if args.action == "init":
        print(init_cycle(project))
    elif args.action == "capture":
        if not args.file or not args.id or not args.label:
            raise ProjectError("capture 需要 --file 项目内路径、--id、--label")
        print(capture(project, args.file, args.id, args.label))
    elif args.action == "apply":
        if not args.file:
            raise ProjectError("apply 需要 --file JSON 记录文件")
        print(f"已追加 {apply_records(project, read_json(args.file))} 条记录")
    elif args.action == "lint":
        errors = validate(project, read_json(project / "research/cycle.json"))
        for error in errors:
            print("[ERROR] " + error)
        print(f"研究循环：{len(errors)} error")
        return 1 if errors else 0
    else:
        print(json.dumps(cycle_status(project), ensure_ascii=False, indent=2))
    return 0


def cmd_research_ir(args) -> int:
    from .research_ir import (
        build_research_ir,
        snapshot_research_ir,
        validate_research_ir,
        write_research_ir,
    )

    project = Path(args.project)
    if args.action == "build":
        data = build_research_ir(project, revision=args.revision)
        out = write_research_ir(project, data, output=args.output or None)
        counts = data["assertions"]
        print(
            f"已生成 Research IR：{out}"
            f"（claims {len(counts['claims'])} / facts {len(counts['facts'])}"
            f" / conflicts {len(counts['conflicts'])}）"
        )
        return 0
    if args.action == "validate":
        source = Path(args.file) if args.file else project / "analysis/research-ir" / f"{args.revision}.json"
        if not source.is_absolute():
            source = project / source
        if not source.is_file():
            print(f"[ERROR] Research IR 不存在：{source}", file=sys.stderr)
            return 2
        data = json.loads(source.read_text(encoding="utf-8"))
        errors = validate_research_ir(project, data, verify_sources=args.check_sources)
        for error in errors:
            print(f"[ERROR] {error}")
        print(f"Research IR：{len(errors)} error")
        return 1 if errors else 0
    artifact_id = snapshot_research_ir(
        project,
        revision=args.revision,
        artifact_id=args.id,
        label=args.label,
    )
    print(f"已冻结 Research IR：{artifact_id}")
    return 0


def cmd_report(args) -> int:
    from .reporting import (
        build_report_document,
        build_report_output,
        init_report,
        register_report_output,
        report_status,
        validate_report,
    )

    project = Path(args.project).resolve()
    if args.action == "init":
        if not args.id or not args.title:
            raise ProjectError("report init 需要 --id 和 --title")
        path = init_report(
            project,
            args.id,
            args.title,
            formats=args.format,
            from_source=args.from_source,
        )
        print(f"已初始化报告：{path}")
        return 0
    if args.action == "status":
        status = report_status(project)
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
        elif not status["reports"]:
            print("当前工作区没有正式报告")
        else:
            for report in status["reports"]:
                print(
                    f"{report['id']}  {report['status']:<8}  "
                    f"{report.get('title') or ''}  "
                    f"formats={','.join(report.get('formats', []))}"
                )
                for error in report.get("errors", []):
                    print(f"  [ERROR] {error}")
        return 0
    if not args.id:
        raise ProjectError(f"report {args.action} 需要 --id")
    if args.action == "validate":
        errors = validate_report(project, args.id)
        for error in errors:
            print(f"[ERROR] {error}")
        print(f"report {args.id}：{len(errors)} error")
        return 1 if errors else 0
    if args.action == "document":
        print(build_report_document(project, args.id))
        return 0
    if not args.format:
        raise ProjectError(f"report {args.action} 需要至少一个 --format")
    if args.action == "build":
        for output_format in args.format:
            outputs = build_report_output(project, args.id, output_format)
            for kind, value in outputs.items():
                display = (
                    value.get("object_path") or value.get("file_id")
                    if isinstance(value, dict)
                    else value
                )
                print(f"{output_format}.{kind}: {display}")
        return 0
    if args.action == "register":
        for output_format in args.format:
            output_id = register_report_output(
                project,
                args.id,
                output_format,
                preview=args.preview,
            )
            print(f"已登记输出：{output_id}")
        return 0
    raise ProjectError(f"未知 report 操作：{args.action}")


def cmd_output(args) -> int:
    from .output_registry import (
        apply_records,
        init_registry,
        load_registry,
        output_status,
        validate_registry,
    )

    project = Path(args.project)
    if args.action == "init":
        print(init_registry(project))
    elif args.action == "apply":
        if not args.file:
            raise ProjectError("output apply 需要 --file JSON 记录文件")
        source = Path(args.file)
        if not source.is_absolute():
            source = project / source
        if not source.is_file():
            raise ProjectError(f"输出记录文件不存在：{source}")
        value = json.loads(source.read_text(encoding="utf-8"))
        print(f"已追加 {apply_records(project, value)} 条输出记录")
    elif args.action == "lint":
        data = load_registry(project)
        errors = validate_registry(project, data)
        for error in errors:
            print(f"[ERROR] {error}")
        print(f"输出登记：{len(errors)} error")
        return 1 if errors else 0
    else:
        print(json.dumps(output_status(project), ensure_ascii=False, indent=2))
    return 0


def cmd_deck(args) -> int:
    from .deck import build_pptx, convert_legacy_deck, validate_deck
    from .preview import render_powerpoint, validate_preview

    project = Path(args.project).resolve()

    def local(value: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = project / path
        path = path.resolve()
        if not path.is_relative_to(project):
            raise ProjectError("Deck 文件必须位于项目目录")
        return path

    if args.action == "convert":
        if not all((args.content, args.layout, args.snapshot, args.plan_id, args.plan_out, args.layout_out)):
            raise ProjectError("deck convert 需要 --content/--layout/--snapshot/--plan-id/--plan-out/--layout-out")
        plan, layout = convert_legacy_deck(
            project,
            local(args.content),
            local(args.layout),
            snapshot=args.snapshot,
            plan_id=args.plan_id,
            title=args.title,
        )
        plan_path = local(args.plan_out)
        layout_path = local(args.layout_out)
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        layout_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已生成 DeckPlan：{plan_path}")
        print(f"已生成 RenderLayout：{layout_path}")
        return 0

    if args.action == "preview":
        if not args.pptx or not args.out_dir:
            raise ProjectError("deck preview 需要 --pptx 和 --out-dir")
        result = render_powerpoint(
            local(args.pptx),
            local(args.out_dir),
            width=args.width,
            height=args.height,
            contact_per_sheet=args.contact_per_sheet,
            contact_columns=args.contact_columns,
        )
        errors = validate_preview(local(args.out_dir), expected_slides=result["slides"])
        for error in errors:
            print(f"[ERROR] {error}")
        print(f"已生成 PowerPoint 预览：{local(args.out_dir)}（{result['slides']} 页，overflow {len(result['overflow'])}）")
        return 1 if errors else 0

    if not args.plan or not args.layout:
        raise ProjectError(f"deck {args.action} 需要 --plan 和 --layout")
    plan_path = local(args.plan)
    layout_path = local(args.layout)
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    layout = json.loads(layout_path.read_text(encoding="utf-8-sig"))
    if args.action == "validate":
        errors = validate_deck(plan, layout)
        for error in errors:
            print(f"[ERROR] {error}")
        print(f"Deck：{len(errors)} error")
        return 1 if errors else 0
    if not args.output:
        raise ProjectError("deck build 需要 --output")
    output = build_pptx(project, plan, layout, local(args.output))
    print(f"已生成原生 PPTX：{output}")
    return 0


def cmd_report_output(args, output_format: str) -> int:
    from .report_outputs import build_report, convert_legacy_report, inspect_report_output, validate_report_plan

    project = Path(args.project).resolve()

    def local(value: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = project / path
        path = path.resolve()
        if not path.is_relative_to(project):
            raise ProjectError("报告 Plan 与产物必须位于项目目录")
        return path

    if args.action == "convert":
        if not all((args.source, args.snapshot, args.plan_id, args.output)):
            raise ProjectError(
                f"{output_format} convert 需要 --source/--snapshot/--plan-id/--output"
            )
        plan = convert_legacy_report(
            project,
            local(args.source),
            snapshot=args.snapshot,
            plan_id=args.plan_id,
            output_format=output_format,
            title=args.title,
        )
        output = local(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已生成 {plan['schema']}：{output}")
        return 0

    if not args.plan:
        raise ProjectError(f"{output_format} {args.action} 需要 --plan")
    plan_path = local(args.plan)
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ProjectError(f"无法读取报告 Plan：{plan_path}: {exc}") from exc
    if not isinstance(plan, dict):
        raise ProjectError("报告 Plan 必须是 JSON 对象")
    errors = validate_report_plan(plan, output_format)
    if args.action == "validate":
        for error in errors:
            print(f"[ERROR] {error}")
        print(f"{plan.get('schema', 'report plan')}：{len(errors)} error")
        return 1 if errors else 0
    if errors:
        raise ProjectError("\n".join(errors))
    if not args.output:
        raise ProjectError(f"{output_format} build 需要 --output")
    output = build_report(project, plan, local(args.output))
    inspection = inspect_report_output(output)
    print(f"已生成报告产物：{output}")
    print(json.dumps(inspection, ensure_ascii=False))
    if inspection.get("self_contained") is False:
        return 1
    return 0


def cmd_render(args) -> int:
    project = Path(args.project)
    if args.action == "pptx":
        return _reject_deprecated("render pptx")
    if args.action == "build":
        try:
            document = build_document(project, Path(args.from_file) if args.from_file else None)
        except FileNotFoundError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        out = write_document(project, document)
        sections = len(document.get("sections", []))
        print(f"已生成文档模型：{out}（{sections} 节）")
        return 0
    if args.action == "html":
        if args.from_file:
            document = build_document(project, Path(args.from_file))
            write_document(project, document)
        try:
            out = render_html(project)
        except FileNotFoundError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        size = out.stat().st_size / 1024
        print(f"已生成自包含 HTML：{out}（{size:.0f} KB）")
        return 0
    if args.action == "docx":
        try:
            out = render_docx(project)
        except RenderDependencyError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        except FileNotFoundError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        size = out.stat().st_size / 1024
        print(f"已生成 Word：{out}（{size:.0f} KB）")
        return 0
    print(f"[ERROR] {args.action} 渲染尚未实现（P3）", file=sys.stderr)
    return 2


def _print_view_report(report: dict) -> None:
    """`sa view portal` 的人读摘要（stderr；stdout 留给单行 JSON）。"""

    command = report.get("command", "")
    if command == "view portal clean":
        if report.get("removed"):
            print(
                f"[view portal] 已清理 {report['portal_dir']}"
                f"（{report['files']} 个文件，{report['bytes']} B）",
                file=sys.stderr,
            )
        else:
            print(
                f"[view portal] 无需清理（{report.get('reason')}）：{report['portal_dir']}",
                file=sys.stderr,
            )
        return
    print(
        f"[view portal] {report.get('session_id')}：{report.get('page_count')} 页"
        f" → {report.get('portal_dir')}",
        file=sys.stderr,
    )
    if "asset_count" in report:
        print(
            f"[view portal] 对象 {report.get('asset_count')} 份 / 缺失 "
            f"{report.get('missing_count')} / 引用 {report.get('citation_count')}",
            file=sys.stderr,
        )
    if report.get("opened"):
        print(f"[view portal] 已请求打开：{report['opened']}", file=sys.stderr)
    for warning in report.get("warnings") or []:
        print(f"[view portal][WARN] {warning}", file=sys.stderr)


def _print_view_export_report(report: dict) -> None:
    """`sa view export` 的人读摘要（stderr；stdout 留给单行 JSON）。"""

    print(
        f"[view export] {report.get('session_id')}：{report.get('format')} 产物"
        f" {report.get('size')} B → {report.get('object_path')}",
        file=sys.stderr,
    )
    if report.get("out_path"):
        print(f"[view export] 副本：{report['out_path']}", file=sys.stderr)


def cmd_view(args) -> int:
    """`sa view portal build|open|clean|export <session>`：view 门户与产物导出。"""

    from . import portal as portal_mod
    from . import view_export
    from .entity.errors import SessionError as EntitySessionError

    view_command = getattr(args, "view_command", None)
    action = getattr(args, "portal_action", None)
    target = getattr(args, "session", None)
    if not target:
        raise ProjectError("view 需要 <session>（目录或 session_id）")
    if view_command == "export":
        try:
            report = view_export.export_view_svg(
                target,
                out=getattr(args, "out", None),
                fmt=getattr(args, "format", view_export.EXPORT_FORMAT),
            )
        except (RefError, EntitySessionError) as exc:
            raise ProjectError(str(exc)) from exc
        if not getattr(args, "json", False):
            _print_view_export_report(report)
        _emit(report)
        return 0
    try:
        if action == "build":
            report = portal_mod.build_portal(
                target,
                strict=bool(getattr(args, "strict", False)),
                verify_citations=bool(getattr(args, "verify_citations", False)),
            )
        elif action == "open":
            report = portal_mod.open_portal(
                target,
                strict=bool(getattr(args, "strict", False)),
                verify_citations=bool(getattr(args, "verify_citations", False)),
            )
        elif action == "clean":
            report = portal_mod.clean_portal(target)
        else:
            raise ProjectError(f"未知 view portal 操作：{action!r}")
    except (RefError, EntitySessionError) as exc:
        raise ProjectError(str(exc)) from exc
    if not getattr(args, "json", False):
        _print_view_report(report)
    _emit(report)
    if (
        action in ("build", "open")
        and bool(getattr(args, "strict", False))
        and report.get("warnings")
    ):
        return 1
    return 0


# ---------------------------------------------------------------------------
# sa app（A2b：运行态 + CLI；build / publish 属 A3）
# ---------------------------------------------------------------------------

#: 退出码：0 成功 / 1 执行失败（含安全拒绝）/ 2 契约非法或非 app session / 3 信任门或单实例
APP_EXIT_EXEC = 1
APP_EXIT_REFUSED = 2
APP_EXIT_TRUST = 3


def _app_load_contract(root: Path):
    """读契约：返回 `(contract | None, errors)`（错误聚合，不抛）。"""

    from .app import contract as app_contract

    try:
        return app_contract.load_contract(root), []
    except app_contract.AppContractError as exc:
        return None, list(exc.errors)


def _app_project_root(session) -> Path:
    """摘要用的项目根：有 project_ref 用它，否则退化为 session 根本身。"""

    project_ref = getattr(session, "project_ref", None)
    if project_ref is not None:
        return Path(project_ref.root)
    return Path(session.root)


def _app_trust_info(session, contract):
    """`(trust 摘要信息, digest)`——不写盘、不执行。"""

    from .app import trust as app_trust

    digest, files = app_trust.src_digest(session, _app_project_root(session))
    record = app_trust.read_trust(session, contract.app_id)
    confirmed = bool(record) and record.get("digest") == digest
    info = {
        "digest": digest,
        "confirmed": confirmed,
        "stale": bool(record) and not confirmed,
        "confirmed_at": record.get("confirmed_at") if record else None,
        "files": len(files),
    }
    return info, digest


def _app_trust_check(session, contract):
    """信任门判定（**不写盘**）：返回 `(reason | None, info)`。

    reason 取值：`None`（已确认）/ `trust_missing`（从未确认）/ `trust_changed`
    （摘要已变化）。`--allow-exec` 的 `confirm()` 由调用方在**所有拒绝分支之后**
    执行——拒绝路径不得写 trust（A2b 初审 P2-1）。
    """

    info, _digest = _app_trust_info(session, contract)
    if info["confirmed"]:
        return None, info
    return ("trust_changed" if info["stale"] else "trust_missing"), info


def _app_confirm(session, contract, info: dict) -> dict:
    """记录当前摘要（仅在信任门放行后调用）。"""

    from .app import trust as app_trust

    record = app_trust.confirm(session, contract.app_id, info["digest"])
    return {
        **info,
        "confirmed": True,
        "stale": False,
        "confirmed_at": record["confirmed_at"],
    }


def _app_trust_message(command: str, contract, reason: str, info: dict) -> str:
    state = "代码摘要已变化" if reason == "trust_changed" else "首次运行未确认"
    return (
        f"[REFUSED] {command}：{reason}，{contract.app_id} {state}"
        f"（digest={str(info.get('digest'))[:12]}…）；执行 __src__ 代码需显式 --allow-exec"
    )


def _app_refuse(report: dict, *, human: str, json_mode: bool, stdout_json: bool) -> None:
    """拒绝回执：`--json` 时也保证单行 JSON（`run` 走 stderr，其余走 stdout）。"""

    if stdout_json:
        _emit(report)
        print(human, file=sys.stderr)
        return
    if json_mode:
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
    else:
        print(human, file=sys.stderr)


def _app_instance_check(
    session,
    app_id: str,
    *,
    force: bool,
    command: str,
    json_mode: bool,
    stdout_json: bool,
):
    """单实例**只读**检查（`run` / `start` 同口径）。

    活实例 → 拒绝（`instance_running`）；陈旧 runtime（pid 不存活）→ 需 `--force`
    接管（`stale_runtime`）。**不放行时零写盘**：`--force` 的清记录动作由调用方在
    信任门也通过之后执行（复审 P3-4）。返回 `(退出码 | None, state)`。
    """

    from .app import runtime as app_runtime

    state = app_runtime.instance_state(session, app_id)
    base = {
        "status": "refused",
        "command": command,
        "session_id": getattr(session, "session_id", None),
        "app_id": app_id,
    }
    instance = {
        key: state[key] for key in ("running", "pid", "alive", "port", "stale_runtime")
    }
    if state["running"]:
        _app_refuse(
            {**base, "reason": "instance_running", "instance": instance},
            human=(
                f"[REFUSED] {command}：已有活实例 pid={state['pid']} port={state['port']}"
                "（单实例；先 `sa app stop`）"
            ),
            json_mode=json_mode,
            stdout_json=stdout_json,
        )
        return APP_EXIT_TRUST, state
    if state["stale_runtime"] and not force:
        _app_refuse(
            {**base, "reason": "stale_runtime", "instance": instance},
            human=(
                f"[REFUSED] {command}：runtime.json 陈旧（pid={state['pid']} 不存活）；"
                "接管需 --force"
            ),
            json_mode=json_mode,
            stdout_json=stdout_json,
        )
        return APP_EXIT_TRUST, state
    return None, state


def _app_cache_guard(
    session,
    app_id: str,
    *,
    command: str,
    json_mode: bool,
    stdout_json: bool,
):
    """共享写面守卫：`__cache__` / `__cache__/<app_id>` 不得是重解析点。

    必须在**任何写盘（含 trust.json）之前**执行（P3-1）：否则 `__cache__` 是
    junction 时，`_app_confirm` 会把 trust.json 写穿到缓存外。返回退出码或 `None`。
    """

    from .app import runtime as app_runtime

    cache = app_runtime.cache_dir(session, app_id)
    for candidate in (cache.parent, cache):
        link_like = candidate.exists() or candidate.is_symlink()
        if not (link_like and app_runtime.is_reparse_link(candidate)):
            continue
        _app_refuse(
            {
                "status": "refused",
                "command": command,
                "session_id": getattr(session, "session_id", None),
                "app_id": app_id,
                "reason": "reparse_point",
                "cache": str(candidate),
            },
            human=(
                f"[REFUSED] {command}：缓存路径是重解析点（symlink/junction）：{candidate}"
            ),
            json_mode=json_mode,
            stdout_json=stdout_json,
        )
        return APP_EXIT_EXEC
    return None


def _app_report_errors(command: str, errors: list) -> None:
    print(f"[ERROR] {command}：app 契约非法（{len(errors)} 条）", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)


def _app_stat_tree(root: Path) -> tuple[int, int]:
    count = 0
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_symlink():
                continue
            if path.is_file():
                count += 1
                total += path.stat().st_size
        except OSError:
            continue
    return count, total


def _app_print_report(report: dict) -> None:
    """人读摘要（stderr；stdout 只留单行 JSON）。"""

    tag = f"[sa {report.get('command', 'app')}]"
    status = report.get("status", "")
    if report.get("command") == "app status":
        contract = report["contract"]
        instance = report["instance"]
        trust = report["trust"]
        build = report["build"]
        cache = report["cache"]
        contract_text = "ok" if contract["ok"] else f"invalid（{len(contract['errors'])} 条错误）"
        if instance["running"]:
            instance_text = (
                f"running pid={instance['pid']} port={instance['port']} "
                f"host={instance['host']}"
            )
        elif instance["stale_runtime"]:
            instance_text = f"stopped（陈旧 runtime.json pid={instance['pid']}）"
        else:
            instance_text = "stopped"
        trust_text = (
            "confirmed" if trust["confirmed"] else ("stale" if trust["stale"] else "未确认")
        )
        artifact_ok = sum(1 for item in build["artifacts"] if item["exists"])
        print(
            f"{tag} {report['app_id']}：契约 {contract_text}；实例 {instance_text}；"
            f"信任 {trust_text}；构建产物 {artifact_ok}/{len(build['artifacts'])}；"
            f"缓存 {cache['files']} 文件 {cache['bytes']} B",
            file=sys.stderr,
        )
        return
    if report.get("command") == "app run":
        print(f"{tag} {report['app_id']} 退出码 {report['exit_code']}", file=sys.stderr)
        return
    if report.get("command") == "app start":
        print(
            f"{tag} {report['app_id']} 已后台启动 pid={report.get('pid')} "
            f"port={report.get('port')}；运行态 {report.get('runtime')}",
            file=sys.stderr,
        )
        return
    if report.get("command") == "app stop":
        if report.get("stopped"):
            print(f"{tag} {report['app_id']} 已停止（{report.get('reason')}）", file=sys.stderr)
        elif report.get("reason") == "not_running":
            if report.get("stale_runtime_cleared"):
                print(
                    f"{tag} {report['app_id']} 无运行实例（已清理陈旧记录）", file=sys.stderr
                )
            else:
                print(f"{tag} {report['app_id']} 无运行实例", file=sys.stderr)
        else:
            print(
                f"{tag} {report['app_id']} 停止失败（{report.get('reason')}）", file=sys.stderr
            )
        return
    if report.get("command") == "app launcher":
        print(
            f"{tag} {report['app_id']} 启动器已生成：{report.get('cmd')} / {report.get('sh')}",
            file=sys.stderr,
        )
        return
    if report.get("command") == "app build":
        ok = sum(1 for item in report["artifacts"] if item["exists"])
        print(
            f"{tag} {report['app_id']} 构建 {report['status']}：退出码 "
            f"{report.get('exit_code')}，用时 {report['duration_ms']} ms，"
            f"产物 {ok}/{len(report['artifacts'])}，缓存 {report['cache_dir']}",
            file=sys.stderr,
        )
        for error in report.get("errors") or []:
            print(f"  - {error}", file=sys.stderr)
        return
    if report.get("command") == "app publish":
        failed = report.get("failed") or []
        if report.get("dry_run"):
            print(
                f"{tag} {report['app_id']} 预演（dry-run）：将发布 "
                f"{len(report['published'])} 项、跳过 {len(report['skipped'])} 项、"
                f"失败 {len(failed)} 项；未写盘",
                file=sys.stderr,
            )
        else:
            print(
                f"{tag} {report['app_id']} 发布 {report['status']}：已发布 "
                f"{len(report['published'])} 项、跳过 {len(report['skipped'])} 项、"
                f"失败 {len(failed)} 项；manifest {report['manifest_path']}",
                file=sys.stderr,
            )
        for item in failed:
            print(f"  - {item['artifact']}：{item['reason']}", file=sys.stderr)
        return
    if report.get("command") == "app clean-cache":
        if report.get("removed"):
            print(
                f"{tag} 已删除 {report.get('cache')}（{report.get('files')} 文件 "
                f"{report.get('bytes')} B）",
                file=sys.stderr,
            )
        else:
            print(f"{tag} 缓存不存在：{report.get('cache')}", file=sys.stderr)
        return
    print(f"{tag} {report.get('status', status)}", file=sys.stderr)


def cmd_app(args) -> int:
    """`sa app run|start|stop|status|launcher|clean-cache|build|publish <session>`。

    信任门（用户裁定 6.1）：`run` / `start` / `build` / `publish` 执行 `__src__` 代码，
    首次或摘要变化时**必须显式** `--allow-exec`（不自动加；`publish --dry-run` 不执行
    代码、不写盘，豁免信任门）；`status` / `launcher` / `clean-cache` 不执行代码，
    不过信任门。缓存重解析点守卫先于 trust 写盘。`build` 只写
    `__cache__/<app_id>/`；`publish` 是唯一会写 session `__files__/` 的入口
    （且只经 `managed_write`）。
    """

    import shutil

    from . import refs as refs_mod
    from .app import launcher as app_launcher
    from .app import runner as app_runner
    from .app import runtime as app_runtime

    action = getattr(args, "app_action", None)
    json_mode = bool(getattr(args, "json", False))
    target = getattr(args, "session", None)
    if not target:
        print("[ERROR] app 需要 <session>（目录或 session_id）", file=sys.stderr)
        return APP_EXIT_REFUSED
    try:
        session = refs_mod.resolve_session(target, start=Path.cwd())
        card = refs_mod.read_session_card(Path(session.root))
    except RefError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return APP_EXIT_REFUSED
    if "app" not in (card.get("features") or []):
        print(
            f"[ERROR] 非 app session（卡 features 不含 'app'）：{session.root}",
            file=sys.stderr,
        )
        return APP_EXIT_REFUSED
    session_id = card["session_id"]
    root = Path(session.root)

    if action == "run":
        contract, errors = _app_load_contract(root)
        if contract is None:
            if not json_mode:
                _app_report_errors("app run", errors)
            _app_refuse(
                {
                    "status": "refused",
                    "command": "app run",
                    "session_id": session_id,
                    "app_id": session_id,
                    "reason": "contract_invalid",
                    "errors": list(errors),
                },
                human=f"[REFUSED] app run：contract_invalid，app 契约非法（{len(errors)} 条）",
                json_mode=json_mode,
                stdout_json=False,
            )
            return APP_EXIT_REFUSED
        # 实例检查（只读）先于信任门：两种拒绝都不得写盘（复审 P3-4）。
        gate_code, state = _app_instance_check(
            session,
            contract.app_id,
            force=bool(getattr(args, "force", False)),
            command="app run",
            json_mode=json_mode,
            stdout_json=False,
        )
        if gate_code is not None:
            return gate_code
        cache_code = _app_cache_guard(
            session,
            contract.app_id,
            command="app run",
            json_mode=json_mode,
            stdout_json=False,
        )
        if cache_code is not None:
            return cache_code
        trust_reason, trust_info = _app_trust_check(session, contract)
        if trust_reason is not None:
            allow_exec = bool(getattr(args, "allow_exec", False))
            if not allow_exec:
                _app_refuse(
                    {
                        "status": "refused",
                        "command": "app run",
                        "session_id": session_id,
                        "app_id": contract.app_id,
                        "reason": trust_reason,
                        "trust": trust_info,
                    },
                    human=_app_trust_message("app run", contract, trust_reason, trust_info),
                    json_mode=json_mode,
                    stdout_json=False,
                )
                return APP_EXIT_TRUST
            trust_info = _app_confirm(session, contract, trust_info)
        if state["stale_runtime"]:
            # 检查全过才清陈旧记录（`--force` 不可提前落盘）。
            app_runtime.clear_runtime(session, contract.app_id)
        try:
            exit_code = app_runner.run_foreground(
                contract,
                session,
                token=app_runtime.new_token(),
                port=getattr(args, "port", None),
            )
        except app_runner.AppRunError as exc:
            print(f"[ERROR] app run：{exc}", file=sys.stderr)
            return APP_EXIT_EXEC
        report = {
            "status": "ok" if exit_code == 0 else "fail",
            "command": "app run",
            "session_id": session_id,
            "app_id": contract.app_id,
            "exit_code": exit_code,
            "port": getattr(args, "port", None),
            "trust": trust_info,
        }
        # run 的 stdout 属于 app，回执只走 stderr（--json 时也是单行 JSON）。
        if json_mode:
            print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        else:
            _app_print_report(report)
        return exit_code

    if action == "start":
        contract, errors = _app_load_contract(root)
        if contract is None:
            if not json_mode:
                _app_report_errors("app start", errors)
            _app_refuse(
                {
                    "status": "refused",
                    "command": "app start",
                    "session_id": session_id,
                    "app_id": session_id,
                    "reason": "contract_invalid",
                    "errors": list(errors),
                },
                human=f"[REFUSED] app start：contract_invalid，app 契约非法（{len(errors)} 条）",
                json_mode=json_mode,
                stdout_json=True,
            )
            return APP_EXIT_REFUSED
        gate_code, state = _app_instance_check(
            session,
            contract.app_id,
            force=bool(getattr(args, "force", False)),
            command="app start",
            json_mode=json_mode,
            stdout_json=True,
        )
        if gate_code is not None:
            return gate_code
        cache_code = _app_cache_guard(
            session,
            contract.app_id,
            command="app start",
            json_mode=json_mode,
            stdout_json=True,
        )
        if cache_code is not None:
            return cache_code
        trust_reason, trust_info = _app_trust_check(session, contract)
        if trust_reason is not None:
            allow_exec = bool(getattr(args, "allow_exec", False))
            if not allow_exec:
                _app_refuse(
                    {
                        "status": "refused",
                        "command": "app start",
                        "session_id": session_id,
                        "app_id": contract.app_id,
                        "reason": trust_reason,
                        "trust": trust_info,
                    },
                    human=_app_trust_message("app start", contract, trust_reason, trust_info),
                    json_mode=json_mode,
                    stdout_json=True,
                )
                return APP_EXIT_TRUST
            trust_info = _app_confirm(session, contract, trust_info)
        if state["stale_runtime"]:
            app_runtime.clear_runtime(session, contract.app_id)
        try:
            record = app_runner.spawn_background(
                contract,
                session,
                token=app_runtime.new_token(),
                port=getattr(args, "port", None),
            )
        except app_runner.AppRunError as exc:
            print(f"[ERROR] app start：{exc}", file=sys.stderr)
            return APP_EXIT_EXEC
        cache = app_runtime.cache_dir(session, contract.app_id)
        report = {
            "status": "started",
            "command": "app start",
            "session_id": session_id,
            "app_id": contract.app_id,
            "pid": record.pid,
            "port": record.port,
            "host": record.host,
            "token": record.token,
            "started_at": record.started_at,
            "runtime": str(app_runtime.runtime_path(session, contract.app_id)),
            "log": str(cache / app_runtime.RUN_LOG_NAME),
            "trust": trust_info,
        }
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0

    if action == "stop":
        record = app_runtime.read_runtime(session, session_id)
        if record is None:
            report = {
                "status": "ok",
                "command": "app stop",
                "session_id": session_id,
                "app_id": session_id,
                "stopped": False,
                "reason": "not_running",
                "stale_runtime_cleared": False,
            }
            _emit(report)
            if not json_mode:
                _app_print_report(report)
            return 0
        timeout = float(getattr(args, "timeout", 5.0))
        method = app_runner.terminate(record.pid, timeout=timeout)
        alive = app_runtime.pid_alive(record.pid)
        if not alive:
            app_runtime.clear_runtime(session, session_id)
        # CLI 边界词表统一 snake_case（runner 返回 `not-running`）。
        reason = "not_running" if method == "not-running" else method
        # `not_running`：进入时进程已不在（陈旧记录）——不算「本次停止」，只清记录。
        stale_cleared = method == "not-running"
        stopped = (not alive) and not stale_cleared
        report = {
            "status": "ok" if (not alive) else "fail",
            "command": "app stop",
            "session_id": session_id,
            "app_id": session_id,
            "stopped": stopped,
            "reason": reason,
            "stale_runtime_cleared": stale_cleared,
            "pid": record.pid,
            "port": record.port,
            "instance": {
                "running": alive,
                "pid": record.pid,
                "alive": alive,
                "port": record.port,
                "stale_runtime": False,
            },
        }
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0 if not alive else APP_EXIT_EXEC

    if action == "build":
        from .app import build as app_build

        contract, errors = _app_load_contract(root)
        if contract is None:
            if not json_mode:
                _app_report_errors("app build", errors)
            _app_refuse(
                {
                    "status": "refused",
                    "command": "app build",
                    "session_id": session_id,
                    "app_id": session_id,
                    "reason": "contract_invalid",
                    "errors": list(errors),
                },
                human=(
                    f"[REFUSED] app build：contract_invalid，app 契约非法（{len(errors)} 条）"
                ),
                json_mode=json_mode,
                stdout_json=True,
            )
            return APP_EXIT_REFUSED
        if not contract.has_build:
            _app_refuse(
                {
                    "status": "refused",
                    "command": "app build",
                    "session_id": session_id,
                    "app_id": contract.app_id,
                    "reason": "capability_missing",
                    "capabilities": list(contract.capabilities),
                },
                human=(
                    f"[REFUSED] app build：{contract.app_id} 未声明 build capability"
                    "（capabilities 不含 build）"
                ),
                json_mode=json_mode,
                stdout_json=True,
            )
            return APP_EXIT_REFUSED
        cache_code = _app_cache_guard(
            session,
            contract.app_id,
            command="app build",
            json_mode=json_mode,
            stdout_json=True,
        )
        if cache_code is not None:
            return cache_code
        trust_reason, trust_info = _app_trust_check(session, contract)
        if trust_reason is not None:
            allow_exec = bool(getattr(args, "allow_exec", False))
            if not allow_exec:
                _app_refuse(
                    {
                        "status": "refused",
                        "command": "app build",
                        "session_id": session_id,
                        "app_id": contract.app_id,
                        "reason": trust_reason,
                        "trust": trust_info,
                    },
                    human=_app_trust_message("app build", contract, trust_reason, trust_info),
                    json_mode=json_mode,
                    stdout_json=True,
                )
                return APP_EXIT_TRUST
            trust_info = _app_confirm(session, contract, trust_info)
        try:
            report = app_build.run_build(
                contract,
                session,
                clean=bool(getattr(args, "clean", False)),
                stdout=sys.stderr,
                stderr=sys.stderr,
            )
        except app_build.AppBuildError as exc:
            print(f"[ERROR] app build：{exc}", file=sys.stderr)
            return APP_EXIT_EXEC
        report.update(
            {"command": "app build", "session_id": session_id, "trust": trust_info}
        )
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0 if report["status"] == "ok" else APP_EXIT_EXEC

    if action == "publish":
        from .app import publish as app_publish

        contract, errors = _app_load_contract(root)
        if contract is None:
            if not json_mode:
                _app_report_errors("app publish", errors)
            _app_refuse(
                {
                    "status": "refused",
                    "command": "app publish",
                    "session_id": session_id,
                    "app_id": session_id,
                    "reason": "contract_invalid",
                    "errors": list(errors),
                },
                human=(
                    f"[REFUSED] app publish：contract_invalid，app 契约非法"
                    f"（{len(errors)} 条）"
                ),
                json_mode=json_mode,
                stdout_json=True,
            )
            return APP_EXIT_REFUSED
        if not contract.has_publish:
            _app_refuse(
                {
                    "status": "refused",
                    "command": "app publish",
                    "session_id": session_id,
                    "app_id": contract.app_id,
                    "reason": "capability_missing",
                    "capabilities": list(contract.capabilities),
                },
                human=(
                    f"[REFUSED] app publish：{contract.app_id} 未声明 publish capability"
                    "（capabilities 不含 publish）"
                ),
                json_mode=json_mode,
                stdout_json=True,
            )
            return APP_EXIT_REFUSED
        cache_code = _app_cache_guard(
            session,
            contract.app_id,
            command="app publish",
            json_mode=json_mode,
            stdout_json=True,
        )
        if cache_code is not None:
            return cache_code
        dry_run = bool(getattr(args, "dry_run", False))
        trust_reason, trust_info = _app_trust_check(session, contract)
        # P3-2：--dry-run 不执行代码、不写盘 → 豁免信任门（也不写 trust.json）。
        if trust_reason is not None and not dry_run:
            allow_exec = bool(getattr(args, "allow_exec", False))
            if not allow_exec:
                _app_refuse(
                    {
                        "status": "refused",
                        "command": "app publish",
                        "session_id": session_id,
                        "app_id": contract.app_id,
                        "reason": trust_reason,
                        "trust": trust_info,
                    },
                    human=_app_trust_message(
                        "app publish", contract, trust_reason, trust_info
                    ),
                    json_mode=json_mode,
                    stdout_json=True,
                )
                return APP_EXIT_TRUST
            trust_info = _app_confirm(session, contract, trust_info)
        try:
            report = app_publish.run_publish(
                contract, session, dry_run=dry_run
            )
        except app_publish.AppPublishError as exc:
            print(f"[ERROR] app publish：{exc}", file=sys.stderr)
            return APP_EXIT_EXEC
        report.update(
            {"command": "app publish", "session_id": session_id, "trust": trust_info}
        )
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0 if report["status"] in ("ok", "dry_run") else APP_EXIT_EXEC

    if action == "launcher":
        contract, errors = _app_load_contract(root)
        if contract is None:
            _app_report_errors("app launcher", errors)
            return APP_EXIT_REFUSED
        try:
            report = app_launcher.write_launcher(contract, session)
        except app_launcher.AppLauncherError as exc:
            print(f"[ERROR] app launcher：{exc}", file=sys.stderr)
            return APP_EXIT_EXEC
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0

    if action == "clean-cache":
        state = app_runtime.instance_state(session, session_id)
        if state["running"]:
            report = {
                "status": "refused",
                "command": "app clean-cache",
                "session_id": session_id,
                "app_id": session_id,
                "reason": "instance_running",
                "instance": {
                    key: state[key]
                    for key in ("running", "pid", "alive", "port", "stale_runtime")
                },
            }
            _emit(report)
            print(
                f"[REFUSED] app clean-cache：实例仍在运行（pid={state['pid']}）；先 `sa app stop`",
                file=sys.stderr,
            )
            return APP_EXIT_TRUST
        cache = app_runtime.cache_dir(session, session_id)
        if app_launcher.is_reparse_link(cache.parent) or app_launcher.is_reparse_link(cache):
            report = {
                "status": "refused",
                "command": "app clean-cache",
                "session_id": session_id,
                "app_id": session_id,
                "reason": "reparse_point",
                "cache": str(cache),
            }
            _emit(report)
            print(
                f"[REFUSED] app clean-cache：缓存路径是重解析点（symlink/junction）：{cache}",
                file=sys.stderr,
            )
            return APP_EXIT_EXEC
        if not cache.exists():
            report = {
                "status": "ok",
                "command": "app clean-cache",
                "session_id": session_id,
                "app_id": session_id,
                "removed": False,
                "reason": "not_found",
                "cache": str(cache),
                "files": 0,
                "bytes": 0,
            }
            _emit(report)
            if not json_mode:
                _app_print_report(report)
            return 0
        files, total = _app_stat_tree(cache)
        try:
            shutil.rmtree(cache)
        except OSError as exc:
            print(f"[ERROR] app clean-cache：删除失败 {cache}（{exc}）", file=sys.stderr)
            return APP_EXIT_EXEC
        report = {
            "status": "ok",
            "command": "app clean-cache",
            "session_id": session_id,
            "app_id": session_id,
            "removed": True,
            "reason": "removed",
            "cache": str(cache),
            "files": files,
            "bytes": total,
        }
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0

    if action == "status":
        contract, errors = _app_load_contract(root)
        app_id = contract.app_id if contract is not None else session_id
        if contract is not None:
            trust_info, _digest = _app_trust_info(session, contract)
        else:
            trust_info = {
                "digest": None,
                "confirmed": False,
                "stale": False,
                "confirmed_at": None,
                "files": None,
            }
        state = app_runtime.instance_state(session, app_id)
        cache = app_runtime.cache_dir(session, app_id)
        files, total = _app_stat_tree(cache)
        artifacts = []
        if contract is not None:
            for artifact in contract.artifacts:
                target_path = cache / artifact.path
                try:
                    exists = target_path.is_file()
                    size = target_path.stat().st_size if exists else 0
                except OSError:
                    exists, size = False, 0
                artifacts.append(
                    {
                        "path": artifact.path,
                        "publish": artifact.publish,
                        "exists": exists,
                        "bytes": size,
                    }
                )
        report = {
            "status": "ok" if contract is not None else "invalid",
            "command": "app status",
            "session_id": session_id,
            "app_id": app_id,
            "contract": {
                "ok": contract is not None,
                "errors": errors,
                "capabilities": list(contract.capabilities) if contract else [],
                "entry": (
                    {
                        "kind": contract.entry.kind,
                        "command": list(contract.entry.command),
                        "cwd": contract.entry.cwd,
                    }
                    if contract
                    else None
                ),
            },
            "trust": trust_info,
            "instance": {
                key: state[key]
                for key in (
                    "running",
                    "pid",
                    "alive",
                    "port",
                    "stale_runtime",
                    "started_at",
                    "host",
                )
            },
            "build": {
                "exists": cache.is_dir(),
                "dir": str(cache),
                "artifacts": artifacts,
            },
            "cache": {"dir": str(cache), "files": files, "bytes": total},
        }
        _emit(report)
        if not json_mode:
            _app_print_report(report)
        return 0 if contract is not None else APP_EXIT_REFUSED

    print(f"[ERROR] 未知 app 操作：{action!r}", file=sys.stderr)
    return APP_EXIT_REFUSED


def _check(results: list, name: str, condition: bool, detail="") -> None:
    results.append((name, condition))
    mark = "PASS" if condition else "FAIL"
    suffix = "" if condition else f"  :: {detail}"
    print(f"[{mark}] {name}{suffix}")


def cmd_selftest(args) -> int:
    results: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = new_project("demo", "示例项目", root=root, git=False)
        clean = lint_project(project)
        _check(results, "脚手架产出通过 lint", clean.ok, clean.errors)
        _check(
            results,
            "非空目录不生成 .gitkeep",
            not (project / "_dev" / ".gitkeep").exists()
            and not (project / "search" / ".gitkeep").exists(),
        )
        _check(
            results,
            "空目录生成 .gitkeep",
            (project / "analysis" / "notes" / ".gitkeep").exists(),
        )
        _check(
            results,
            "呈现层工作区已生成",
            (project / "report" / "document.json").exists()
            and (project / "report" / "README.md").exists(),
        )
        release = project / "publish" / "v1.0"
        release.mkdir(parents=True)
        (release / "manifest.json").write_text(
            json.dumps({"version": "v1.0"}), encoding="utf-8"
        )
        (release / "README.md").write_text("packed output\n", encoding="utf-8")
        archive = pack_release(project, "v1.0")
        _check(
            results,
            "版本目录显式打包到 packed",
            archive == project / "publish" / "packed" / f"{project.name}-v1.0.zip"
            and archive.is_file(),
        )
        synthesis = new_project(
            "synthesis-demo",
            "示例总结",
            root=root,
            git=False,
            workflow="cycle",
            workspace_type="synthesis",
        )
        order = create_work_order(synthesis, "整理当前工作", "形成可追溯的工作汇总")
        synthesis_lint = lint_project(synthesis)
        _check(
            results,
            "总结型工作区与本地工单",
            (synthesis / "synthesis/ledger.json").is_file()
            and (synthesis / "work-model").is_dir()
            and order.is_file()
            and synthesis_lint.ok,
            synthesis_lint.errors,
        )
        synthesis_source = root / "synthesis-narration.md"
        synthesis_source.write_text("正在整理工作总结。\n", encoding="utf-8")
        _, material = add_provided_input(
            synthesis,
            synthesis_source,
            role="work_record",
            authority="first_person",
            verification="self_reported",
        )
        synthesis_model_path = synthesis / "work-model/model.json"
        synthesis_model = json.loads(synthesis_model_path.read_text(encoding="utf-8"))
        synthesis_model["items"] = [{
            "id": "w-0001",
            "title": "工作总结",
            "goal": "完成复盘",
            "status": "active",
            "progress": [],
            "outcomes": [],
            "blockers": [],
            "next_steps": [],
            "materials": [material["id"]],
        }]
        synthesis_model_path.write_text(
            json.dumps(synthesis_model, ensure_ascii=False),
            encoding="utf-8",
        )
        apply_synthesis_records(synthesis, [
            {"id": "r-0001", "type": "round", "goal": "理解当前工作"},
            {
                "id": "s-0001", "type": "review", "round": "r-0001",
                "summary": "正在整理工作总结。", "changes": ["w-0001"],
                "gaps": [], "materials": [material["id"]],
            },
            {
                "id": "g-0001", "type": "alignment", "round": "r-0001",
                "summary": "用户确认当前理解。", "confirmed": ["正在整理工作总结"],
                "disputed": [], "unknown": [], "next_steps": [],
            },
        ])
        synthesis_snapshot = create_snapshot(
            synthesis,
            "snap-0001",
            "示例快照",
            "r-0001",
        )
        _check(
            results,
            "复盘对齐与快照冻结",
            synthesis_snapshot.is_file()
            and synthesis_status(synthesis)["rounds"][0]["status"] == "closed",
        )
        demo_program = init_program(root / "program-demo", "prog-demo", "示例 Program")
        program_errors, _ = check_program(demo_program)
        _check(
            results,
            "Program 薄索引初始化",
            program_status(demo_program)["distribution"] == "local"
            and not program_errors,
            program_errors,
        )
        html_path = render_html(project)
        html_text = html_path.read_text(encoding="utf-8")
        _check(
            results,
            "HTML 渲染最小文档",
            html_path.exists() and "<html" in html_text and "决策支持材料" in html_text,
        )
        docx_ok = True
        if DOCX_AVAILABLE:
            docx_path = render_docx(project)
            docx_ok = docx_path.exists() and docx_path.stat().st_size > 1000
        _check(results, "DOCX 渲染最小文档", docx_ok)

        add_source(
            project,
            title="示例来源",
            tool="manual",
            locator="https://example.com/data",
            publisher="示例机构",
            grade="E1",
            query="示例",
            source_type="web",
        )
        with_source = lint_project(project)
        _check(results, "含来源项目通过 lint", with_source.ok, with_source.errors)

        batch = [
            {
                "title": "批量来源 A",
                "tool": "manual",
                "locator": "https://example.com/a",
                "publisher": "示例机构",
                "grade": "E2",
                "type": "web",
                "slug": "batch-a",
                "extracted": "# s-0002 · 批量来源 A\n\n关键摘录：A。\n",
            },
            {
                "title": "批量来源 B",
                "tool": "manual",
                "locator": "https://example.com/b",
                "publisher": "示例机构",
                "grade": "E3",
                "type": "web",
                "slug": "batch-b",
            },
        ]
        created = add_sources_batch(project, batch)
        batch_ok = len(created) == 2 and all(path.exists() for path in created)
        extracted_written = (
            (created[0] / "extracted.md").read_text(encoding="utf-8").startswith("# s-0002")
        )
        _check(results, "批量建来源成功", batch_ok)
        _check(results, "批量写入 extracted.md", extracted_written)
        _check(results, "批量来源项目通过 lint", lint_project(project).ok)

        meta_file = next((project / "search").glob("s-*/meta.json"))
        original = json.loads(meta_file.read_text(encoding="utf-8"))
        broken = dict(original)
        broken.pop("publisher")
        meta_file.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
        missing = lint_project(project)
        _check(results, "缺 meta 必填字段被检出", not missing.ok, missing.errors)
        meta_file.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")

        claims_file = project / "analysis" / "findings" / "claims.json"
        claims_file.write_text(
            json.dumps(
                {"claims": [{
                    "id": "c-0001",
                    "statement": "测试结论",
                    "confidence": "high",
                    "evidence": ["s-9999"],
                    "counter_evidence": [],
                    "scope": "测试",
                    "as_of": "2026-01-01",
                    "status": "active",
                }]},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        dangling = lint_project(project)
        _check(results, "悬空证据引用被检出", not dangling.ok, dangling.errors)
        claims_file.write_text('{"claims": []}\n', encoding="utf-8")

        duplicate = project / "search" / "s-0002-duplicate"
        duplicate.mkdir()
        (duplicate / "meta.json").write_text(
            json.dumps({**original, "id": "s-0001"}, ensure_ascii=False),
            encoding="utf-8",
        )
        duplicated = lint_project(project)
        _check(results, "重复来源 id 被检出", not duplicated.ok, duplicated.errors)
        (duplicate / "meta.json").unlink()
        duplicate.rmdir()

        project_json = project / "project.json"
        project_meta = json.loads(project_json.read_text(encoding="utf-8"))
        project_meta["status"] = "analyzing"
        project_json.write_text(json.dumps(project_meta, ensure_ascii=False), encoding="utf-8")
        mismatched = lint_project(project)
        _check(results, "状态不一致被检出", not mismatched.ok, mismatched.errors)
        project_meta["status"] = "scoping"
        project_json.write_text(json.dumps(project_meta, ensure_ascii=False), encoding="utf-8")

        state_file = project / "_dev" / "03-调研状态.md"
        state_original = state_file.read_text(encoding="utf-8")
        state_file.write_text(
            state_original.replace("| G1 | ⚪ |", "| G1 | 🟡 |"), encoding="utf-8"
        )
        project_meta["gate_waivers"] = [{
            "gate": "G1",
            "reason": "测试豁免",
            "date": "2026-01-01",
            "approved_by": "manager",
        }]
        project_json.write_text(json.dumps(project_meta, ensure_ascii=False), encoding="utf-8")
        waived = lint_project(project)
        _check(results, "合法 waiver 通过", waived.ok, waived.errors)
        _check(
            results,
            "waiver 在 lint 中呈现",
            any("条件性通过" in info for info in waived.infos),
            waived.infos,
        )
        project_meta["gate_waivers"] = [{
            "gate": "G9",
            "reason": "非法门",
            "date": "2026-01-01",
            "approved_by": "manager",
        }]
        project_json.write_text(json.dumps(project_meta, ensure_ascii=False), encoding="utf-8")
        bad_waiver = lint_project(project)
        _check(results, "非法 gate waiver 被检出", not bad_waiver.ok, bad_waiver.errors)
        project_meta.pop("gate_waivers", None)
        project_json.write_text(json.dumps(project_meta, ensure_ascii=False), encoding="utf-8")
        state_file.write_text(state_original, encoding="utf-8")

        notes = project / "analysis" / "notes"
        for item in notes.iterdir():
            item.unlink()
        notes.rmdir()
        missing_dir = lint_project(project)
        _check(results, "缺目录被检出", not missing_dir.ok, missing_dir.errors)
        notes.mkdir()

        report_file = root / "report.md"
        report_file.write_text("结论[^s-9999]。\n", encoding="utf-8")
        bad_report = lint_project(project, report_path=report_file)
        _check(results, "报告悬空引用被检出", not bad_report.ok, bad_report.errors)

        claims_file.write_text(
            json.dumps(
                {"claims": [{
                    "id": "c-0001",
                    "statement": "已废弃结论",
                    "confidence": "high",
                    "evidence": ["s-0001"],
                    "counter_evidence": [],
                    "scope": "测试",
                    "as_of": "2026-01-01",
                    "status": "superseded",
                }]},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        report_file.write_text("旧结论[^c-0001]，另见[^s-0002]。\n", encoding="utf-8")
        consistency = lint_project(project, report_path=report_file)
        _check(
            results,
            "报告引用非 active 结论被检出",
            not consistency.ok,
            consistency.errors,
        )
        _check(
            results,
            "报告引用未分析来源被警告",
            any("未被任何 claim/fact/conflict 使用" in item for item in consistency.warnings),
            consistency.warnings,
        )
        claims_file.write_text('{"claims": []}\n', encoding="utf-8")
        report_file.unlink()

        counts = status_counts(project)
        _check(results, "status 统计可读", counts["sources"] == 3 and counts["claims"] == 0)

    import unittest

    repo_root = Path(__file__).resolve().parents[2]
    tests_dir = repo_root / "tests"
    if tests_dir.is_dir():
        suite = unittest.defaultTestLoader.discover(str(tests_dir), pattern="test_cycle.py")
        test_result = unittest.TextTestRunner(verbosity=1).run(suite)
        _check(results, "专业调研循环行为回归", test_result.wasSuccessful() and test_result.testsRun > 0)
    elif (repo_root / "_dev").is_dir():
        _check(results, "专业调研循环行为回归", False, f"开发仓缺少测试目录：{tests_dir}")
    else:
        print("[INFO] 发布仓未携带开发测试；内置自检已运行，专业循环回归需在开发仓执行")
    failed = [name for name, ok in results if not ok]
    print(f"\nselftest：{len(results) - len(failed)}/{len(results)} 通过")
    return 1 if failed else 0


def _skill_human_lines(payload: dict) -> None:
    """skill 注入回执的人类可读投影（默认输出；``--json`` 走 ``_emit``）。"""

    label = {"injected": "INJECT", "skipped": "SKIP  ", "drift": "DRIFT ", "rejected": "REJECT"}
    for record in payload["skills"]:
        digest = record.get("content_sha256") or ""
        print(
            f"[{label.get(record['status'], record['status'])}] {record['skill']} → "
            f"{record['target']}（sha256 {digest[:12]}）"
        )
        if record.get("detail") and record["status"] in {"drift", "rejected"}:
            print(f"         {record['detail']}")
    print(
        f"{payload.get('command', 'skill inject')}：注入 {payload['injected']} / 跳过 "
        f"{payload['skipped']} / 漂移 {len(payload['drift'])} / 拒绝 {len(payload['rejected'])}"
        f"（目标 {len(payload['targets'])} 个，包 {payload['package']}）"
    )


def cmd_agent(args) -> int:
    """``sa agent init``：把随包 agent skill 注入工作区 ``.agents/skills/``。"""

    target = Path(args.target).expanduser() if args.target else Path.cwd()
    payload = agent_init(target, force=args.force)
    if args.json:
        _emit(payload)
    else:
        _skill_human_lines(payload)
    return 0 if payload["ok"] else 2


def cmd_doctor(args) -> int:
    """``sa doctor``：环境体检；exit 0 = 全 PASS/WARN，1 = 有 FAIL。"""

    target = Path(args.target).expanduser() if args.target else None
    checks = doctor(target)
    payload = doctor_payload(checks)
    if args.json:
        _emit(payload)
    else:
        for check in checks:
            suffix = f"  :: {check.detail}" if check.detail else ""
            print(f"[{check.status:4}] {check.name}{suffix}")
            if check.status != PASS and check.hint:
                print(f"         → {check.hint}")
        summary = payload["summary"]
        print(
            f"doctor：{summary['pass']} PASS / {summary['warn']} WARN / {summary['fail']} FAIL"
        )
    return 0 if payload["ok"] else 1


def cmd_docs(args) -> int:
    """``sa docs export <dir>``：把包内文档导出到用户目录。"""

    try:
        payload = export_docs(args.destination, lang=args.lang, force=args.force)
    except DocsExportConflict as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    if args.json:
        _emit(payload)
    else:
        print(
            f"已导出产品文档（{payload['lang']}）：{payload['destination']}"
            f"（{payload['files']} 个文件，{payload['bytes']} 字节）"
        )
    return 0


def _skill_targets(args) -> list[Path]:
    """``sa skill inject`` 的目标工作区：``--target``（可多次）+ ``--all-workspaces``。"""

    targets = [Path(item).expanduser() for item in (args.target or [])]
    if args.all_workspaces:
        try:
            targets.extend(program_workspaces(args.program))
        except ProjectError:
            raise
        except (ValueError, OSError) as exc:
            raise ProjectError(f"--all-workspaces 无法解析 Program 工作区：{exc}") from exc
    if not targets:
        targets = [Path.cwd()]
    seen: set[Path] = set()
    unique: list[Path] = []
    for target in targets:
        resolved = target.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(target)
    return unique


def cmd_skill(args) -> int:
    """``sa skill inject <name>``：经 forge 原语注入到单个/多个工作区。"""

    if args.action != "inject":
        raise ProjectError(f"未知 skill 操作：{args.action}")
    payload = inject_skills(
        [args.name],
        _skill_targets(args),
        package=args.source_package or SKILL_PACKAGE,
        force=args.force,
    )
    if args.json:
        _emit(payload)
    else:
        _skill_human_lines(payload)
    return 0 if payload["ok"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sa",
        description="调研治理框架命令行（Study Arca）",
    )
    parser.add_argument("--version", action="version", version=f"sa {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    new = sub.add_parser("new", help="[弃用] 新建工作区（转发到 project new）")
    new.add_argument("slug")
    new.add_argument("--title", default=None)
    new.add_argument("--root", default=None, help="Space 目录（需 .wiki/space.json）；省略则自祖先发现")
    new.add_argument("--program", default=None, help="[已消解] Program 根；本参数调用即报错")
    new.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    new.add_argument("--type", dest="workspace_type", choices=sorted(WORKSPACE_TYPES), default="research")
    new.add_argument("--workflow", choices=["cycle", "legacy"], default="cycle")
    new.set_defaults(func=cmd_new)

    arca = sub.add_parser(
        "arca", help="arca 根容器：显式创建（目录 + arca.json；可选 --space 建首个 Space）"
    )
    arca.add_argument("action", choices=["init"])
    arca.add_argument("directory")
    arca.add_argument("--name", default=None, help="arca 名字（缺省取目录名；arca_id = arca_<slug>）")
    arca.add_argument(
        "--space",
        default=None,
        metavar="SHORT",
        help="顺带显式创建首个 Space（短名；等价随后 `sa space create`）",
    )
    arca.add_argument(
        "--force",
        action="store_true",
        help="目录已有内容时仍初始化（不改写 arca_id；只补齐已登记成员的缺失目录，不建 Space）",
    )
    arca.set_defaults(func=cmd_arca)

    space = sub.add_parser("space", help="Space 生命周期：create 建目录并登记 arca 成员")
    space.add_argument("action", choices=["create"])
    space.add_argument("arca_ref", help="arca 目录（省略不了的显式参数；短名解析落在后续批次）")
    space.add_argument("--name", default=None, help="Space 短名（小写 slug）")
    space.add_argument("--path", default=None, help="Space 落点（缺省 <arca>/<短名>，须在 arca 根内）")
    space.add_argument("--force", action="store_true", help="目标目录已有内容时仍初始化 Space")
    space.set_defaults(func=cmd_space)

    project = sub.add_parser(
        "project",
        help=(
            "项目：new 建最小根页 + __record__.json，list 列出，index 刷新 Space 根页登记索引，"
            "view 刷新项目根页实体清单（--space 输出 Space 级业务汇总，只读），check 项目级体检，"
            "ensure 幂等对齐受管 dotfile/record/hooks（不 commit），"
            "coverage 收编覆盖矩阵（只读），large-text 登记超阈值文本"
        ),
    )
    project.add_argument(
        "action",
        choices=["new", "list", "index", "view", "check", "ensure", "coverage", "reconcile", "large-text"],
    )
    project.add_argument(
        "space_ref",
        nargs="?",
        default=None,
        help="Space 目录/短名（new/list/index）或项目目录/ID（view/check/ensure/coverage）；省略则自祖先发现",
    )
    project.add_argument(
        "--space",
        dest="space_view",
        default=None,
        metavar="SPACE_REF",
        help=(
            "`project view --space`：Space 级业务汇总（只读，不落盘）；"
            "不可与项目引用同时给出"
        ),
    )
    project.add_argument("--title", default=None)
    project.add_argument("--slug", default=None, help="project_id 的 slug（缺省由标题派生）")
    project.add_argument(
        "--deep",
        action="store_true",
        default=False,
        help=(
            "`project check --deep` / `project list --deep`：强制逐文件重哈希，"
            "忽略 .wiki/catalog.json 的 stat 命中（等价 SA_DEEP_VERIFY=1）"
        ),
    )
    project.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="`project reconcile --apply`：真写页面正文基线（缺省 dry-run，只列清单）",
    )
    project.add_argument(
        "--all",
        dest="all_pages",
        action="store_true",
        default=False,
        help="`project reconcile --all`：确认范围内全部 drifted/unendorsed 页",
    )
    project.add_argument(
        "--reason",
        default=None,
        help="`project large-text`：人写说明（为什么允许这段超阈值文本进 git）",
    )
    project.add_argument(
        "--project",
        dest="project_root",
        default=None,
        help="`project large-text`：项目根（缺省从 <path> 向上推断）",
    )
    project.add_argument(
        "--sha256",
        default=None,
        help="`project large-text`：预登记（文件尚未落地）时的字节摘要",
    )
    project.add_argument(
        "--size",
        type=int,
        default=None,
        help="`project large-text`：预登记时的字节数",
    )
    project.add_argument(
        "--page",
        dest="pages",
        action="append",
        default=None,
        help="`project reconcile --page <page-id>`：只确认指定页（可多次）",
    )
    project.add_argument(
        "--json",
        dest="json_out",
        action="store_true",
        default=False,
        help="`project reconcile/ensure --json`：只输出机器可读 JSON（不含人读摘要）",
    )
    project.set_defaults(func=cmd_project)

    verify = sub.add_parser(
        "verify",
        help="版本链侦查：文本/blob 分离 + objects 完整性 + 既有项目体检（hook 之外的兜底）",
    )
    verify.add_argument(
        "project",
        nargs="?",
        default=None,
        help="项目目录（省略则自当前目录向上发现）",
    )
    verify.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    verify.add_argument(
        "--deep",
        action="store_true",
        default=False,
        help="强制逐文件重哈希（忽略 catalog stat 命中）",
    )
    verify.add_argument(
        "--install-hooks",
        dest="install_hooks",
        action="store_true",
        default=False,
        help="安装/刷新受管 pre-commit hook（写 .arca/hooks/_runner.json）",
    )
    verify.set_defaults(func=cmd_verify)

    blob = sub.add_parser(
        "blob",
        help=(
            "blob 分发：status 按 manifest 统计 present/not_fetched/folded/missing；"
            "switch 切 local/lfs-swap/lfs-dedup（lfs-dedup 仅 macOS/Linux 生效）；"
            "dedup/prune 跑 git lfs 运维（不自动 commit）"
        ),
    )
    blob.add_argument("action", choices=["status", "switch", "dedup", "prune"])
    blob.add_argument(
        "project",
        nargs="?",
        default=None,
        help="项目目录（含 __record__.json；省略则用当前目录）",
    )
    blob.add_argument(
        "mode",
        nargs="?",
        default=None,
        help="switch 的目标模式：local / lfs-swap / lfs-dedup（dedup 仅 macOS/Linux 生效）",
    )
    blob.add_argument(
        "--allow-unsupported",
        dest="allow_unsupported",
        action="store_true",
        default=False,
        help=(
            "switch lfs-dedup 时覆盖机制探测（仅 macOS/Linux 有 dedup；Windows 覆盖后只放行"
            "字节共享校验、无空间收益，回执会带 warning）"
        ),
    )
    blob.add_argument("--json", action="store_true", help="输出单行机器可读 JSON")
    blob.set_defaults(func=cmd_blob)

    file_parser = sub.add_parser(
        "file", help="文件对象维护：restore 从输入字节恢复 Page 自持对象"
    )
    file_parser.add_argument("action", choices=["restore"])
    file_parser.add_argument(
        "target", nargs="?", default=None, help="Space 目录/短名或项目目录（省略则自 input 向上推断）"
    )
    file_parser.add_argument("--page", required=True, help="PageId")
    file_parser.add_argument("--file", required=True, help="FileId")
    file_parser.add_argument("--input", required=True, help="用于恢复的输入文件（字节须匹配 manifest 声明）")
    file_parser.set_defaults(func=cmd_file)

    migrate = sub.add_parser(
        "migrate",
        help=(
            "旧工作区导入：verify 读 sa.migration-report/1 做 L0–L3 四层复验（只读）；"
            "fold 把 Space 内 preserved zip/manifest 字节折叠到外部 fixtures（1.0.2）；"
            "repair-aliases 修复二次 apply 后悬空的 preserved alias（1.0.6）；"
            "layout-v2 旧页面布局 → __xxx__ 薄转换器（1.4.0）"
        ),
    )
    migrate.add_argument("action", choices=["verify", "fold", "repair-aliases", "layout-v2"])
    migrate.add_argument(
        "target",
        nargs="?",
        help="verify：migration-report JSON 路径；fold：Space 目录/短名；"
        "repair-aliases：Space 目录/短名或项目目录；layout-v2：项目目录/项目 id",
    )
    migrate.add_argument(
        "--report",
        dest="report_path",
        default=None,
        help="fold：可选迁移报告路径（补 group_id/源项目并在成功后标注 folded=true）",
    )
    migrate.add_argument(
        "--sample", type=int, default=5, help="L3 preserved manifest 每棵树抽检条数（默认 5）"
    )
    migrate.add_argument(
        "--fixtures", default=None, help="fixture 根（L3 抽检 / fold 登记锚点 / --restore 回填）"
    )
    migrate.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=False,
        help="fold / repair-aliases / layout-v2：只列动作，不写字节",
    )
    migrate.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="layout-v2：把 unknown[] 也当阻断项（默认只打印不阻断）",
    )
    migrate.add_argument(
        "--restore",
        action="store_true",
        default=False,
        help="fold：从 --fixtures 回填 preserved 字节并清折叠登记",
    )
    migrate.add_argument(
        "--project",
        dest="project",
        action="append",
        default=None,
        help="fold / repair-aliases：只处理指定 project_id（可多次）",
    )
    migrate.add_argument(
        "--json",
        dest="json",
        action="store_true",
        default=False,
        help="fold / repair-aliases / layout-v2：只输出机器可读 JSON（不打印人读清单）",
    )
    migrate.set_defaults(func=cmd_migrate)

    session = sub.add_parser(
        "session",
        help=(
            "session 元类实例：new 按模板实例化，list 列出，show 查看，"
            "cite 引用他人 commit，suspend/resume 生命周期，"
            "check 引用完整性体检"
        ),
    )
    session.add_argument(
        "action",
        choices=[
            "new",
            "add-component",
            "list",
            "show",
            "cite",
            "suspend",
            "resume",
            "check",
            "attach",
            "write-body",
        ],
    )
    session.add_argument(
        "target",
        nargs="?",
        default=None,
        help=(
            "项目目录/ID（new/list）或 session 目录/ID（show；"
            "cite 时为**目标** session）"
        ),
    )
    session.add_argument("--template", default=None, help="session-like 模板 id（必须先注册）")
    session.add_argument("--template-version", default=None, help="钉住模板版本（缺省取最高版本）")
    session.add_argument("--title", default=None)
    session.add_argument("--slug", default=None, help="session_id 的 slug（缺省由标题派生）")
    session.add_argument(
        "--parent",
        default=None,
        help=(
            "new：挂到父 session 下（业务子 session 直接持有；父模板 allowed_child_templates "
            "非空时校验准入）。省略 = 项目顶层 session"
        ),
    )
    session.add_argument("--note", default=None, help="发布者声明/挂起原因（按动作取义）")
    session.add_argument("--from", dest="source", default=None, help="cite：源 session 或 <project>@<commit>")
    session.add_argument(
        "--node",
        action="append",
        default=None,
        help="cite：只引用切片/commit 里的这些节点（可重复；省略 = 全部非撤回节点）",
    )
    session.add_argument(
        "--verify",
        action="store_true",
        default=False,
        help="cite --verify：校验 citation 记录（ok/drifted/broken）",
    )
    session.add_argument(
        "--date",
        default=None,
        help="new：钉住 id 的日期段（YYYY-MM-DD；省略 = 真实时钟）",
    )
    session.add_argument(
        "attach_source",
        nargs="?",
        default=None,
        metavar="PATH",
        help="attach：要挂进该页 __files__/ 的本地文件路径",
    )
    session.add_argument(
        "--as", dest="as_name", default=None, help="attach：落盘文件名（缺省用源文件名）"
    )
    session.add_argument(
        "--page", default=None, help="attach：挂到指定页（PageId；缺省 = 实体根页）"
    )
    session.add_argument(
        "--file", dest="body_file", default=None, help="write-body：正文 Markdown 文件"
    )
    session.add_argument(
        "--stdin", dest="stdin", action="store_true", help="write-body：从 stdin 读正文"
    )
    session.add_argument(
        "--body-part",
        dest="part_name",
        default="body",
        help="write-body：写哪个 part 的正文（缺省 body）",
    )
    session.add_argument(
        "--expect-revision",
        dest="expected_revision",
        default=None,
        help="write-body：条件写（顶到别人改过的版本即 revision_conflict 拒绝）",
    )
    session.set_defaults(func=cmd_session)


    for name in ("section", "chapter", "book"):
        narrative_cli = sub.add_parser(
            name,
            help=(
                f"{name} 叙事元类实例：new 按模板实例化，list 列出，show 查看，"
                "cite 引用他人 commit，suspend/resume 生命周期，"
                "cite-add/cite-remove 修订跨级引用，check 体检"
            ),
        )
        narrative_cli.add_argument(
            "action",
            choices=[
                "new",
                "list",
                "show",
                "cite",
                "cite-add",
                "cite-remove",
                "suspend",
                "resume",
                "check",
                "attach",
                "write-body",
            ],
        )
        narrative_cli.add_argument(
            "target",
            nargs="?",
            default=None,
            help=(
                "项目目录/ID（new/list）或实体目录/ID（show；"
                "cite 时为**目标**实体）"
            ),
        )
        narrative_cli.add_argument(
            "--template", default=None, help="叙事级模板 id（ntl-；省略 = 按元类骨架实例化）"
        )
        narrative_cli.add_argument(
            "--template-version", default=None, help="钉住模板版本（缺省取最高版本）"
        )
        narrative_cli.add_argument("--title", default=None)
        narrative_cli.add_argument(
            "--slug", default=None, help=f"{name} id 的 slug（缺省由标题派生）"
        )
        narrative_cli.add_argument(
            "--cite",
            action="append",
            default=None,
            help=(
                "跨级引用下级实体：<kind>:<id>[:<project_id>]（可重复；"
                "kind ∈ session/section/chapter；严格向下（book→chapter→section→session），"
                "只写本级卡的 cites[]）"
            ),
        )
        narrative_cli.add_argument("--note", default=None, help="发布者声明/挂起原因/cite 说明（按动作取义）")
        narrative_cli.add_argument("--from", dest="source", default=None, help="cite：源实体或 <project>@<commit>")
        narrative_cli.add_argument(
            "--node",
            action="append",
            default=None,
            help="cite：只引用切片/commit 里的这些节点（可重复；省略 = 全部非撤回节点）",
        )
        narrative_cli.add_argument(
            "--verify",
            action="store_true",
            default=False,
            help="cite --verify：校验 citation 记录（ok/drifted/broken）",
        )
        narrative_cli.add_argument(
            "--date",
            default=None,
            help=f"new：钉住 id 的日期段（YYYY-MM-DD；省略 = 真实时钟）",
        )
        narrative_cli.add_argument(
            "attach_source",
            nargs="?",
            default=None,
            metavar="PATH",
            help="attach：要挂进该页 __files__/ 的本地文件路径",
        )
        narrative_cli.add_argument(
            "--as", dest="as_name", default=None, help="attach：落盘文件名（缺省用源文件名）"
        )
        narrative_cli.add_argument(
            "--page", default=None, help="attach：挂到指定页（PageId；缺省 = 实体根页）"
        )
        narrative_cli.add_argument(
            "--file", dest="body_file", default=None, help="write-body：正文 Markdown 文件"
        )
        narrative_cli.add_argument(
            "--stdin", dest="stdin", action="store_true", help="write-body：从 stdin 读正文"
        )
        narrative_cli.add_argument(
            "--body-part",
            dest="part_name",
            default="body",
            help="write-body：写哪个 part 的正文（缺省 body）",
        )
        narrative_cli.add_argument(
            "--expect-revision",
            dest="expected_revision",
            default=None,
            help="write-body：条件写（顶到别人改过的版本即 revision_conflict 拒绝）",
        )
        narrative_cli.set_defaults(func=cmd_narrative, entity_kind=name)

    network_cli = sub.add_parser(
        "network",
        help=(
            "推理网络：init 显式创建，add-node 加节点，link 连边，retract 撤回，"
            "show 摘要，lint 校验，trace 依据链回溯，fork 跨实体复制"
            "（session 与 section/chapter/book 的迷你网络同一套原语）"
        ),
    )
    network_cli.add_argument(
        "action",
        choices=["init", "add-node", "link", "retract", "show", "lint", "trace", "fork"],
    )
    network_cli.add_argument(
        "target",
        nargs="?",
        default=None,
        help="实体目录/ID（省略则自祖先发现；fork 时为目标实体）",
    )
    network_cli.add_argument("--node", default=None, help="节点 id（trace / fork / retract）")
    network_cli.add_argument("--from", dest="source", default=None, help="源实体（fork 必填）")
    network_cli.add_argument(
        "--deepcopy",
        action="store_true",
        default=False,
        help="fork：把上游字节复制进目标 Page 对象区（缺省只记 ref，不复制字节）",
    )
    network_cli.add_argument(
        "--type",
        dest="node_type",
        default=None,
        choices=["source", "material", "structured", "session", "dispute", "gap"],
        help="add-node：节点类型（基础 source/material/structured + 逻辑 session/dispute/gap）",
    )
    network_cli.add_argument("--label", default=None, help="add-node：人读标签（必填）")
    network_cli.add_argument(
        "--props", default=None, help="add-node：props JSON 对象（内联；与 --props-file 互斥）"
    )
    network_cli.add_argument(
        "--props-file", default=None, help="add-node：props JSON 对象（文件；与 --props 互斥）"
    )
    network_cli.add_argument(
        "--refs", default=None, help="add-node：refs JSON 数组（元素 {kind,value,note?}）"
    )
    network_cli.add_argument(
        "--id", dest="node_id", default=None, help="add-node：指定节点 id（n-<slug>；省略自动生成）"
    )
    network_cli.add_argument(
        "--rel", default=None, choices=["basis", "contradiction"], help="link：边语义（必填）"
    )
    network_cli.add_argument(
        "--from-node", default=None, help="link：起点节点（结论/被支持者；必填）"
    )
    network_cli.add_argument(
        "--to-node", default=None, help="link：终点节点（依据；必填）"
    )
    network_cli.add_argument("--note", default=None, help="link：边注记")
    network_cli.set_defaults(func=cmd_network)

    template_cli = sub.add_parser(
        "template", help="session-like 模板：register 注册（校验骨架），list 两级合并视图"
    )
    template_cli.add_argument("action", choices=["register", "list"])
    template_cli.add_argument("target", help="项目目录（项目级）或 arca 目录（arca 级）")
    template_cli.add_argument("--file", default=None, help="模板 JSON 文件（register 必填）")
    template_cli.add_argument(
        "--level", choices=["project", "arca"], default=None, help="注册层级（缺省按 target 推断）"
    )
    template_cli.add_argument("--force", action="store_true", help="覆盖同 id 同版本的既有模板")
    template_cli.set_defaults(func=cmd_template)

    work = sub.add_parser("work", help="工作区本地工单")
    work.add_argument("action", choices=["new", "list", "status"])
    work.add_argument("project")
    work.add_argument("--id")
    work.add_argument("--title")
    work.add_argument("--goal")
    work.add_argument("--status", choices=sorted(WORK_ORDER_STATUS), default="proposed")
    work.add_argument("--json", action="store_true")
    work.set_defaults(func=cmd_work)

    input_parser = sub.add_parser("input", help="登记首席研究员提供的材料")
    input_parser.add_argument("action", choices=["add"])
    input_parser.add_argument("project")
    input_parser.add_argument("--file", required=True)
    input_parser.add_argument("--role", choices=sorted(PROVIDED_ROLES), default="work_record")
    input_parser.add_argument("--authority", choices=sorted(PROVIDED_AUTHORITY), default="first_person")
    input_parser.add_argument(
        "--verification",
        choices=sorted(PROVIDED_VERIFICATION),
        default="self_reported",
    )
    input_parser.set_defaults(func=cmd_input)

    program = sub.add_parser("program", help="Program 薄索引与 Git 子模块")
    program.add_argument(
        "action",
        choices=[
            "init",
            "attach",
            "status",
            "check",
            "set-distribution",
            "index",
            "clone",
            "bundle",
        ],
    )
    program.add_argument("path")
    program.add_argument("source", nargs="?")
    program.add_argument("--id")
    program.add_argument("--title")
    program.add_argument("--path", dest="node_path")
    program.add_argument("--distribution", choices=["local", "cloneable"])
    program.add_argument("--require-cloneable", action="store_true")
    program.add_argument("--output")
    program.add_argument("--json", action="store_true")
    program.add_argument("--allow-existing", action="store_true")
    program.add_argument("--force", action="store_true")
    program.set_defaults(func=cmd_program)

    ref = sub.add_parser("ref", help="跨工作区引用与物化副本")
    ref.add_argument("action", choices=["add", "check", "verify"])
    ref.add_argument("project")
    ref.add_argument("--source-workspace")
    ref.add_argument("--artifact")
    ref.add_argument("--artifact-id")
    ref.add_argument("--relation", choices=sorted(REFERENCE_RELATIONS))
    ref.add_argument("--search-root")
    ref.set_defaults(func=cmd_ref)

    synthesis = sub.add_parser("synthesis", help="总结型工作区复盘、设计、对齐、基线与报告")
    synthesis.add_argument(
        "action",
        choices=[
            "init", "validate", "status", "apply", "snapshot", "alignment", "decision", "build"
        ],
    )
    synthesis.add_argument("project")
    synthesis.add_argument("--file")
    synthesis.add_argument("--id")
    synthesis.add_argument("--label")
    synthesis.add_argument("--round")
    synthesis.add_argument("--snapshot")
    synthesis.add_argument(
        "--baseline",
        choices=["knowledge", "design", "mixed"],
        help="冻结的基线类型；省略时按轮次过程自动推断",
    )
    synthesis.add_argument("--decision", choices=["exit", "continue", "drill_down", "park"])
    synthesis.add_argument("--rationale")
    synthesis.add_argument("--target-topic")
    synthesis.add_argument("--target-title")
    synthesis.add_argument("--resume-when")
    synthesis.add_argument("--material", action="append")
    synthesis.add_argument("--docx", action="store_true")
    synthesis.add_argument("--json", action="store_true")
    synthesis.set_defaults(func=cmd_synthesis)

    source = sub.add_parser("source", help="新建来源信封（单条或批量）")
    source.add_argument("project")
    source.add_argument("--batch", default=None, help="JSON 文件：来源数组或 {\"sources\": [...]}")
    source.add_argument("--title", default=None)
    source.add_argument("--tool", default=None)
    source.add_argument("--locator", default=None)
    source.add_argument("--publisher", default=None)
    source.add_argument("--grade", default="E1", choices=sorted(EVIDENCE_GRADES))
    source.add_argument("--type", default="web")
    source.add_argument("--query", default="")
    source.add_argument("--license", default="")
    source.add_argument("--notes", default="")
    source.add_argument("--slug", default=None, help="英文短 slug；中文标题建议显式给出")
    source.set_defaults(func=cmd_source)

    lint = sub.add_parser("lint", help="校验项目证据链")
    lint.add_argument("project")
    lint.add_argument("--report", default=None, help="同时校验报告引用")
    lint.add_argument("--stale-days", type=int, default=None)
    lint.add_argument("--strict", action="store_true", help="有警告也返回非零")
    lint.add_argument("--json", action="store_true")
    lint.set_defaults(func=cmd_lint)

    status = sub.add_parser("status", help="项目计数概览")
    status.add_argument("project")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    temp = sub.add_parser("temp", help="临时区：clean 清理过期 __temp__（默认 1 天）")
    temp.add_argument("action", choices=["clean"])
    temp.add_argument("project", nargs="?", default=None, help="项目目录（缺省 = 当前目录/祖先）")
    temp.add_argument(
        "--older-than",
        type=int,
        default=1,
        metavar="Nd",
        help="过期天数（默认 1 天；0 = 清空所有可清理项）",
    )
    temp.add_argument("--json", action="store_true")
    temp.set_defaults(func=cmd_temp)

    pack = sub.add_parser("pack", help="把指定发布版本显式打包到 publish/packed")
    pack.add_argument("project")
    pack.add_argument("--version", required=True, help="不可变版本目录名，例如 v1.0")
    pack.add_argument("--force", action="store_true", help="替换已存在的同名压缩包")
    pack.set_defaults(func=cmd_pack)

    dialect = sub.add_parser("dialect", help="本机用户方言")
    dialect.add_argument("action", choices=["init", "status", "import", "promote"])
    dialect.add_argument("--workspace")
    dialect.add_argument("--source")
    dialect.add_argument("--scope", choices=["user", "core"])
    dialect.add_argument("--output")
    dialect.set_defaults(func=cmd_dialect)

    render = sub.add_parser("render", help="呈现层：构建 document.json / 渲染 HTML")
    render.add_argument("action", choices=["build", "html", "docx", "pptx"])
    render.add_argument("project")
    render.add_argument("--from", dest="from_file", default=None, help="指定 Markdown 源文件")
    render.set_defaults(func=cmd_render)

    view = sub.add_parser("view", help="view 门户与产物：构建/打开/清理派生站，导出 SVG 到对象区")
    view_sub = view.add_subparsers(dest="view_command", required=True)
    portal = view_sub.add_parser(
        "portal", help="session 门户：派生静态站（落 <session>/__cache__/portal/）"
    )
    portal_actions = portal.add_subparsers(dest="portal_action", required=True)
    for _action, _help in (
        ("build", "构建门户（只读 session，只写 __cache__/portal/）"),
        ("open", "先构建，再用系统浏览器打开 index.html"),
        ("clean", "清理该 session 的门户目录（幂等，拒符号链接）"),
    ):
        _leaf = portal_actions.add_parser(_action, help=_help)
        _leaf.add_argument("session", help="session 目录或 session_id")
        _leaf.add_argument("--json", action="store_true", help="输出单行 JSON")
        if _action in ("build", "open"):
            _leaf.add_argument(
                "--strict", action="store_true", help="warnings 视为失败（退出码 1）"
            )
            _leaf.add_argument(
                "--verify-citations",
                action="store_true",
                help="实时校验引用 commit（默认只读静态摘要 not_checked）",
            )
        _leaf.set_defaults(func=cmd_view)

    export = view_sub.add_parser(
        "export", help="导出 session 产物到 Page 对象区（当前仅 --format svg）"
    )
    export.add_argument("session", help="session 目录或 session_id")
    export.add_argument(
        "--format",
        default="svg",
        choices=["svg"],
        help="导出格式（当前仅 svg：网络图 → Page 对象区）",
    )
    export.add_argument(
        "--out",
        default=None,
        help=(
            "额外导出副本：项目外（且不在其它 git 仓或 v1 项目内）任意路径；"
            "项目内仅 __cache__/ 下允许；目标已存在且为符号链接/硬链接时拒绝"
        ),
    )
    export.add_argument("--json", action="store_true", help="输出单行 JSON")
    export.set_defaults(func=cmd_view)

    app = sub.add_parser(
        "app",
        help="app session：运行入口、后台启停、构建、发布、运行态、启动器与专属缓存清理",
    )
    app_sub = app.add_subparsers(dest="app_action", required=True)
    for _action, _help in (
        ("run", "前台运行 __src__ 入口（执行代码：首次/摘要变化需 --allow-exec）"),
        ("start", "后台启动（单实例；runtime.json 落 __cache__/<app_id>/）"),
        ("stop", "停止后台实例（优雅终止，超时后强杀）"),
        ("status", "运行态 + 契约/信任/构建/缓存摘要（不执行代码）"),
        ("launcher", "生成 launch.cmd / launch.sh（正文一行 sa app run <session>）"),
        ("clean-cache", "删除 __cache__/<app_id>/（有活实例或重解析点时拒绝）"),
        ("build", "执行 build.command，产物落 __cache__/<app_id>/（需 build capability）"),
        (
            "publish",
            "把 publish=true 的产物提升为 session 根页受管 File（需 publish capability）",
        ),
    ):
        _leaf = app_sub.add_parser(_action, help=_help)
        _leaf.add_argument("session", help="session 目录或 session_id")
        _leaf.add_argument("--json", action="store_true", help="回执为单行 JSON")
        if _action in ("run", "start"):
            _leaf.add_argument(
                "--allow-exec",
                action="store_true",
                help="确认执行 __src__ 代码并记录代码摘要（不自动加；摘要变化需重新确认）",
            )
            _leaf.add_argument(
                "--port", type=int, default=None, help="绑定端口（仅 127.0.0.1）"
            )
            _leaf.add_argument(
                "--force",
                action="store_true",
                help="接管陈旧 runtime.json（仅当 pid 不存活；活实例不可强杀）",
            )
        if _action == "stop":
            _leaf.add_argument(
                "--timeout", type=float, default=5.0, help="优雅终止等待秒数（超时后强杀）"
            )
        if _action == "build":
            _leaf.add_argument(
                "--allow-exec",
                action="store_true",
                help="确认执行 __src__ 构建代码并记录代码摘要（不自动加）",
            )
            _leaf.add_argument(
                "--clean",
                action="store_true",
                help="先清声明的构建产物、run.log 与 pycache/（trust/runtime 等保留）",
            )
        if _action == "publish":
            _leaf.add_argument(
                "--allow-exec",
                action="store_true",
                help="确认执行 __src__ 代码并记录代码摘要（不自动加）",
            )
            _leaf.add_argument(
                "--dry-run",
                action="store_true",
                help="只算分类与目标名，不写盘（不执行代码，免 --allow-exec）",
            )
        _leaf.set_defaults(func=cmd_app)

    cycle = sub.add_parser("cycle", help="专业研究循环：约定、问题、讨论反馈与呈现记录")
    cycle.add_argument("action", choices=["init", "capture", "apply", "status", "lint"])
    cycle.add_argument("project")
    cycle.add_argument("--file")
    cycle.add_argument("--id")
    cycle.add_argument("--label")
    cycle.set_defaults(func=cmd_cycle)

    research_ir = sub.add_parser("research-ir", help="生成、校验或冻结 Research IR")
    research_ir.add_argument("action", choices=["build", "validate", "snapshot"])
    research_ir.add_argument("project")
    research_ir.add_argument("--revision", default="current")
    research_ir.add_argument("--file", default=None)
    research_ir.add_argument("--output", default=None)
    research_ir.add_argument("--id", default=None)
    research_ir.add_argument("--label", default=None)
    research_ir.add_argument(
        "--check-sources",
        action="store_true",
        help="同时校验当前来源和内容文件哈希",
    )
    research_ir.set_defaults(func=cmd_research_ir)

    report = sub.add_parser("report", help="独立报告编排：内容映射、叙事、DOCX/HTML/PPT")
    report.add_argument(
        "action",
        choices=["init", "validate", "document", "build", "register", "status"],
    )
    report.add_argument("project")
    report.add_argument("--id")
    report.add_argument("--title")
    report.add_argument(
        "--from",
        dest="from_source",
        default=None,
        help="report init 的来源 commit（`<project>@<commit>`）",
    )
    report.add_argument("--format", action="append", choices=sorted(["docx", "html", "pptx"]))
    report.add_argument("--preview")
    report.add_argument("--json", action="store_true")
    report.set_defaults(func=cmd_report)

    output = sub.add_parser("output", help="独立输出登记：DOCX、HTML 和 PPT")
    output.add_argument("action", choices=["init", "apply", "status", "lint"])
    output.add_argument("project")
    output.add_argument("--file")
    output.set_defaults(func=cmd_output)

    deck = sub.add_parser("deck", help="DeckPlan/RenderLayout 转换、校验、原生 PPTX 编译与预览")
    deck.add_argument("action", choices=["convert", "validate", "build", "preview"])
    deck.add_argument("project")
    deck.add_argument("--content")
    deck.add_argument("--layout")
    deck.add_argument("--snapshot")
    deck.add_argument("--plan-id")
    deck.add_argument("--plan-out")
    deck.add_argument("--layout-out")
    deck.add_argument("--plan")
    deck.add_argument("--output")
    deck.add_argument("--title")
    deck.add_argument("--pptx")
    deck.add_argument("--out-dir")
    deck.add_argument("--width", type=int, default=2400)
    deck.add_argument("--height", type=int, default=1350)
    deck.add_argument("--contact-per-sheet", type=int, default=6)
    deck.add_argument("--contact-columns", type=int, default=2)
    deck.set_defaults(func=cmd_deck)

    for name, output_format in (("document", "docx"), ("experience", "html")):
        report = sub.add_parser(name, help=f"{output_format.upper()} 独立输出流程")
        report.add_argument("action", choices=["convert", "validate", "build"])
        report.add_argument("project")
        report.add_argument("--source")
        report.add_argument("--snapshot")
        report.add_argument("--plan-id")
        report.add_argument("--plan")
        report.add_argument("--output")
        report.add_argument("--title")
        report.set_defaults(func=lambda args, fmt=output_format: cmd_report_output(args, fmt))

    selftest = sub.add_parser("selftest", help="工具自身回归测试")
    selftest.set_defaults(func=cmd_selftest)

    agent = sub.add_parser(
        "agent",
        help="代理工作区初始化：随包 agent skill 注入 <工作区>/.agents/skills",
    )
    agent.add_argument("action", choices=["init"])
    agent.add_argument("--target", help="工作区根（缺省 = 当前目录）")
    agent.add_argument("--force", action="store_true", help="覆盖既存/漂移的 skill 目录")
    agent.add_argument("--json", action="store_true")
    agent.set_defaults(func=cmd_agent)

    doctor = sub.add_parser(
        "doctor",
        help="环境体检：Python / 硬依赖 / console 入口 / 资源完整性 / 可选依赖 / skill 漂移",
    )
    doctor.add_argument("--target", help="skill 漂移抽检的工作区根（缺省 = 当前目录）")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    docs = sub.add_parser("docs", help="产品文档导出到用户目录")
    docs.add_argument("action", choices=["export"])
    docs.add_argument("destination", help="导出目标目录")
    docs.add_argument("--lang", choices=["all", "en"], help="all=全部（缺省）；en=仅导出发文文档集")
    docs.add_argument("--force", action="store_true", help="覆盖目标已有同名文件")
    docs.add_argument("--json", action="store_true")
    docs.set_defaults(func=cmd_docs)

    skill = sub.add_parser("skill", help="skill 注入：<工作区>/.agents/skills（单/多目标）")
    skill.add_argument("action", choices=["inject"])
    skill.add_argument("name", help="skill 名（包内 resources/skills/<name>）")
    skill.add_argument("--from", dest="source_package", help="源包名（缺省 study_arca）")
    skill.add_argument(
        "--target",
        action="append",
        help="目标工作区根（可多次；自动落到 <target>/.agents/skills）",
    )
    skill.add_argument(
        "--all-workspaces",
        action="store_true",
        help="注入 Program 下全部工作区（program.json → nodes/*）",
    )
    skill.add_argument("--program", help="配合 --all-workspaces 的 Program 根")
    skill.add_argument("--force", action="store_true", help="覆盖既存/漂移的 skill 目录")
    skill.add_argument("--json", action="store_true")
    skill.set_defaults(func=cmd_skill)

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ProjectError, RenderDependencyError, InstallDependencyError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
