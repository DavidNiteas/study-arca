"""P2.3 network 测试的公共夹具（本文件不是测试模块，`test_*.py` 才被 discover）。

复用 P2.2 的 :class:`session_support.SessionWorkspaceTest`（隔离 arca → Space → 项目），
再补一个已实例化的 session —— network 一律挂在 session 上（01 §2.9.2）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from session_support import SessionWorkspaceTest

from study_arca.network import model as network_model
from study_arca.network import ops as network_ops

#: 测试里统一用的时间戳（与 SessionWorkspaceTest.FIXED_DATE 同日）
FIXED_TS = "2026-11-30T00:00:00+00:00"
#: 与 SessionWorkspaceTest 相同的固定日期（project_id / session_id 可断言）
FIXED_DATE = datetime(2026, 11, 30)


class NetworkWorkspaceTest(SessionWorkspaceTest):
    """带一个已实例化 session（`ses-20261130-demo`）与网络工具的测试基类。"""

    def setUp(self) -> None:
        super().setUp()
        self.register()
        self.session_payload = self.instantiate(
            template_id="stl-demo", title="Demo Session", slug="demo"
        )
        self.session = self.session_ref(self.session_payload)

    # -- session ------------------------------------------------------------

    def new_session(self, *, title: str, slug: str):
        payload = self.instantiate(template_id="stl-demo", title=title, slug=slug)
        return payload, self.session_ref(payload)

    def new_project(self, *, title: str = "Other Project", slug: str = "other"):
        """同一 Space 里再建一个项目（P2-1：session_id 只在项目内唯一）。"""

        from study_arca import arca as arca_ops
        from study_arca import refs

        payload = arca_ops.new_project(
            self.space_root, title=title, slug=slug, date=FIXED_DATE
        )
        project = refs.resolve_project(str(self.space_root / payload["project_id"]))
        return project

    def register_in(self, project) -> None:
        """在另一个项目里注册测试模板（项目级模板目录互不相通）。"""

        from session_support import template_data

        from study_arca.session import registry as registry_mod
        from study_arca.session import template as template_mod

        registry_mod.TemplateRegistry(project=project).register(
            template_mod.parse_template(template_data())
        )

    def new_session_in(self, project, *, title: str, slug: str):
        """在指定项目里实例化 session（跨项目同名 session_id 场景用）。"""

        from study_arca import refs
        from study_arca.session import instantiate as instantiate_mod

        self.register_in(project)
        payload = instantiate_mod.instantiate(
            project,
            template_id="stl-demo",
            title=title,
            slug=slug,
            date=FIXED_DATE,
        )
        return payload, refs.SessionRef(payload["session_id"], project, Path(payload["session_ref"]))

    # -- network ------------------------------------------------------------

    def init_network(self, session=None, **kwargs) -> dict:
        kwargs.setdefault("created_at", FIXED_TS)
        return network_ops.init_network(session or self.session, **kwargs)

    def add(self, type: str, label: str, *, session=None, **kwargs) -> str:
        """加一个节点并返回 node_id（多数用例只关心 id）。"""

        kwargs.setdefault("created_at", FIXED_TS)
        payload = network_ops.add_node(session or self.session, type=type, label=label, **kwargs)
        return payload["node"]["node_id"]

    def link(self, rel: str, from_node: str, to_node: str, *, session=None, **kwargs) -> str:
        kwargs.setdefault("created_at", FIXED_TS)
        payload = network_ops.link(
            session or self.session, rel=rel, from_node=from_node, to_node=to_node, **kwargs
        )
        return payload["edge"]["edge_id"]

    def read_network(self, session=None) -> dict:
        return json.loads((session or self.session).network_path.read_text(encoding="utf-8"))

    def write_network(self, data: dict, session=None) -> Path:
        """直写（模拟手改；用于「坏结构拒载 / 手改被抓」用例）。"""

        path = (session or self.session).network_path
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    # -- 便捷断言 -----------------------------------------------------------

    def session_root_page_id(self) -> str:
        """session 根页的 PageId（refs kind=page 的合法值）。"""

        from study_arca.network import _substrate

        space = self.session.project_ref.space_ref
        _model, page_paths = _substrate.load_model(space)
        rel = _substrate.rel_posix(space.root, self.session.root)
        return next(page_id for page_id, path in page_paths.items() if path == rel)

    def file_sha(self, filename: str) -> str:
        """session 子树内某个附属文件的 sha256（refs kind=file 的合法值）。"""

        from study_arca.network import _substrate

        space = self.session.project_ref.space_ref
        wmodel, page_paths = _substrate.load_model(space)
        rel = _substrate.rel_posix(space.root, self.session.root)
        owners = {page_id for page_id, path in page_paths.items() if path == rel}
        return next(
            record.sha256
            for record in wmodel.files.values()
            if record.owner_page_id in owners and record.filename == filename
        )

    def network_file_record(self):
        from study_arca.network import _substrate

        session = self.session
        space = session.project_ref.space_ref
        wmodel, page_paths = _substrate.load_model(space)
        rel = _substrate.rel_posix(space.root, session.root)
        owner = next(page_id for page_id, path in page_paths.items() if path == rel)
        return next(
            record
            for record in wmodel.files.values()
            if record.owner_page_id == owner and record.filename == network_model.FILENAME
        )
