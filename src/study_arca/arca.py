"""arca / Space / Project 业务操作（wiki 操作的业务组合）。

发现链 + 身份双轨）、§2.6 L2（arca 业务层 = wiki 操作层的业务组合绑定，永不直接触物理
层）、§2.9（Project 只建最小根页；旧式逻辑子树模板不再生成）。

依赖纪律（§2 分层铁律）：

- 只经 **arca_wiki 的公开 Python API** 触达底座（`adapters.filesystem.backend` +
  `core.space.commands`），**不走子进程调 `aw` CLI**，也不 import `arca_forge`；
- arca 只记成员短名 + 相对路径，不复制 Space 内部状态（§2.2 arca 规则 4）。

写入形态：本模块是唯一写 arca/space/project 的位置；引用解析与只读标记在
:mod:`study_arca.refs`。全部函数返回可 JSON 序列化的 payload，CLI 只负责打印。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from arca_wiki.adapters.filesystem import backend as wiki_backend
from arca_wiki.adapters.filesystem.errors import AdapterRejected
from arca_wiki.adapters.filesystem.layout import PAGE_META_NAME
from arca_wiki import fsops as wiki_fsops
from arca_wiki.core.identity.ids import mint_id, validate_space_id
from arca_wiki.core.space import commands as wiki_commands

from . import refs
from .refs import (
    ARCA_META_NAME,
    ARCA_SCHEMA,
    PROJECT_RECORD_NAME,
    PROJECT_SCHEMA,
    ArcaRef,
    ProjectRef,
    RefError,
    SpaceMember,
    SpaceRef,
)
from . import blob_policy, blob_transport, version_control

__all__ = [
    "ArcaError",
    "SPACE_ROOT_PAGE_ID",
    "create_space",
    "init_arca",
    "list_projects",
    "new_project",
    "space_dir_for",
]


SPACE_ROOT_PAGE_ID = "page_root"


HOME_SPACE_NAME = "home"


class ArcaError(Exception):
    """arca 业务操作被拒绝（领域错误，CLI 层转成 `ProjectError` 的退出码口径）。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_json_atomic(path: Path, payload: Any) -> None:
    """先写 `*.tmp` 再 `os.replace`。

        为什么：`project new` 的 record 是「项目存在」的唯一判据——半截 JSON 会让项目在
        `project list` 里变成「坏记录」而不是「不存在」，比彻底没有更难收拾。
        tmp 与目标同目录（同卷），`os.replace` 在单机上是一条改名，失败即旧态不变。
    """

    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _visible_entries(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(entry.name for entry in root.iterdir() if not entry.name.startswith("."))


def _write_arca_meta(arca: ArcaRef) -> Path:
    """整文件重写 `arca.json`：保留首次创建时间，刷新 `updated_at`。

        出处： 时序语义（`created_at` 首建后不变 / `updated_at` 随写入刷新）。
    """

    path = arca.root / ARCA_META_NAME
    payload = arca.to_dict()
    now = _now_iso()
    payload["created_at"] = arca.created_at or now
    payload["updated_at"] = now
    _write_json(path, payload)
    return path


def _space_id_for(short_name: str) -> str:
    """Space 短名 → `space_id`。"""

    slug = wiki_fsops.slugify_title(short_name)
    if not slug:
        import hashlib

        slug = "s" + hashlib.sha256(short_name.encode("utf-8")).hexdigest()[:8]
    try:
        return validate_space_id(f"space_{slug}")
    except Exception as exc:
        raise ArcaError(f"space_id 非法（{short_name!r} → space_{slug}）：{exc}") from exc


def _init_space_dir(root: Path, short_name: str, *, force: bool = False) -> SpaceRef:
    """调 arca_wiki 的 `init_space` 建 Space 布局（`.wiki/space.json` + 根页）。"""

    root.mkdir(parents=True, exist_ok=True)
    try:
        meta = wiki_backend.init_space(
            str(root),
            space_id=_space_id_for(short_name),
            root_page_id=SPACE_ROOT_PAGE_ID,
            force=force,
        )
    except AdapterRejected as exc:
        hints = "；".join(exc.hints) if getattr(exc, "hints", ()) else ""
        suffix = f"（提示：{hints}）" if hints else ""
        raise ArcaError(f"Space 初始化被拒绝（{root}）：{exc.message}{suffix}") from exc
    except OSError as exc:
        raise ArcaError(f"Space 初始化失败（{root}）：{exc}") from exc
    return SpaceRef(root=root, space_id=meta.space_id, short_name=short_name)


def _usable_model(space: SpaceRef) -> Any:

    result = wiki_backend.load_space(
        str(space.root),
        catalog_write=True,
        allow_hardlinks=blob_transport.hardlinks_criterion(space),
    )
    if result.model is None or result.errors:
        detail = "; ".join(f"{item.code}: {item.message}" for item in result.errors[:5])
        raise ArcaError(f"Space 物理树不可用（{space.root}）：{detail}")
    return result


def init_arca(
    directory: str | Path,
    *,
    name: str | None = None,
    space: str | None = None,
    force: bool = False,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """显式创建 arca（§2.2 arca 规则 1）：目录 + `arca.json`，**默认不建任何 Space**。

    操作解耦（SF-1）：arca 只是容器，`members: []`；Space 由 `sa space create` 显式创建
    （不变式是「arca 先有 Space 才能建项目」，不是「arca 必须带 home」）。

    - `space=<短名>`（CLI `--space`）：一次性显式创建首个 Space 并登记——便利参数，
      不引入任何默认/假语义；
    - 显式成员制：members 只登记短名 + 相对路径；
    - 身份固定：已是 arca 时拒绝改写 `arca_id`；`--force` 只补齐 `arca.json` 与
      **已登记成员**的缺失目录，**不补建/复活 `home`**（旧 arca 的 `home` 仅作历史兼容，
      见 :func:`study_arca.refs.resolve_space` 的兜底规则）；
    - 回执用 `spaces`（已登记 Space 列表，可为空）取代旧的 `home_space`；旧 arca 仍登记
      `home` 时额外附 `home_space` 以兼容历史脚本。
    """

    root = Path(directory)
    if root.exists() and not root.is_dir():
        raise ArcaError(f"目标不是目录：{root}")

    meta_path = root / ARCA_META_NAME
    existing: ArcaRef | None = None
    if meta_path.is_file():
        try:
            existing = refs.read_arca_meta(root)
        except RefError as exc:
            raise ArcaError(f"既有 {ARCA_META_NAME} 不可读，拒绝覆盖：{exc}") from exc

        arca_id = refs.parse_arca_id(name) if name else existing.arca_id
        display_name = (name or existing.name).strip()
        if existing.arca_id != arca_id:
            raise ArcaError(
                f"目录已是 arca（{existing.arca_id}），拒绝改写身份为 {arca_id}"
                "（--force 也不改写 arca_id）"
            )
        if not force:
            raise ArcaError(f"目录已是 arca（{existing.arca_id}）；重建/补齐请显式 --force")
    else:
        arca_id = refs.parse_arca_id(name or root.name)
        display_name = (name or root.name).strip()
    if not display_name:
        raise ArcaError("arca 需要一个非空名字（--name 或目录名）")

    conflicts = [entry for entry in _visible_entries(root) if entry != ARCA_META_NAME]
    if conflicts and not force and existing is None:
        preview = ", ".join(conflicts[:5]) + ("…" if len(conflicts) > 5 else "")
        raise ArcaError(
            f"目标目录已有 {len(conflicts)} 个既有条目（{preview}）；"
            "确认要把该目录当 arca 根请显式 --force"
        )

    root.mkdir(parents=True, exist_ok=True)
    members = list(existing.members) if existing is not None else []
    if existing is not None:
        # --force 只补齐「已登记成员」的缺失目录；home 是历史兼容项，故意跳过——
        # 补建它等于复活一个没有业务语义的 Space（SF-1 的 A 层裁定）。
        for member in members:
            if member.name == HOME_SPACE_NAME:
                continue
            member_root = root / member.path
            if not (member_root / refs.SPACE_META_REL).is_file():
                _init_space_dir(member_root, member.name)
    if space is not None:
        short_name = refs.normalize_short_name(space)
        member = next((item for item in members if item.name == short_name), None)
        target = root / (member.path if member is not None else short_name)
        meta_file = target / refs.SPACE_META_REL
        existing_space_id = refs.space_id_at(target)
        intended_space_id = _space_id_for(short_name)
        if meta_file.is_file() and existing_space_id is None:
            raise ArcaError(
                f"目标目录的 {refs.SPACE_META_REL.as_posix()} 存在但不可读（{target}）；"
                "拒绝在损坏的 Space 上重写身份——请先核对/修复该文件（必要时重命名留存），"
                "或换一个 --space 短名/落点"
            )
        if existing_space_id is not None and existing_space_id != intended_space_id:
            raise ArcaError(
                f"目标目录已是另一个 Space（{existing_space_id}，而短名 {short_name} 对应 "
                f"{intended_space_id}）；--space 不会改写既有 Space 的身份，"
                "请换 --space 值，或改用 `sa space create --path`"
            )
        if existing_space_id is None:
            # 身份冲突已经在上方先拒，这里把 --force 透传给 wiki init（脏目录场景）
            _init_space_dir(target, short_name, force=force)
        if member is None:
            members.append(SpaceMember(name=short_name, path=Path(short_name).as_posix()))
    arca = ArcaRef(
        root=root,
        arca_id=arca_id,
        name=existing.name if existing is not None else display_name,
        members=tuple(members),
        created_at=existing.created_at if existing is not None else None,
    )
    written = _write_arca_meta(arca)
    spaces: list[dict[str, Any]] = []
    for member in arca.members:
        member_root = arca.root / member.path
        space_id = refs.space_id_at(member_root)
        if space_id is not None:
            refs.register_space_in_cache(member.name, member_root, path=cache_path)
        spaces.append(
            {
                "short_name": member.name,
                "space_ref": str(member_root.resolve()),
                "space_id": space_id,
            }
        )
    payload: dict[str, Any] = {
        "status": "committed",
        "command": "arca init",
        "arca_id": arca.arca_id,
        "name": arca.name,
        "arca_ref": str(root.resolve()),
        "arca_meta": str(written.resolve()),
        "members": [member.to_dict() for member in arca.members],
        "spaces": spaces,
    }
    home = next((item for item in spaces if item["short_name"] == HOME_SPACE_NAME), None)
    if home is not None:
        # 兼容字段：仅旧 arca 仍登记 home 时附上（新 arca 不再有 home）
        payload["home_space"] = dict(home)
    return payload


def space_dir_for(arca: ArcaRef, short_name: str, path: str | Path | None = None) -> Path:
    """Space 落点：显式路径或 `<arca>/<short_name>`；必须在 arca 根内（成员要相对路径）。"""

    target = Path(path) if path is not None else arca.root / short_name
    resolved = target.resolve()
    arca_root = arca.root.resolve()
    if resolved != arca_root and arca_root not in resolved.parents:
        raise ArcaError(
            f"Space 目录必须位于 arca 根内（{arca_root}）：{resolved}"
            "；arca 成员只登记相对路径，散装 Space 由本机短名缓存收留（不在本批）"
        )
    return resolved


def create_space(
    arca_ref: str | Path | ArcaRef | None,
    *,
    name: str,
    path: str | Path | None = None,
    force: bool = False,
    cache_path: Path | None = None,
    start: Path | None = None,
) -> dict[str, Any]:
    """建 Space 目录（wiki `init_space`）+ 登记 arca.json members + 本机短名缓存。"""

    arca = arca_ref if isinstance(arca_ref, ArcaRef) else refs.resolve_arca(arca_ref, start=start)
    short_name = refs.normalize_short_name(name)
    if arca.member(short_name) is not None:
        raise ArcaError(
            f"arca（{arca.arca_id}）已登记同名 Space：{short_name}"
        )

    target = space_dir_for(arca, short_name, path)
    meta_path = target / refs.SPACE_META_REL
    if meta_path.is_file():
        existing_meta = refs.space_id_at(target) or "未知 space_id"
        intended_id = _space_id_for(short_name)
        if existing_meta != intended_id:


            raise ArcaError(
                f"目标目录已是另一个 Space（{existing_meta}，而短名 {short_name} 对应 {intended_id}）；"
                "--force 不会改写既有 Space 的身份，请换 --name 或 --path"
            )
        if not force:
            raise ArcaError(
                f"目标目录已是该 Space（{existing_meta}），无需重建；"
                "确需重写 Space 必需文件请显式 --force"
            )
    space = _init_space_dir(target, short_name, force=force)
    member = SpaceMember(name=short_name, path=Path(target).relative_to(arca.root.resolve()).as_posix())
    arca = ArcaRef(
        root=arca.root,
        arca_id=arca.arca_id,
        name=arca.name,
        members=arca.members + (member,),
        created_at=arca.created_at,
    )
    _write_arca_meta(arca)
    cache_file = refs.register_space_in_cache(short_name, target, path=cache_path)
    return {
        "status": "committed",
        "command": "space create",
        "short_name": short_name,
        "space_id": space.space_id,
        "space_ref": str(target),
        "arca_id": arca.arca_id,
        "arca_ref": str(arca.root.resolve()),
        "cache": str(cache_file),
        "member": member.to_dict(),
    }


def _project_slug(title: str, slug: str | None) -> str:
    """project_id 的 slug 部分（显式 > 标题派生；非 ASCII 走稳定短哈希）。"""

    raw = (slug or wiki_fsops.slugify_title(title) or refs.slugify(title)).strip().lower()
    return raw


def _project_id_for(title: str, slug: str | None, date: datetime) -> str:
    raw = _project_slug(title, slug)
    candidate = f"p-{date:%Y%m%d}-{raw}"
    if not refs.PROJECT_ID_RE.match(candidate):
        raise ArcaError(
            f"project_id 非法：{candidate!r}（应为 p-YYYYMMDD-<小写 slug>；用 --slug 指定 ASCII 短名）"
        )
    return candidate


def _suggest_project_slug(
    space: SpaceRef, title: str, slug: str | None, date: datetime, *, limit: int = 9
) -> str | None:
    """同日重名时给出一个可用的 `-N` 后缀建议。

        口径：**保持拒绝建项目，只把建议写进报错**——静默递增会让「同一天又建了一个同名
        项目」变成不可见事件（两个 p-20261201-demo 谁是谁？）。建议值让用户一键改用。
    """

    base = _project_slug(title, slug)
    for index in range(2, limit + 2):
        candidate = f"{base}-{index}"
        if not refs.PROJECT_ID_RE.match(f"p-{date:%Y%m%d}-{candidate}"):
            continue
        if not (space.root / f"p-{date:%Y%m%d}-{candidate}").exists():
            return candidate
    return None


def new_project(
    space_ref: str | Path | SpaceRef | None,
    *,
    title: str,
    slug: str | None = None,
    date: datetime | None = None,
    start: Path | None = None,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """建项目 = 最小根页（wiki Page）+ `__record__.json`（`sa.project/1`）。

    **不建旧式逻辑子树模板**；**不写 kind 字段**（kind 概念已移除）。

    版本链（M2）：项目**强制** git 化——`git init` + 基线提交 + `.gitignore` +
    `core.hooksPath`，不可关闭；缺 git 是硬错误。
    """

    try:
        version_control.require_git()
    except version_control.VersionControlError as exc:
        raise ArcaError(str(exc)) from exc

    space = space_ref if isinstance(space_ref, SpaceRef) else refs.resolve_space(
        space_ref, start=start, cache_path=cache_path
    )
    if space.space_id is None:
        space = SpaceRef(root=space.root, space_id=refs.space_id_at(space.root), short_name=space.short_name)
    display_title = (title or "").strip()
    if not display_title:
        raise ArcaError("项目标题不能为空（--title）")

    stamp = date or datetime.now()
    project_id = _project_id_for(display_title, slug, stamp)
    project_root = space.root / project_id
    if project_root.exists():
        suggestion = _suggest_project_slug(space, display_title, slug, stamp)
        hint = (
            f"同日重名请显式换 slug（例如 `--slug {suggestion}`）"
            if suggestion
            else "同日重名请显式换 slug（--slug）"
        )
        raise ArcaError(
            f"项目已存在：{project_root}；{hint}——不自动递增："
            "两个同名项目必须由人区分身份（§2.2 身份双轨，slug 是人给的业务短名）"
        )

    loaded = _usable_model(space)
    page_id = mint_id("page")
    try:
        model, receipt = wiki_commands.apply_command(
            loaded.model,
            wiki_commands.CreatePage(
                parent_id=loaded.model.root_page_id,
                title=display_title,
                page_id=page_id,
                content="",
            ),
        )
        page_paths = dict(loaded.page_paths)
        page_paths[page_id] = project_id
        wiki_backend.save_space(
            model,
            str(space.root),
            page_paths=page_paths,
            allow_hardlinks=blob_transport.hardlinks_criterion(space),
        )
    except AdapterRejected as exc:
        raise ArcaError(f"项目根页创建被拒绝：{exc.message}") from exc

    record = {
        "schema": PROJECT_SCHEMA,
        "project_id": project_id,
        "name": display_title,
        "space_id": space.space_id,
        "root_page_id": page_id,
        "created_at": _now_iso(),
        "legacy": False,
        # blob 分发模式（blob-transport B2）：默认 local（对象区不进 git）
        "blob_transport": blob_transport.DEFAULT_MODE,
        # 版本链（M2）：阈值闸门的项目级配置（默认 1 MiB）
        "git": {
            "large_text_threshold_bytes": blob_policy.DEFAULT_LARGE_TEXT_THRESHOLD,
        },
    }
    record_path = project_root / PROJECT_RECORD_NAME
    try:
        _write_json_atomic(record_path, record)
    except OSError as exc:
        rollback = _rollback_page(space, page_id)
        raise ArcaError(
            f"项目 record 写入失败（{exc}）；根页已创建的清理：{rollback}"
            "（口径：先建页后写 record——失败绝不留孤儿 record；"
            "根页清理失败时请按 page_id 人工核对）"
        ) from exc

    # 强制项目 git + 基线提交（不可关闭）。失败时回滚到「什么都没有」，不留半套项目。
    try:
        git_report = version_control.ensure_project_git(
            project_root, message=f"chore: 初始化项目 {project_id}"
        )
    except version_control.VersionControlError as exc:
        shutil.rmtree(project_root, ignore_errors=True)
        rollback = _rollback_page(space, page_id)
        raise ArcaError(
            f"项目 git 初始化失败（{exc}）；根页清理：{rollback}。"
            "版本链强制依赖 git，请修复 git 后重试"
        ) from exc

    return {
        "status": "committed",
        "command": "project new",
        "project_id": project_id,
        "name": display_title,
        "space_id": space.space_id,
        "space_ref": str(space.root),
        "project_ref": str(project_root),
        "root_page_id": page_id,
        "record": str(record_path.resolve()),
        "git": git_report,
    }


def _rollback_page(space: SpaceRef, page_id: str) -> str:
    """尽力撤销一次刚建的根页（失败路径专用）：`RemovePage` + `save(prune=True)`。

    为什么用 prune：新页的 `__page__.json`/`__index__.md` 已在盘上，不 prune 的话目录还在，
    下次同名 `project new` 会误报「项目已存在」。prune 只删固定布局里的受管文件名
    （不碰用户文件；有用户文件的目录 rmdir 失败会留目录 + `prune_failed` 提示）。
    """

    try:
        loaded = _usable_model(space)
        model, _receipt = wiki_commands.apply_command(
            loaded.model, wiki_commands.RemovePage(page_id=page_id)
        )
        page_paths = {
            key: value for key, value in loaded.page_paths.items() if key != page_id
        }
        wiki_backend.save_space(
            model,
            str(space.root),
            page_paths=page_paths,
            prune=True,
            allow_hardlinks=blob_transport.hardlinks_criterion(space),
        )
    except Exception as exc:  # noqa: BLE001
        return f"失败（{type(exc).__name__}: {exc}），page_id={page_id} 可能残留"
    return "成功"


def list_projects(
    space_ref: str | Path | SpaceRef | None,
    *,
    start: Path | None = None,
    cache_path: Path | None = None,
    verify_files: bool = True,
    deep: bool = False,
) -> dict[str, Any]:
    """列出 Space 内带 `__record__.json` 的项目（只读；按 project_id 排序）。

        ``verify_files=False``：纯只读清单（`project list` / 视图）跳过逐文件哈希回读
        ；结构错误、sidecar 统计不受影响。写路径与体检保持默认 True。

        ``deep``：强制逐文件重哈希，忽略 `.wiki/catalog.json` 的 stat 命中。
        回执的 `file_verify` 如实给出 `skipped` / `catalog` / `full` 与 `hash_at` 窗口。

        侧车约定：

        - **`__record__.json` 与 `.templates/` 是项目 Page 目录里允许的非 Page 条目**。前者已在
          承载层 `KNOWN_PAGE_ENTRIES` 中，**不再**产生 `page_dir_unexpected_entry`；后者被点号
          规则跳过——预期侧车噪声实测为 0。本函数仍如实分类并计数（`notices.expected_sidecar` /
          `notices.unexpected`），而不是假装看不见或让噪声无界增长；
        - **快照不含 `__record__.json`**（它不是 Page 结构对象，语义投影只含 pages/files/relations/
          aliases）：从快照还原出来的项目目录**没有** record，`project_id` 与 record 由 arca 层
          受管重建（§2.2 身份双轨：project_id 归 arca 管）——这是显式约定，不是「碰巧没删」；
        - **删 Page 场景**：record 还在、__page__.json 已没 → 该目录下次 `load_space` 报
          `missing_page_meta`（整棵 Space 不可用）。本函数在**不依赖可用模型**的前提下把这种
          孤儿 record 列出来（`orphans[].kind = record_without_page`），并给出恢复路径；
          record 指向的 `root_page_id` 不在 Page 树里时同样报告（`root_page_missing`）。
    """

    space = space_ref if isinstance(space_ref, SpaceRef) else refs.resolve_space(
        space_ref, start=start, cache_path=cache_path
    )
    rows: list[dict[str, Any]] = []
    orphans: list[dict[str, Any]] = []
    expected_sidecar: list[dict[str, str]] = []
    unexpected_notices: list[dict[str, str]] = []
    structure_errors: list[dict[str, str]] = []
    model = None
    verify_summary: dict[str, Any] | None = None
    if space.root.is_dir():
        loaded = wiki_backend.load_space(
            str(space.root),
            verify_files=verify_files,
            deep=deep,
            catalog_write=True,
            allow_hardlinks=blob_transport.hardlinks_criterion(space),
        )
        model = loaded.model
        verify_summary = loaded.file_verify
        for notice in loaded.notices:
            row = {"code": notice.code, "subject": notice.subject, "message": notice.message}
            if notice.code == "page_dir_unexpected_entry" and _is_sidecar_subject(notice.subject):
                expected_sidecar.append(row)
            else:
                unexpected_notices.append(row)
        structure_errors = [
            {
                "code": item.code,
                "message": item.message,
                "object_id": getattr(item, "object_id", "") or "",
            }
            for item in loaded.errors
        ]
        for entry in sorted(space.root.iterdir(), key=lambda item: item.name):
            record_path = entry / PROJECT_RECORD_NAME
            if not entry.is_dir() or not record_path.is_file():
                continue
            try:
                record = refs.read_project_record(entry)
            except RefError as exc:

                print(
                    f"[WARN] 跳过无法读取的项目记录：{record_path}（{exc}）",
                    file=sys.stderr,
                )
                continue
            root_page_id = record.get("root_page_id")
            page_present = (entry / PAGE_META_NAME).is_file()
            root_ok = bool(
                page_present
                and model is not None
                and isinstance(root_page_id, str)
                and root_page_id in model.pages
            )
            rows.append(
                {
                    "project_id": record.get("project_id"),
                    "name": record.get("name"),
                    "root_page_id": root_page_id,
                    "created_at": record.get("created_at"),
                    "legacy": bool(record.get("legacy", False)),
                    "legacy_status": record.get("legacy_status"),
                    "lifecycle": record.get("lifecycle"),
                    "project_ref": str(entry),
                    "page_present": page_present,
                    "root_page_ok": root_ok,
                }
            )
            if not page_present:
                orphans.append(
                    {
                        "kind": "record_without_page",
                        "path": str(record_path),
                        "project_dir": str(entry),
                        "hint": (
                            "项目 Page 已不存在：删掉该 __record__.json（项目作废）或恢复 __page__.json/"
                            "Page（目录里有非受管条目时承载层会报 missing_page_meta，整棵 Space 不可用）"
                        ),
                    }
                )
            elif model is not None and not root_ok:
                orphans.append(
                    {
                        "kind": "root_page_missing",
                        "path": str(record_path),
                        "project_dir": str(entry),
                        "root_page_id": root_page_id,
                        "hint": "record 指向的根页不在 Page 树中：手工改 root_page_id 或重建项目",
                    }
                )
    for orphan in orphans:
        print(
            f"[WARN] 孤儿项目记录（{orphan['kind']}）：{orphan['path']}；{orphan['hint']}",
            file=sys.stderr,
        )
    for notice in unexpected_notices:
        print(
            f"[WARN] 项目 Page 目录里有预期外的条目（{notice['code']}）："
            f"{notice['subject']}（侧车白名单：{sorted(refs.SIDECAR_ENTRIES)}）",
            file=sys.stderr,
        )
    return {
        "status": "ok",
        "command": "project list",
        "space_ref": str(space.root),
        "space_id": space.space_id,
        "count": len(rows),
        "projects": rows,
        "orphans": orphans,
        "sidecar_whitelist": sorted(refs.SIDECAR_ENTRIES),
        "notices": {
            "expected_sidecar": expected_sidecar,
            "unexpected": unexpected_notices,
        },
        "structure_errors": structure_errors,
        "file_verify": (verify_summary or {}).get(
            "mode", "skipped" if not verify_files else "full"
        ),
        "file_verify_detail": verify_summary,
    }


def _is_sidecar_subject(subject: str) -> bool:
    """notice 的 subject 是否指向预期侧车条目（`<项目目录>/__record__.json` 之类）。"""

    if not subject:
        return False
    parts = subject.replace("\\", "/").split("/")
    return len(parts) >= 2 and parts[-1] in refs.SIDECAR_ENTRIES
