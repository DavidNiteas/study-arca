"""`sa app publish`：把当前构建里 `publish=true` 的产物提升为 app session 根页的受管 File。

裁定（A3 工单 / 01 §6.4 R2）：

- 只发布 `artifacts[].publish=true`；`publish_as` 扁平文件名（契约层已校验，本模块
  再守一道，防「构造旁路」绕过校验）；
- 源字节**必须**来自 `__cache__/<app_id>/<artifacts[].path>`：`resolve()` 后仍在缓存内、
  且源本身不是重解析点（symlink/junction），拒绝从 session 其它位置偷字节；
- 落盘**唯一入口** :func:`study_arca.managed_write.put_managed_file`，目标页固定为
  app session 自己的根页（owner page，不允许指定他页）；
  - 二进制 / `.svg` → 对象区（`storage=objects`，字节不进 git）；
  - 文本（`.json/.md/.csv` 等）→ `__files__/`（成为**待提交变更**——R2 裁定，正常）；
- `--dry-run`：只算分类与目标名，不写盘；
- 部分失败 → `status="partial"` + 已发布列表（**不回滚**）；
- 回执：`{status, page_id, manifest_path, published, skipped, failed, dry_run}`。

`sa` 不自动 commit：文本产物留在工作树，由人决定何时提交。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import arca_wiki.adapters.filesystem.layout as wiki_layout

from .. import managed_write
from ..entity.page import DEFAULT_MEDIA_TYPE, MEDIA_TYPES
from ..errors import SessionError
from ..project import ProjectError
from . import runtime as _runtime
from .contract import RESERVED_PUBLISH_AS, AppContract

MANIFEST_NAME = wiki_layout.FILES_MANIFEST_NAME


class AppPublishError(RuntimeError):
    """发布前置条件不满足（缺 capability / 缓存或产物路径不安全 / 无 Page 落点）。"""


def _guard_publish_as(value: Any, label: str) -> str:
    """扁平文件名护栏（契约层之外的**旁路防线**）。"""

    if not isinstance(value, str) or not value:
        raise AppPublishError(f"{label}.publish_as 缺失或非法：{value!r}")
    if "/" in value or "\\" in value:
        raise AppPublishError(f"{label}.publish_as 必须是扁平文件名：{value!r}")
    if value in (".", ".."):
        raise AppPublishError(f"{label}.publish_as 不能是 {value!r}")
    if value.casefold() in RESERVED_PUBLISH_AS:
        raise AppPublishError(
            f"{label}.publish_as 命中保留名：{value!r}"
            f"（保留 {sorted(RESERVED_PUBLISH_AS)}）"
        )
    return value


def _media_type(artifact: Any) -> str:
    if artifact.media_type:
        return str(artifact.media_type)
    suffix = Path(artifact.path).suffix.lower()
    return MEDIA_TYPES.get(suffix, DEFAULT_MEDIA_TYPE)


def _guard_cache(cache: Path) -> None:
    for candidate in (cache.parent, cache):
        link_like = candidate.exists() or candidate.is_symlink()
        if link_like and _runtime.is_reparse_link(candidate):
            raise AppPublishError(
                f"拒绝从重解析点（symlink/junction）缓存发布：{candidate}"
            )


def _page_context(session: Any) -> tuple[Any, str, str]:
    """`(space, page_rel, page_id)`——发布目标固定为 session 自己的根页。"""

    project_ref = getattr(session, "project_ref", None)
    if project_ref is None:
        raise AppPublishError(
            "publish 需要 app session 归属一个项目（Page 落点不可解析）"
        )
    space = project_ref.space_ref
    root = Path(session.root).resolve()
    try:
        page_rel = root.relative_to(Path(space.root).resolve()).as_posix()
    except ValueError as exc:
        raise AppPublishError(
            f"session 根 {root} 不在 Space {space.root} 内：publish 无 Page 落点"
        ) from exc
    page_id = wiki_layout.page_id_of(str(Path(space.root).resolve()), page_rel)
    if not page_id:
        raise AppPublishError(
            f"session 根页不在 Page 树中（{page_rel}）：publish 无落点"
        )
    return space, page_rel, page_id


def _source_bytes(cache: Path, cache_resolved: Path, relative: str) -> bytes:
    target = cache / relative
    if _runtime.is_reparse_link(target):
        raise AppPublishError(f"产物源是重解析点（symlink/junction）：{relative}")
    try:
        resolved = target.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise AppPublishError(f"产物源不存在：{relative}（{exc}）") from exc
    if not resolved.is_relative_to(cache_resolved):
        raise AppPublishError(
            f"产物源逃出缓存目录：{relative} → {resolved}（只允许 __cache__ 内的字节）"
        )
    if not resolved.is_file():
        raise AppPublishError(f"产物源不是文件：{relative}")
    try:
        return resolved.read_bytes()
    except OSError as exc:
        raise AppPublishError(f"产物源不可读：{relative}（{exc}）") from exc


def run_publish(
    contract: AppContract,
    session: Any,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """发布 `publish=true` 的产物；返回回执（`status` ok / dry_run / partial / fail）。"""

    if not contract.has_publish:
        raise AppPublishError(
            f"{contract.app_id} 未声明 publish capability（capabilities 不含 publish）"
        )

    cache = _runtime.cache_dir(session, contract.app_id)
    _guard_cache(cache)
    cache_resolved = cache.resolve()
    space, page_rel, page_id = _page_context(session)

    published: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for artifact in contract.artifacts:
        if not artifact.publish:
            skipped.append({"artifact": artifact.path, "reason": "publish_false"})
            continue
        try:
            publish_as = _guard_publish_as(artifact.publish_as, artifact.path)
            payload = _source_bytes(cache, cache_resolved, artifact.path)
        except AppPublishError as exc:
            failed.append(
                {
                    "artifact": artifact.path,
                    "publish_as": artifact.publish_as,
                    "reason": str(exc),
                }
            )
            continue
        digest = hashlib.sha256(payload).hexdigest()
        media_type = _media_type(artifact)
        entry: dict[str, Any] = {
            "artifact": artifact.path,
            "publish_as": publish_as,
            "media_type": media_type,
            "sha256": digest,
            "size": len(payload),
        }
        if dry_run:
            try:
                plan = managed_write.plan_write(
                    space.root, page_rel, publish_as, payload
                )
            except (OSError, SessionError, ProjectError) as exc:
                failed.append(
                    {
                        "artifact": artifact.path,
                        "publish_as": publish_as,
                        "reason": str(exc),
                    }
                )
                continue
            entry.update(
                storage=plan.storage,
                classification=plan.classification.to_dict(),
                file_id=None,
                updated=None,
            )
            published.append(entry)
            continue
        try:
            result = managed_write.put_managed_file(
                space,
                page_id=page_id,
                filename=publish_as,
                payload=payload,
                media_type=media_type,
            )
        except (OSError, SessionError, ProjectError) as exc:
            failed.append(
                {
                    "artifact": artifact.path,
                    "publish_as": publish_as,
                    "reason": str(exc),
                }
            )
            continue
        entry.update(
            storage=result.get("storage"),
            file_id=result["file_id"],
            updated=result["updated"],
        )
        published.append(entry)

    if dry_run:
        status = "dry_run" if not failed else ("partial" if published else "fail")
    else:
        status = "fail" if failed and not published else ("partial" if failed else "ok")

    return {
        "status": status,
        "app_id": contract.app_id,
        "page_id": page_id,
        "manifest_path": str(Path(session.root) / wiki_layout.FILES_DIR / MANIFEST_NAME),
        "published": published,
        "skipped": skipped,
        "failed": failed,
        "dry_run": dry_run,
    }


__all__ = [
    "AppPublishError",
    "MANIFEST_NAME",
    "run_publish",
]
