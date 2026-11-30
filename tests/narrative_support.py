"""P2.5 叙事元类测试的公共夹具（不是测试模块，`test_*.py` 才被 discover）。

复用 P2.2 的隔离 arca → Space → 项目三层，再注册会话/叙事两级模板，并提供
`new_entity` 便捷方法。
"""

from __future__ import annotations

from session_support import FIXED_DATE, SessionWorkspaceTest, template_data

from study_arca import refs
from study_arca.narrative import cite, publish, versions
from study_arca.narrative import instantiate as narrative_instantiate
from study_arca.narrative import query as narrative_query
from study_arca.session import registry as registry_mod
from study_arca.session import template as template_mod

#: 叙事级模板 id（每级一个）
NARRATIVE_TEMPLATE_IDS = {
    "section": "ntl-section",
    "chapter": "ntl-chapter",
    "book": "ntl-book",
}


def narrative_template(
    kind: str = "section",
    *,
    template_id: str | None = None,
    version: str = "1",
    sections: list[dict] | None = None,
    name: str | None = None,
    description: str | None = None,
) -> dict:
    """一份合法的叙事级模板（摘要 + 正文；归档可加、非必需）。"""

    if sections is None:
        sections = [
            {"part": "abstract", "page_policy": "inline", "required": True},
            {"part": "body", "page_policy": "own-page", "required": True},
        ]
    return {
        "schema": template_mod.TEMPLATE_SCHEMA,
        "id": template_id or NARRATIVE_TEMPLATE_IDS[kind],
        "name": name or f"演示{kind}",
        "description": description or f"{kind} 级模板的指引文字",
        "version": version,
        "entity_kind": kind,
        "sections": sections,
        "allowed_child_templates": [],
        "constraints": [],
    }


class NarrativeWorkspaceTest(SessionWorkspaceTest):
    """带会话模板 + 三级叙事模板的测试基类。"""

    def setUp(self) -> None:
        super().setUp()
        self.register()  # stl-demo（会话模板，跨级引用目标用）
        for kind in ("section", "chapter", "book"):
            self.register_narrative(kind)

    # -- 模板 ---------------------------------------------------------------

    def register_narrative(self, kind: str, data: dict | None = None, **kwargs) -> dict:
        template = template_mod.parse_template(
            data if data is not None else narrative_template(kind, **kwargs)
        )
        return self.registry().register(template)

    # -- 实体 ---------------------------------------------------------------

    def new_entity(self, kind: str, *, title: str, slug: str, cites=None) -> dict:
        return narrative_instantiate.instantiate(
            self.project,
            kind=kind,
            template_id=NARRATIVE_TEMPLATE_IDS[kind],
            title=title,
            slug=slug,
            cites=cites,
            date=FIXED_DATE,
        )

    def entity_ref(self, payload: dict):
        return refs.resolve_entity(payload["entity_id"], project=self.project)

    def new_session(self, *, title: str, slug: str) -> dict:
        return self.instantiate(template_id="stl-demo", title=title, slug=slug)

    # -- 归档 / 查询便捷 ----------------------------------------------------

    def publish(self, entity, **kwargs) -> dict:
        return publish(entity, **kwargs)

    def versions(self, entity) -> dict:
        return versions(entity)

    def cite(self, target, source, node_ids=None, **kwargs) -> dict:
        return cite(target, source, node_ids, **kwargs)

    def show(self, entity) -> dict:
        return narrative_query.show_entity(entity)
