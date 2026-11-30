"""session-like 模板的两级注册表（先定义再使用 + 版本钉住）。

设计权威：`research/p2-session-design.md` §5.2（注册与使用）+ 01 §2.9.1。

**两级目录**（近优先）：

```text
<project>/.templates/<template-id>.<version>.json    ← 项目级（仅本项目可用）
<arca>/templates/<template-id>.<version>.json        ← arca 级（全家族可用）
```

项目级目录名用 `.templates` 的原因（实现约束，非设计偏好）：Project 目录本身是 Space
里的一个 Page 目录，承载层把它的**每个可见子目录**都当作 Page 扫（缺 `page.json` 即
`missing_page_meta` 结构错误，整棵 Space 不可用）。点号开头的条目被底座扫描显式跳过
（承载层 `scan_page_dirs`：`.wiki`/`.stage-*` 同类），因此项目级模板只能藏在点目录里；
arca 根不是 Space，`templates/` 可以照 01/§5.2 的写法直接放。两处文件名口径一致。

- **注册** = 把合法模板 JSON 放进对应目录（本模块 `register` 负责校验骨架后落文件）；
- **查找顺序** = 项目级 → arca 级；项目级命中即止（近层完全遮蔽远层同名 id，不做逐版本合并
  ——否则「改项目模板版本」会被 arca 层的旧版本悄悄接住）；
- **版本共存** = 同 id 多版本并存（文件名带版本），默认取最高版本；实例卡在创建时钉住
  版本号，模板后续演进不影响既有实例（01 §2.9 / §5.2）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import refs
from ..refs import ArcaRef, ProjectRef
from .errors import TemplateError
from .template import (
    VERSION_RE,
    Template,
    filename_for,
    latest_version,
    parse_filename,
    parse_template,
    validate_template,
    version_key,
)

#: 模板目录名（层级 → 目录名）：项目级必须点号开头（Page 目录里的可见子目录会被当成页扫）
LEVEL_DIRNAMES = {"project": ".templates", "arca": "templates"}
#: 层级名（近 → 远）
LEVELS = ("project", "arca")


@dataclass(frozen=True)
class RegisteredTemplate:
    """一次查找结果：模板 + 它来自哪一层（含文件落点）。"""

    template: Template
    level: str
    path: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template.template_id,
            "version": self.template.version,
            "name": self.template.name,
            "source": self.level,
            "path": str(self.path),
        }


def _read_template_file(path: Path) -> Template:
    """读一个模板文件并校验**文件名与内容一致**（P2.2 终修 P2-1）。

    文件名是查找键（`<id>.<version>.json`），内容是权威身份；两者不一致会让
    「按文件名找到的模板」和「实例里钉的 id/version」永远对不上（按内容 id 查不到、
    按文件名查到的又不是它），故此处直接拒。`load` 与 `rows` 都走这里。
    """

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

    # -- 注册 ---------------------------------------------------------------

    def register(
        self,
        template: Template,
        *,
        level: str = "project",
        force: bool = False,
    ) -> dict[str, Any]:
        """校验骨架后把模板写进 `<level>/templates/<id>.<version>.json`。

        `force=True` 覆盖同 id 同版本的既有文件时，回执带 `overwritten`/`previous_sha256`
        ——同版本覆盖会改变**后续新实例**的语义（既有实例卡里的 `template_sha256` 可用于
        检出漂移）。告警文案归 CLI（库不打印），但事实必须如实报告。
        """

        validate_template(template)
        directory = self.dir_for(level)
        path = directory / filename_for(template.template_id, template.version)
        previous_sha: str | None = None
        if path.is_file():
            if not force:
                raise TemplateError(
                    f"模板已存在：{template.template_id}@{template.version}（{path}）；"
                    "确需覆盖请显式 --force（同 id 新版本请改 version）"
                )
            previous_sha = hashlib.sha256(path.read_bytes()).hexdigest()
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
            "overwritten": previous_sha is not None,
            "previous_sha256": previous_sha,
            "sections": [section.part for section in template.sections],
        }

    # -- 查找 ---------------------------------------------------------------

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

    def load(self, template_id: str, version: str | None = None) -> RegisteredTemplate:
        """按近优先查找模板；`version=None` 时取该层最高版本。"""

        if not isinstance(template_id, str) or not refs.TEMPLATE_ID_RE.match(template_id):
            raise TemplateError(f"模板 id 形态非法：{template_id!r}（应为 stl-/ntl-<slug>）")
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
            return RegisteredTemplate(template=template, level=level, path=path)

        raise TemplateError(
            f"模板未注册：{template_id}"
            f"（已查 {'；'.join(searched)}；先定义再使用，01 §2.9.1）"
        )

    def latest_version(self, template_id: str) -> str:
        """该模板在当前可见范围内的最高版本（不读具体内容时用）。"""

        return self.load(template_id).template.version

    # -- 列举 ---------------------------------------------------------------

    def rows(self) -> dict[str, Any]:
        """两级合并视图：逐条标注来源层级与是否被近层同名 id 遮蔽。"""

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
                        template = _read_template_file(path)
                    except TemplateError as exc:
                        invalid.append({"path": str(path), "source": level, "error": str(exc)})
                        continue
                    rows.append(
                        {
                            "template_id": template.template_id,
                            "version": template.version,
                            "name": template.name,
                            "source": level,
                            "path": str(path),
                            "sections": [
                                {"part": section.part, "page_policy": section.page_policy}
                                for section in template.sections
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
