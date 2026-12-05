"""模板的两级注册表（P3.0：从 `session/registry.py` 上提为级别无关的模板层）。

设计权威：`research/p2-session-design.md` §5.2（注册与使用）+ 01 §2.9.1 + 02 P3.0。

**两级目录**（近优先）：

```text
<project>/.templates/<template-id>.<version>.json    ← 项目级（仅本项目可用）
<arca>/templates/<template-id>.<version>.json        ← arca 级（全家族可用）
```

项目级目录名用 `.templates` 的原因（实现约束，非设计偏好）：Project 目录本身是 Space
里的一个 Page 目录，承载层把它的**每个可见子目录**都当作 Page 扫（缺 `page.json` 即
`missing_page_meta` 结构错误，整棵 Space 不可用）。点号开头的条目被底座扫描显式跳过，
因此项目级模板只能藏在点目录里；arca 根不是 Space，`templates/` 可以直接放。

- **注册** = 把合法模板 JSON 放进对应目录（校验骨架后落文件）；
- **查找顺序** = 项目级 → arca 级；项目级命中即止（近层完全遮蔽远层同名 id）；
- **版本共存** = 同 id 多版本并存，默认取最高版本；实例卡钉住版本号。

P3.0 增量（继承 / 组合 / 跨级引用）：

- `extends` 在**注册时**解析父模板（父必须已注册，先父后子），合并生效集并验骨架；
- `sub_template` 注册时若可解析则校验**跨级方向**（可解析但不合方向 → 拒），
  不可解析则只给 warning（前向声明允许；实例化时硬拒）；
- `inherited_sha256` = 解析时父模板**文件内容** sha256（不落盘，加载时重算）；
- `effective_sha256` = 实例卡钉住的语义摘要：无继承 = 本文件字节 sha256（P2.4 口径
  不变）；有继承 = 合并后生效语义的稳定序列化 sha256（父被 `--force` 覆盖 → 变）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .. import refs
from ..refs import ArcaRef, ProjectRef
from .errors import TemplateError
from .template import (
    MAX_INHERITANCE_DEPTH,
    VERSION_RE,
    Template,
    compose_feature,
    filename_for,
    latest_version,
    merge_templates,
    parse_extends,
    parse_filename,
    parse_template,
    validate_skeleton,
    validate_sub_template_direction,
    validate_template,
    version_key,
)

#: 模板目录名（层级 → 目录名）：项目级必须点号开头（Page 目录里的可见子目录会被当成页扫）
LEVEL_DIRNAMES = {"project": ".templates", "arca": "templates"}
#: 层级名（近 → 远）
LEVELS = ("project", "arca")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _effective_sha(template: Template, path: Path) -> str:
    """实例卡钉住的语义摘要（P3.0）：无继承无组合 = 文件字节；否则生效语义哈希。"""

    if template.extends is None and not template.features:
        return _sha256_file(path)
    return hashlib.sha256(template.effective_bytes()).hexdigest()


@dataclass(frozen=True)
class RegisteredTemplate:
    """一次查找结果：生效模板 + 来源层级 + 落点 + 两种摘要。

    - `sha256`：本模板**文件字节**摘要（落盘产物；`template register` 回执同款）；
    - `effective_sha256`：实例卡应钉住的**生效语义**摘要（P3.0 继承后与文件摘要可能不同）；
    - `depth`：继承层数（无继承 = 0）。
    """

    template: Template
    level: str
    path: Path
    sha256: str
    effective_sha256: str
    depth: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template.template_id,
            "version": self.template.version,
            "name": self.template.name,
            "source": self.level,
            "path": str(self.path),
            "extends": self.template.extends,
            "inherited_sha256": self.template.inherited_sha256,
            "sha256": self.sha256,
            "effective_sha256": self.effective_sha256,
            "depth": self.depth,
        }


def _read_template_file(path: Path) -> Template:
    """读一个模板文件并校验**文件名与内容一致**（P2.2 终修 P2-1）。"""

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TemplateError(f"模板文件不可读：{path}（{exc}）") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TemplateError(f"模板文件不是合法 JSON：{path}（{exc}）") from exc
    template = parse_template(data)
    parsed = parse_filename(path.name)
    if parsed is not None:
        file_id, file_version = parsed
        if template.template_id != file_id or template.version != file_version:
            raise TemplateError(
                f"模板文件名与内容不一致：{path.name}"
                f"（文件名 {file_id}@{file_version}，内容 {template.template_id}@{template.version}）；"
                "请改文件名或改内容里的 id/version"
            )
    return template


class TemplateRegistry:
    """项目级 + arca 级模板目录的统一视图。

    `arca` 缺省时按发现链（项目的祖先 `arca.json`）自动补；独立 Space（不在任何 arca
    内）则只有项目级。注册时可用 `level` 显式指定层。
    """

    def __init__(self, *, project: ProjectRef | None = None, arca: ArcaRef | None = None) -> None:
        if project is not None and not isinstance(project, ProjectRef):
            raise TemplateError(f"project 必须是 ProjectRef：{project!r}")
        if arca is not None and not isinstance(arca, ArcaRef):
            raise TemplateError(f"arca 必须是 ArcaRef：{arca!r}")
        if project is None and arca is None:
            raise TemplateError("模板注册表需要至少一个层级（项目级或 arca 级）")
        if arca is None and project is not None:
            arca = refs.find_ancestor_arca(project.root)
        self.project = project
        self.arca = arca

    # -- 目录 ---------------------------------------------------------------

    def level_dirs(self) -> list[tuple[str, Path]]:
        """`[(层级名, 目录)]`，近 → 远。"""

        dirs: list[tuple[str, Path]] = []
        if self.project is not None:
            dirs.append(("project", self.project.root / LEVEL_DIRNAMES["project"]))
        if self.arca is not None:
            dirs.append(("arca", self.arca.root / LEVEL_DIRNAMES["arca"]))
        return dirs

    def dir_for(self, level: str) -> Path:
        if level == "project":
            if self.project is None:
                raise TemplateError("注册表没有项目层级（项目级模板无处可放）")
            return self.project.root / LEVEL_DIRNAMES["project"]
        if level == "arca":
            if self.arca is None:
                raise TemplateError(
                    "注册表没有 arca 层级：项目不在任何 arca 内，请先 `sa arca init` 或显式给 arca"
                )
            return self.arca.root / LEVEL_DIRNAMES["arca"]
        raise TemplateError(f"未知层级：{level!r}（应为 {'/'.join(LEVELS)}）")

    # -- 查找（原始文件）----------------------------------------------------

    def _shadow_hint(self, template_id: str, version: str, *, current_index: int) -> str:
        """近层遮蔽提示：更远层有该 id@version 但被近层同 id 挡住时给出说明（P3-2）。"""

        levels = self.level_dirs()
        for level, directory in levels[current_index + 1 :]:
            if not directory.is_dir():
                continue
            if (directory / filename_for(template_id, version)).is_file():
                nearer = levels[current_index][0]
                return f"（{level} 层有 {version}，被 {nearer} 层同 id 遮蔽；请显式在 {level} 层操作或改名）"
        return ""

    def _locate(self, template_id: str, version: str | None = None) -> tuple[Template, str, Path]:
        """按近优先找**原始**模板文件（未合并继承）。"""

        if not isinstance(template_id, str) or not refs.TEMPLATE_ID_RE.match(template_id):
            raise TemplateError(f"模板 id 形态非法：{template_id!r}（应为 stp-/vtl-/tst-/ftl-/cmp-/ntl-<slug>）")
        if version is not None and not VERSION_RE.match(str(version)):
            raise TemplateError(f"模板 version 形态非法：{version!r}")

        searched: list[str] = []
        for index, (level, directory) in enumerate(self.level_dirs()):
            searched.append(f"{level}:{directory}")
            if not directory.is_dir():
                continue
            matches: list[tuple[Template, Path]] = []
            for path in sorted(directory.glob("*.json")):
                parsed = parse_filename(path.name)
                if parsed is None or parsed[0] != template_id:
                    continue
                matches.append((_read_template_file(path), path))
            if not matches:
                continue
            if version is not None:
                picked = [item for item in matches if item[0].version == str(version)]
                if not picked:
                    known = ", ".join(sorted(item[0].version for item in matches))
                    hint = self._shadow_hint(template_id, str(version), current_index=index)
                    raise TemplateError(
                        f"模板 {template_id} 在 {level} 层没有版本 {version}（已有：{known}）{hint}"
                    )
                template, path = picked[0]
            else:
                template, path = max(matches, key=lambda item: version_key(item[0].version))
            return template, level, path

        raise TemplateError(
            f"模板未注册：{template_id}"
            f"（已查 {'；'.join(searched)}；先定义再使用，01 §2.9.1）"
        )

    def _resolve(
        self,
        template: Template,
        *,
        stack: tuple[tuple[str, str], ...] = (),
        self_key: tuple[str, str] | None = None,
        min_level: str | None = None,
        strict_features: bool = True,
    ) -> tuple[Template, int]:
        """解析继承链 + 特征组合，返回（生效集, 继承层数）。检测成环与跨级别依赖。

        `min_level="arca"`（注册 arca 级模板时）：链上每个父模板/特征模板都必须解析到
        arca 层；只解析到 project 层 → 硬拒（arca 级模板必须自足于 arca 层，P2-1）。
        `strict_features=False`（注册期）：不可解析的特征只跳过展开，由
        :meth:`_check_features` 记 warning（前向声明允许；加载/实例化时硬拒）。
        """

        key = (template.template_id, template.version)
        if self_key is None:
            self_key = key
        effective = template
        depth = 0
        if template.extends is not None:
            parent_id, parent_version = parse_extends(template.extends)
            parent_key = (parent_id, parent_version)
            if parent_key == self_key or parent_key in stack:
                chain = " → ".join(
                    f"{item_id}@{item_version}"
                    for item_id, item_version in (stack + (key, parent_key))
                )
                raise TemplateError(f"模板继承成环：{chain}（extends 链不得循环）")
            parent_raw, parent_level, parent_path = self._locate(parent_id, parent_version)
            if min_level == "arca" and parent_level != "arca":
                raise TemplateError(
                    f"模板 {template.template_id}@{template.version} 注册在 arca 层，但继承的父模板 "
                    f"{parent_id}@{parent_version} 只解析到 {parent_level} 层；"
                    "arca 级模板必须自足于 arca 层——依赖的父/子模板须注册在 arca 级"
                )
            parent_effective, parent_depth = self._resolve(
                parent_raw,
                stack=stack + (key,),
                self_key=self_key,
                min_level=min_level,
                strict_features=strict_features,
            )
            effective = merge_templates(
                template, parent_effective, inherited_sha256=_sha256_file(parent_path)
            )
            # P2-1：extends 祖先链也进 effective 摘要（祖父被 --force 覆盖 → 孙实例漂移可检出）
            effective = replace(
                effective,
                ancestor_sha256=(
                    (f"{parent_id}@{parent_version}", _sha256_file(parent_path)),
                )
                + parent_effective.ancestor_sha256,
            )
            depth = parent_depth + 1

        # 特征组合展开（P3.1R）：模板 sections 覆盖同 part 的特征段落，其余追加。
        feature_tags: list[str] = [effective.tag] if effective.tag else []
        feature_hashes: list[tuple[str, str]] = list(effective.feature_sha256)
        if effective.features:
            for reference in effective.features:
                feature_id, feature_version = parse_extends(reference)
                feature_key = (feature_id, feature_version)
                if feature_key == self_key or feature_key in stack + (key,):
                    chain = " → ".join(
                        f"{item_id}@{item_version}"
                        for item_id, item_version in (
                            stack + (key, feature_key)
                        )
                    )
                    raise TemplateError(f"特征组合成环：{chain}（features 链不得循环）")
                try:
                    raw, level, path = self._locate(feature_id, feature_version)
                except TemplateError:
                    if strict_features:
                        raise
                    continue
                if min_level == "arca" and level != "arca":
                    raise TemplateError(
                        f"模板 {template.template_id}@{template.version} 注册在 arca 层，但组合的"
                        f"特征模板 {reference} 只解析到 {level} 层；"
                        "arca 级模板必须自足于 arca 层——依赖的特征模板须注册在 arca 级"
                    )
                feature_effective, _feature_depth = self._resolve(
                    raw,
                    stack=stack + (key,),
                    self_key=self_key,
                    min_level=min_level,
                    strict_features=strict_features,
                )
                if feature_effective.role != "feature":
                    raise TemplateError(
                        f"模板 {template.template_id}@{template.version} 的 features 引用 "
                        f"{reference}，但它不是特征模板（role={feature_effective.role!r}）"
                    )
                effective = compose_feature(
                    effective,
                    feature_effective,
                )
                feature_hashes.append((reference, _sha256_file(path)))
                if feature_effective.tag:
                    feature_tags.append(feature_effective.tag)

        from ..entity.features import order_tags

        effective = replace(
            effective,
            feature_tags=order_tags(feature_tags),
            feature_sha256=tuple(feature_hashes),
        )
        validate_skeleton(effective)
        return effective, depth

    def load(self, template_id: str, version: str | None = None) -> RegisteredTemplate:
        """按近优先查找模板；`version=None` 时取该层最高版本。返回**生效集**。"""

        raw, level, path = self._locate(template_id, version)
        effective, depth = self._resolve(raw)
        return RegisteredTemplate(
            template=effective,
            level=level,
            path=path,
            sha256=_sha256_file(path),
            effective_sha256=_effective_sha(effective, path),
            depth=depth,
        )

    def latest_version(self, template_id: str) -> str:
        """该模板在当前可见范围内的最高版本（不读具体内容时用）。"""

        return self.load(template_id).template.version

    # -- 注册 ---------------------------------------------------------------

    def _check_sub_templates(self, template: Template, *, register_level: str) -> list[str]:
        """注册期组合校验：可解析 → 验方向（错则拒）；不可解析 → warning（前向声明）。

        `register_level="arca"` 时，解析到的目标必须是 arca 层；只解析到 project 层 → 硬拒
        （arca 级模板必须自足于 arca 层，P2-1）。
        """

        warnings: list[str] = []
        for section in template.sections:
            target_id = section.sub_template
            if not target_id:
                continue
            try:
                registered = self.load(target_id)
            except TemplateError as exc:
                warnings.append(
                    f"section {section.part!r} 的 sub_template {target_id} 尚不可解析"
                    f"（前向声明允许，实例化时会硬拒）：{exc}"
                )
                continue
            if register_level == "arca" and registered.level != "arca":
                raise TemplateError(
                    f"模板 {template.template_id}@{template.version} 注册在 arca 层，但 section "
                    f"{section.part!r} 的 sub_template {target_id} 只解析到 {registered.level} 层；"
                    "arca 级模板必须自足于 arca 层——依赖的父/子模板须注册在 arca 级"
                )
            validate_sub_template_direction(template, registered.template)
        return warnings

    def _check_features(self, template: Template, *, register_level: str) -> list[str]:
        """注册期特征引用校验：可解析 → 必须是特征模板；不可解析 → warning（前向声明）。"""

        warnings: list[str] = []
        for reference in template.features:
            feature_id, feature_version = parse_extends(reference)
            try:
                registered = self.load(feature_id, feature_version)
            except TemplateError as exc:
                warnings.append(
                    f"features 引用的特征模板 {reference} 尚不可解析"
                    f"（前向声明允许，实例化时会硬拒）：{exc}"
                )
                continue
            if registered.template.role != "feature":
                raise TemplateError(
                    f"模板 {template.template_id} 的 features 引用 {reference}，"
                    f"但它不是特征模板（role={registered.template.role!r}）"
                )
            if register_level == "arca" and registered.level != "arca":
                raise TemplateError(
                    f"模板 {template.template_id}@{template.version} 注册在 arca 层，但 features "
                    f"引用的 {reference} 只解析到 {registered.level} 层；"
                    "arca 级模板必须自足于 arca 层——依赖的特征模板须注册在 arca 级"
                )
        return warnings

    def register(
        self,
        template: Template,
        *,
        level: str = "project",
        force: bool = False,
    ) -> dict[str, Any]:
        """解析继承/特征组合、校验生效骨架后把**本模板自身**写进 `<level>/templates/<id>.<version>.json`。

        `force=True` 覆盖同 id 同版本时回执带 `overwritten`/`previous_sha256`。`extends`
        必须指向已注册父模板（先父后子）；`features` / `sub_template` 未注册只 warning
        （前向声明），实例化时硬拒。
        """

        validate_template(template)
        warnings: list[str] = []
        if template.role == "entry" and template.extends is not None:
            warnings.append(
                f"模板 {template.template_id}@{template.version} 使用 extends 继承；"
                "P3.1R 新范式应走 features[] 组合（A19 §2.10.3）——继承机器保留但属旧范式"
            )
        if template.extends is None and not template.features:
            effective = template
            depth = 0
        else:
            effective, depth = self._resolve(
                template,
                self_key=(template.template_id, template.version),
                min_level="arca" if level == "arca" else None,
                strict_features=False,
            )
            if depth > MAX_INHERITANCE_DEPTH:
                warnings.append(
                    f"模板 {template.template_id}@{template.version} 继承深度 {depth} "
                    f"超过建议阈值 {MAX_INHERITANCE_DEPTH}（lint info，不阻断）"
                )
        warnings.extend(self._check_features(template, register_level=level))
        warnings.extend(self._check_sub_templates(template, register_level=level))

        directory = self.dir_for(level)
        path = directory / filename_for(template.template_id, template.version)
        previous_sha: str | None = None
        if path.is_file():
            if not force:
                raise TemplateError(
                    f"模板已存在：{template.template_id}@{template.version}（{path}）；"
                    "确需覆盖请显式 --force（同 id 新版本请改 version）"
                )
            previous_sha = _sha256_file(path)
        directory.mkdir(parents=True, exist_ok=True)
        payload = template.to_bytes()
        path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        return {
            "template_id": template.template_id,
            "version": template.version,
            "name": template.name,
            "source": level,
            "path": str(path),
            "sha256": digest,
            "effective_sha256": _effective_sha(effective, path),
            "extends": template.extends,
            "inherited_sha256": effective.inherited_sha256,
            "depth": depth,
            "role": template.role,
            "tag": template.tag,
            "component": template.component,
            "features": list(template.features),
            "feature_tags": list(effective.feature_tags),
            "skills": list(effective.skills),
            "warnings": warnings,
            "overwritten": previous_sha is not None,
            "previous_sha256": previous_sha,
            "sections": [section.part for section in effective.sections],
        }

    # -- 列举 ---------------------------------------------------------------

    def rows(self) -> dict[str, Any]:
        """两级合并视图：逐条标注来源层级、继承深度与是否被近层同名 id 遮蔽。"""

        collected: dict[str, list[dict[str, Any]]] = {}
        invalid: list[dict[str, str]] = []
        for level, directory in self.level_dirs():
            rows: list[dict[str, Any]] = []
            if directory.is_dir():
                for path in sorted(directory.glob("*.json")):
                    parsed = parse_filename(path.name)
                    if parsed is None:
                        invalid.append(
                            {"path": str(path), "source": level, "error": "文件名不符合 <id>.<version>.json"}
                        )
                        continue
                    try:
                        raw = _read_template_file(path)
                        effective, depth = self._resolve(raw)
                    except TemplateError as exc:
                        invalid.append({"path": str(path), "source": level, "error": str(exc)})
                        continue
                    rows.append(
                        {
                            "template_id": effective.template_id,
                            "version": effective.version,
                            "name": effective.name,
                            "source": level,
                            "path": str(path),
                            "extends": effective.extends,
                            "inherited_sha256": effective.inherited_sha256,
                            "effective_sha256": _effective_sha(effective, path),
                            "depth": depth,
                            "role": effective.role,
                            "tag": effective.tag,
                            "component": effective.component,
                            "features": list(effective.features),
                            "feature_tags": list(effective.feature_tags),
                            "skills": list(effective.skills),
                            "sections": [
                                {"part": section.part, "page_policy": section.page_policy}
                                for section in effective.sections
                            ],
                            "shadowed": False,
                        }
                    )
            rows.sort(key=lambda row: (row["template_id"], version_key(row["version"])))
            collected[level] = rows

        project_ids = {row["template_id"] for row in collected.get("project", [])}
        for row in collected.get("arca", []):
            row["shadowed"] = row["template_id"] in project_ids
        merged = collected.get("project", []) + collected.get("arca", [])
        return {
            "levels": [level for level, _directory in self.level_dirs()],
            "count": len(merged),
            "templates": merged,
            "invalid": invalid,
        }


def available_versions(registry: TemplateRegistry, template_id: str) -> list[str]:
    """某模板在可见范围内的全部版本（两级合并；供 CLI 提示用）。"""

    versions: list[str] = []
    for _level, directory in registry.level_dirs():
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            parsed = parse_filename(path.name)
            if parsed is None or parsed[0] != template_id:
                continue
            versions.append(parsed[1])
    return sorted(set(versions), key=version_key)


def pick_latest(versions: list[str]) -> str | None:
    return latest_version(versions) if versions else None
