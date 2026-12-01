"""P2.2 session 测试的公共夹具（本文件不是测试模块，`test_*.py` 才被 discover）。

一个夹具 = 隔离的 arca → Space（research）→ 项目（p-20261130-demo）三层，
外加本机短名缓存重定向（`SA_SPACES_CACHE`），保证不污染用户环境。
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from study_arca import arca as arca_ops
from study_arca import refs
from study_arca.session import registry as registry_mod
from study_arca.session import template as template_mod

#: 固定日期（project_id / session_id 都可断言）
FIXED_DATE = datetime(2026, 11, 30)


def section(part: str, policy: str = "inline", **extra) -> dict:
    payload = {"part": part, "required": True, "page_policy": policy}
    payload.update(extra)
    return payload


def template_data(
    template_id: str = "stl-demo",
    *,
    version: str = "1",
    name: str = "演示会话",
    description: str = "演示模板的指引文字",
    sections: list[dict] | None = None,
    allowed: list[str] | None = None,
    constraints: list[str] | None = None,
    **extra,
) -> dict:
    """一份合法的 session 模板（P3.1R 骨架 = abstract + body）。

    默认额外带 `body.goal/progress/conclusions` 三个**普通** section：它们在旧元类是骨架，
    元类收缩后只是普通自定义 section——保留它们让归档/查询类测试继续有稳定的 part 名。
    """

    if sections is None:
        sections = [
            section("abstract", "inline"),
            section("body", "inline"),
            section("body.goal", "inline"),
            section("body.progress", "own-page"),
            section("body.conclusions", "own-page"),
        ]
    payload = {
        "schema": template_mod.TEMPLATE_SCHEMA,
        "id": template_id,
        "name": name,
        "description": description,
        "version": version,
        "sections": sections,
        "allowed_child_templates": allowed or [],
        "constraints": constraints or [],
    }
    payload.update(extra)
    return payload


class SessionWorkspaceTest(unittest.TestCase):
    """带 arca / Space / 项目的测试基类。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cfg" / "spaces.json"
        env = patch.dict(os.environ, {"SA_SPACES_CACHE": str(self.cache)}, clear=False)
        env.start()
        self.addCleanup(env.stop)

        self.arca_root = self.root / "arca"
        self.space_root = self.arca_root / "research"
        arca_ops.init_arca(self.arca_root, name="demo", cache_path=self.cache)
        arca_ops.create_space(self.arca_root, name="research", cache_path=self.cache)
        payload = arca_ops.new_project(
            self.space_root, title="Demo Project", slug="demo", date=FIXED_DATE
        )
        self.project_root = self.space_root / payload["project_id"]
        self.project = refs.resolve_project(str(self.project_root))

    # -- 便捷动作 -----------------------------------------------------------

    def registry(self) -> registry_mod.TemplateRegistry:
        return registry_mod.TemplateRegistry(project=self.project)

    def register(
        self,
        data: dict | None = None,
        *,
        level: str = "project",
        force: bool = False,
    ) -> dict:
        template = template_mod.parse_template(data or template_data())
        return self.registry().register(template, level=level, force=force)

    def instantiate(self, **kwargs) -> dict:
        from study_arca.session import instantiate as instantiate_mod

        kwargs.setdefault("date", FIXED_DATE)
        return instantiate_mod.instantiate(self.project, **kwargs)

    def session_ref(self, payload: dict) -> refs.SessionRef:
        return refs.SessionRef(
            payload["session_id"], self.project, Path(payload["session_ref"])
        )

    def read_json(self, path: Path) -> dict:
        import json

        return json.loads(path.read_text(encoding="utf-8"))
