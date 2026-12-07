"""底座读写的最小封装（实体层唯一触达 arca_wiki 的位置）。

分层铁律（01 §2）：业务层只经承载层**公开 Python API** 触达物理写入，禁子进程、禁
import `arca_forge`。 把/ 的 session 底座封装上提到实体层，四级共用。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Mapping

from arca_wiki import fsops as wiki_fsops
from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.errors import AdapterRejected
from arca_wiki.core.errors import CommandRejected
from arca_wiki.core.space import commands as wiki_commands
from arca_wiki.snapshot import normalize_scope, snapshot_document, subtree_scope
from arca_wiki.snapshot.errors import SnapshotError

from ..refs import SpaceRef
from .errors import ArchiveConflict, SessionError
from .. import large_text, managed_write


def rel_posix(base: Path, target: Path) -> str:
    """`target` 相对 `base` 的 POSIX 路径（Windows 大小写不同也接受；逃逸即拒）。"""

    relative = os.path.relpath(str(target), str(base))
    if relative.startswith(".."):
        raise SessionError(f"落点不在该 Space 内：{target}（Space：{base}）")
    return Path(relative).as_posix()


def require_space(space: Any) -> SpaceRef:
    """硬校验：底座写入只接受 :class:`SpaceRef`。

    传裸 `Path` 会静默落到**盘符根**（`Path("C:/x").root == "\\"`），是真实事故来源；
    这里直接拒，而不是等 `load_space` 报一个看不懂的 `missing_space_meta`。
    """

    if not isinstance(space, SpaceRef):
        raise SessionError(f"Space 必须是 SpaceRef（不接受裸路径）：{space!r}")
    return space


def load_model(
    space: SpaceRef, *, verify_files: bool = True, deep: bool = False
) -> tuple[Any, dict[str, str]]:
    """加载 Space 模型 + 物理页目录映射；不可用即拒（不拿半套模型做业务写入）。

        ``verify_files=False`` 只给**只读查询**用：跳过逐文件回读校验，
        File 的 `sha256/size` 取 manifest 声明值。写路径保持默认 True——写入前的
        `save_space` 会再从物理位置回读字节并比对声明（`_resolve_blobs`），任何不一致
        都在落盘前拒绝，所以读侧降档不改变写入的失败封闭性。

    ：`verify_files=True` 时走 `.wiki/catalog.json` 的 stat 级校验（命中不读字节）；
        `deep=True` 或环境变量 `SA_DEEP_VERIFY=1` 强制全量重哈希。本层同时把本轮校验
        结果登记进目录（`catalog_write=True`）——目录内容不变时不会写盘。
    """

    space = require_space(space)
    result = load_space_result(space, verify_files=verify_files, deep=deep)
    if result.model is None or result.errors:
        detail = "; ".join(f"{item.code}: {item.message}" for item in result.errors[:5])
        raise SessionError(f"Space 物理树不可用（{space.root}）：{detail}")
    return result.model, dict(result.page_paths)


def deep_verify_requested() -> bool:
    """`SA_DEEP_VERIFY=1`：进程级全量校验逃生门（与 `project check --deep` 同效）。"""

    return (os.environ.get("SA_DEEP_VERIFY") or "").strip().lower() in ("1", "true", "yes")


def load_space_result(
    space: SpaceRef, *, verify_files: bool = True, deep: bool = False, integrity: bool = False
) -> Any:
    """承载层 `load_space` 的薄入口，返回原始 `LoadResult`。

        `catalog_write=True`：本轮结束后把校验结果写回 `.wiki/catalog.json`。产品层所有读
        路径都从这里走，所以「首次 verify 全量建目录、之后 stat 命中」对用户是自动的；
        目录内容不变时 `write_catalog` 不落盘，暖目录上的只读扫描仍然不改任何字节。

        `integrity=True`：额外产出完整性判定（`complete/history-only/broken` 按页汇总 +
        不完整明细），供 `sa verify` 复用 wiki 的判定，不在 arca 侧重复实现。
    """

    space = require_space(space)
    return wiki_backend.load_space(
        str(space.root),
        verify_files=verify_files,
        deep=bool(deep) or deep_verify_requested(),
        catalog_write=True,
        integrity=integrity,
    )


def load_model_lenient(
    space: SpaceRef, *, verify_files: bool = True, deep: bool = False
) -> tuple[Any, dict[str, str], list[Any], list[Any]]:
    """**不抛异常**地加载（体检/只读视图用）：返回 `(model|None, page_paths, errors, notices)`。

        为什么需要：`check` 要在「物理树已经坏了」的时候如实报告坏在哪（手改卡触发
        `file_hash_mismatch` 时 `load_model` 直接抛），而不是把体检变成一次崩溃。
        结构错误严重到产不出模型时 `model is None`，调用方据此降级。

        ``verify_files=False`` 仅限**只读视图**；`check` 必须保持默认
        True——它存在的意义就是全量校验。
    """

    space = require_space(space)
    result = load_space_result(space, verify_files=verify_files, deep=deep)
    return (
        result.model,
        dict(result.page_paths),
        list(result.errors),
        list(result.notices),
    )


def save_model(
    space: SpaceRef,
    model: Any,
    *,
    page_paths: Mapping[str, str],
    blobs: Mapping[str, bytes] | None = None,
    force: bool = False,
) -> dict[str, Any] | None:
    """增量物化。

        返回本轮写入口径摘要（`SaveResult.file_verify`），调用方可如实标注。
        1.0.1：摘要里附 `page_baseline`（`SaveResult.page_verify`）——本次受管写把哪些
        页面正文背书为新基线、其中有多少是「与上次背书不一致」（手改被显式接受）的页数。
    """

    space = require_space(space)
    try:
        result = wiki_backend.save_space(
            model,
            str(space.root),
            page_paths=dict(page_paths),
            blobs=dict(blobs or {}),
            force=force,
        )
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise SessionError(f"实体落盘被拒绝：{exc.message}{suffix}") from exc
    except OSError as exc:
        raise SessionError(f"实体落盘失败：{exc}") from exc
    summary = dict(result.file_verify or {})
    summary["page_baseline"] = result.page_verify
    return summary


PLAIN_PROFILE = "plain-markdown/v1"


def write_page_text(
    space: SpaceRef,
    *,
    page_id: str,
    text: str,
    expected_revision: str | None = None,
    model: Any = None,
    page_paths: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """受管改写一个 plain Page 的正文（`WriteContent` + 增量物化）。

        这是**派生视图**的写入面：正文属呈现面，不是受管 File——手改 `index.md` 不报错
        （它就是 plain 页的正文权威），下一次受管刷新整体覆盖（命令重刷即覆盖）。
        `expected_revision` 非空即条件写：顶到别人改过的版本就 `revision_conflict` 拒绝。

    ：调用方（派生视图）通常**已经**加载过 Space，可把 `model`/`page_paths` 传进来
        省掉第二次全量 load；安全性不因此下降——`save_space` 的增量判定只信「目录 stat+sha
        命中」或「逐字节比较相同」，写前还按声明校验要写的字节（失败封闭性不变）。
    """

    space = require_space(space)
    if model is None:
        model, page_paths = load_model(space)
    else:
        page_paths = dict(page_paths or {})
    try:
        model, receipt = wiki_commands.apply_command(
            model,
            wiki_commands.WriteContent(
                page_id=page_id,
                content_profile=PLAIN_PROFILE,
                content=text,
                expected_revision=expected_revision,
            ),
        )
    except CommandRejected as exc:
        raise SessionError(f"Page 正文写入被拒绝（{page_id}）：{exc}") from exc
    summary = save_model(space, model, page_paths=page_paths)
    return {
        "page_id": page_id,
        "page_revision": getattr(
            model.pages.get(page_id), "revision", None
        ) or getattr(receipt, "model_revision", None),
        "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "content_bytes": len(text.encode("utf-8")),
        "save_verify": summary,
    }


def put_file(
    space: SpaceRef,
    *,
    page_id: str,
    filename: str,
    payload: bytes,
    media_type: str,
    file_id: str | None = None,
    storage: str | None = None,
    clear_ref: bool = False,
) -> dict[str, Any]:
    """把字节写成一个 Page 的受管 File（`PutFile` + 全量物化）。

    同页同名已存在 → 更新**同一条** File 记录（同一 FileId）：`files/` 物理按文件名落盘，
    两条记录同名会写到同一路径，manifest 与实际字节必然错位。

    **分类兜底（M2-A P1-1）**：存放域由 :func:`managed_write.plan_write` 决定，调用方
    传入的 `storage` 不再生效——判为 blob 一律强制 `objects`；`large_text` 未注册即拒。
    因此所有走本函数的写入（attach / migrate / repair / preserve）都不会把二进制写进 git。

    返回 `{file_id, sha256, size, updated, storage, classification}`。
    """

    from arca_wiki.core.identity.ids import mint_id

    space = require_space(space)
    model, page_paths = load_model(space)
    page_rel = page_paths.get(page_id)
    if page_rel is None:
        raise SessionError(f"File 的目标页没有物理落点：{page_id}")
    try:
        plan = managed_write.plan_write(space.root, page_rel, filename, payload)
    except large_text.LargeTextError as exc:
        raise SessionError(str(exc)) from exc
    existing = next(
        (
            record
            for record in model.files.values()
            if record.owner_page_id == page_id and record.filename == filename
        ),
        None,
    )
    target_id = existing.file_id if existing is not None else (file_id or mint_id("file"))
    digest = hashlib.sha256(payload).hexdigest()
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=page_id,
                filename=filename,
                media_type=media_type,
                size=len(payload),
                sha256=digest,
                file_id=target_id,
                storage=plan.storage,
                clear_ref=clear_ref,
            ),
        )
    except CommandRejected as exc:
        raise SessionError(f"File 写入被拒绝（{filename}）：{exc}") from exc
    save_model(space, model, page_paths=page_paths, blobs={target_id: payload})
    return {
        "file_id": target_id,
        "sha256": digest,
        "size": len(payload),
        "updated": existing is not None,
        "storage": model.files[target_id].storage,
        "classification": plan.classification.to_dict(),
    }


def put_ref_file(
    space: SpaceRef,
    *,
    page_id: str,
    filename: str,
    sha256: str,
    size: int,
    media_type: str,
    ref: Mapping[str, str],
    file_id: str | None = None,
) -> dict[str, Any]:
    """登记一条**上游引用** File（M3-B default fork）：字节不属于本 Page。

    - `ref` 必须含 `{project,page,sha256,commit}`（wiki `validate_file` fail-closed）；
    - 不写对象区、不需要 payload；`storage=objects` 只是布局占位；
    - 同名已存在 → 沿用同一 FileId（与 `put_file` 的更新语义一致）。
    """

    from arca_wiki.core.identity.ids import mint_id

    space = require_space(space)
    model, page_paths, errors, _notices = load_model_lenient(space, verify_files=False)
    if model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:3])
        raise SessionError(f"Space 物理树不可用：{detail}")
    page_rel = page_paths.get(page_id)
    if page_rel is None:
        raise SessionError(f"File 的目标页没有物理落点：{page_id}")
    existing = next(
        (
            record
            for record in model.files.values()
            if record.owner_page_id == page_id and record.filename == filename
        ),
        None,
    )
    target_id = existing.file_id if existing is not None else (file_id or mint_id("file"))
    try:
        model, _receipt = wiki_commands.apply_command(
            model,
            wiki_commands.PutFile(
                owner_page_id=page_id,
                filename=filename,
                media_type=media_type,
                size=size,
                sha256=sha256,
                file_id=target_id,
                storage="objects",
                ref=dict(ref),
            ),
        )
    except CommandRejected as exc:
        raise SessionError(f"引用文件写入被拒绝（{filename}）：{exc}") from exc
    save_model(space, model, page_paths=page_paths, blobs={})
    return {
        "file_id": target_id,
        "sha256": sha256,
        "size": size,
        "updated": existing is not None,
        "storage": "objects",
        "ref": dict(ref),
    }


def restore_object(
    space: SpaceRef,
    *,
    page_id: str,
    file_id: str,
    payload: bytes,
) -> dict[str, Any]:
    """按 manifest **声明摘要**把输入字节写回 Page 自持对象区（显式修复入口）。

    - `verify_files=False` 的宽松 load：对象损坏/缺失不阻断定位；
    - 只接受 `storage=objects` 且非 ref 的条目；
    - 输入字节必须与 manifest 声明的 `sha256`/`size` 一致，否则拒绝且不动原对象；
    - 写入走 `objects.put(..., sha256=声明, overwrite=True)`（写路径审计）。
    """

    from arca_wiki.adapters.filesystem import objects as wiki_objects

    space = require_space(space)
    model, page_paths, errors, _notices = load_model_lenient(space, verify_files=False)
    if model is None:
        detail = "; ".join(f"{item.code}: {item.message}" for item in errors[:5])
        raise SessionError(f"Space 物理树不可用，无法定位待恢复文件：{detail}")
    page_rel = page_paths.get(page_id)
    if page_rel is None:
        raise SessionError(f"Page 没有物理落点：{page_id}")
    record = model.files.get(file_id)
    if record is None:
        raise SessionError(f"文件中不存在：{file_id}")
    if record.owner_page_id != page_id:
        raise SessionError(
            f"文件 {file_id} 不属于页 {page_id}（owner={record.owner_page_id}）"
        )
    if getattr(record, "ref", None) is not None:
        raise SessionError(f"ref 条目不是本地字节，无法 restore：{file_id}")
    if getattr(record, "storage", "") != "objects":
        raise SessionError(
            f"restore 只支持 storage=objects 的对象条目：{file_id}（storage={getattr(record, 'storage', '')!r}）"
        )
    digest = hashlib.sha256(payload).hexdigest()
    if digest != record.sha256 or len(payload) != record.size:
        raise SessionError(
            f"输入字节与 manifest 声明不符（声明 {record.sha256[:12]}/{record.size}B，"
            f"输入 {digest[:12]}/{len(payload)}B）；拒绝恢复，原对象未改动"
        )
    try:
        wiki_objects.put(
            str(space.root), page_rel, payload, sha256=record.sha256, overwrite=True
        )
    except Exception as exc:  # PathGuardError / 其它写路径拒绝
        raise SessionError(f"对象写回失败：{exc}") from exc
    return {
        "page_id": page_id,
        "file_id": file_id,
        "sha256": record.sha256,
        "size": record.size,
    }


def page_file_record(space: SpaceRef, *, page_id: str, filename: str) -> Any:
    """某页上同名 File 记录（没有返回 None；只读）。"""

    model, _page_paths = load_model(space)
    return next(
        (
            record
            for record in model.files.values()
            if record.owner_page_id == page_id and record.filename == filename
        ),
        None,
    )


def owner_page_id(
    space: SpaceRef, page_paths: Mapping[str, str], target: Path
) -> str | None:
    """按物理落点反查 PageId。"""

    relative = rel_posix(require_space(space).root, target)
    return next((page_id for page_id, path in page_paths.items() if path == relative), None)


def write_immutable(space: SpaceRef, relative: str, payload: bytes) -> Path:
    """**只创建一次**地写一个文件。

        用于归档切片：同版本二次写必拒（不可变链），而不是「静默覆盖」。写在 `files/` 下的
        子目录里（如 `files/archive/v1.json`）：这不是受管 File（不进 `manifest.json`），
        承载层扫描对 `files/` 的子目录显式跳过，因此既不报 `file_unregistered`，也不会被
        全量物化的 prune 逻辑当成受管产物删除。
    """

    try:
        guarded = wiki_fsops.write_guarded(
            str(require_space(space).root), relative, payload, if_match_sha256=wiki_fsops.MATCH_ABSENT
        )
    except wiki_fsops.PathGuardError as exc:
        if exc.code == wiki_fsops.E_REVISION_CONFLICT:
            raise ArchiveConflict(
                f"切片已存在，拒绝覆盖（归档切片不可变）：{relative}"
            ) from exc
        raise SessionError(f"切片写入被拒绝（{exc.code}）：{relative}（{exc.message}）") from exc
    except OSError as exc:
        raise SessionError(f"切片写入失败：{relative}（{exc}）") from exc
    return Path(guarded.path)


def snapshot_subtree(
    space: SpaceRef,
    *,
    page_id: str,
    label: str,
    trigger: str = "archive",
) -> dict[str, Any]:
    """对 `<page_id>` 子树计算一次**纯锚点**（version-chain M1-C1 垫片）。

        账本与对象池已退役（01 §2.6）：本函数只做语义投影 + 锚点计算
        （`load_space_model` + `snapshot_document` + `subtree_scope`，**零 I/O 到对象池**），
        返回的 `snapshot_id` 是快照文档摘要派生的锚点；切片据此可复算语义，但**不再**有
        账本行可解析（旧实现写入 ledger，现已删除）。

        `seq` 固定为 `0`：账本已退役，保留该键仅为回执/切片字段形状兼容（M3 到期删除本垫片）。

        签名与返回键与旧实现一致：`snapshot_id / semantic_hash / scope / seq /
        document_digest / files / pages`。`label` 仅为签名兼容保留（旧实现写入账本 label，
        账本退役后不再使用）。
    """

    space = require_space(space)
    try:
        model = wiki_backend.load_space_model(str(space.root))
        document = snapshot_document(
            model,
            trigger=trigger,
            scope=normalize_scope(subtree_scope(page_id)),
        )
    except SnapshotError as exc:
        raise SessionError(f"子树快照被拒绝（{page_id}）：{exc}") from exc
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise SessionError(f"子树快照被拒绝（{page_id}）：{exc.message}{suffix}") from exc
    return {
        "snapshot_id": document.snap_id,
        "semantic_hash": document.semantic_hash,
        "scope": document.scope,
        "seq": 0,
        "document_digest": document.document_digest,
        "files": len(document.semantics.get("files") or ()),
        "pages": len(document.semantics.get("pages") or ()),
    }
