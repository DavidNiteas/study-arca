"""P5.2 安装体验：``sa agent init`` / ``sa doctor`` / ``sa docs export`` / ``sa skill inject``。

上位定义（02 P5.2）：四个安装期命令 + 可选依赖分组 ``[docx]`` / ``[pptx]`` / ``[preview]``；
验收口径：doctor 检查单全绿可达、缺依赖给一行安装提示且不 traceback、skill 注入幂等。

设计权威：``docs/10-代理工作协议.md`` 第 5 行（仓库 skill 入口 ``.agents/skills/<name>/SKILL.md``）
+ ``.agents/README.md``（skill 只导航、不复制业务 schema）；注入原语归 ``arca_forge.skills``
（P3.3 W2 的 ``--from <package>``），产品侧只做门面。
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from study_arca import install as install_mod
from study_arca.cli import main
from study_arca.install import (
    AGENT_SKILLS,
    EXTRAS,
    DocsExportConflict,
    InstallDependencyError,
    agent_init,
    doctor,
    doctor_payload,
    export_docs,
    inject_skills,
    missing_modules,
)

PRODUCT = Path(__file__).resolve().parents[1]


def forge_skills():
    import arca_forge.skills as module

    return module


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class AgentInitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.target = self.root / "workspace"

    def test_injects_three_agent_skills_with_content_hash(self):
        payload = agent_init(self.target)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["injected"], len(AGENT_SKILLS))
        forge = forge_skills()
        for name in AGENT_SKILLS:
            with self.subTest(skill=name):
                skill_dir = self.target / ".agents" / "skills" / name
                self.assertTrue((skill_dir / "SKILL.md").is_file())
                meta = json.loads((skill_dir / ".forge-skill.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["schema"], "forge.skill-meta/1")
                self.assertEqual(
                    meta["content_sha256"],
                    forge.compute_content_sha256(name, package="study_arca"),
                )
                self.assertEqual(meta["package"], "study_arca")

    def test_second_run_is_idempotent(self):
        agent_init(self.target)
        payload = agent_init(self.target)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["injected"], 0)
        self.assertEqual(payload["skipped"], len(AGENT_SKILLS))
        self.assertEqual(payload["drift"], [])

    def test_drift_is_reported_and_force_overwrites(self):
        agent_init(self.target)
        skill_md = self.target / ".agents" / "skills" / "research-cycle" / "SKILL.md"
        original = skill_md.read_bytes()
        skill_md.write_bytes(original + "\n<!-- 本地改动 -->\n".encode("utf-8"))

        payload = agent_init(self.target)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["drift"], ["research-cycle"])
        self.assertNotEqual(skill_md.read_bytes(), original)  # 未覆盖

        forced = agent_init(self.target, force=True)
        self.assertTrue(forced["ok"])
        self.assertEqual(forced["injected"], 1)
        self.assertEqual(skill_md.read_bytes(), original)

    def test_source_change_is_reported_until_force(self):
        """P6.2a：源 skill 改动后，目标自身完好但源哈希已变——应报 drift 并允许 --force 重注入。"""

        agent_init(self.target)
        real_index = install_mod.skill_index

        def stale_index(package: str = "study_arca"):
            index = real_index(package)
            index["research-cycle"] = {
                **index["research-cycle"],
                "content_sha256": "0" * 64,
            }
            return index

        with patch.object(install_mod, "skill_index", stale_index):
            payload = agent_init(self.target)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["drift"], ["research-cycle"])
            record = next(
                item for item in payload["skills"] if item["skill"] == "research-cycle"
            )
            self.assertIn("源 skill 已变化", record["detail"])
            forced = agent_init(self.target, force=True)
            self.assertEqual(forced["injected"], 1)
            # 重注入后与真实源一致：哈希回到真实源摘要
            meta = json.loads(
                (self.target / ".agents" / "skills" / "research-cycle" / ".forge-skill.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(meta["content_sha256"], real_index()["research-cycle"]["content_sha256"])

    def test_custom_target_directory(self):
        payload = agent_init(self.target)
        self.assertEqual(payload["workspace"], str(self.target.resolve()))
        self.assertTrue((self.target / ".agents" / "skills" / "workspace-system").is_dir())


class SkillInjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_multiple_targets(self):
        first, second = self.root / "w1", self.root / "w2"
        payload = inject_skills(["survey-log"], [first, second])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["injected"], 2)
        for workspace in (first, second):
            with self.subTest(workspace=workspace.name):
                self.assertTrue((workspace / ".agents" / "skills" / "survey-log" / "SKILL.md").is_file())

    def test_default_source_package_is_study_arca(self):
        payload = inject_skills(["material-mount"], [self.root / "w"])
        self.assertEqual(payload["package"], "study_arca")
        self.assertEqual(payload["skills"][0]["status"], "injected")

    def test_unknown_skill_is_rejected_without_traceback(self):
        code, out, _ = run_cli(["skill", "inject", "no-such-skill", "--target", str(self.root)])
        self.assertEqual(code, 2)
        self.assertIn("no-such-skill", out)
        self.assertIn("包内不存在 skill", out)

    def test_cli_all_workspaces_reads_program_nodes(self):
        program = self.root / "prog"
        node = program / "nodes" / "p-20261204-demo"
        node.mkdir(parents=True)
        (program / "program.json").write_text(
            json.dumps(
                {
                    "schema": "sa.program/1",
                    "id": "prog-demo",
                    "title": "演示 Program",
                    "status": "active",
                    "distribution": "local",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (node / "project.json").write_text('{"id": "p-20261204-demo"}', encoding="utf-8")
        code, out, err = run_cli(
            ["skill", "inject", "research-cycle", "--all-workspaces", "--program", str(program), "--json"]
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out.strip())
        self.assertEqual(payload["targets"], [str(node.resolve())])
        self.assertTrue((node / ".agents" / "skills" / "research-cycle" / "SKILL.md").is_file())

    def test_cli_default_target_is_cwd(self):
        cwd = Path.cwd()
        os.chdir(self.root)
        try:
            code, out, _ = run_cli(["skill", "inject", "survey-log", "--json"])
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0)
        payload = json.loads(out.strip())
        self.assertEqual(payload["targets"], [str(self.root.resolve())])
        self.assertTrue((self.root / ".agents" / "skills" / "survey-log" / "SKILL.md").is_file())


class DoctorTests(unittest.TestCase):
    def test_full_checklist_on_healthy_env(self):
        checks = doctor()
        names = [check.name for check in checks]
        self.assertIn("Python 版本 ≥ 3.11", names)
        self.assertIn("arca_forge 可导入", names)
        self.assertIn("arca_wiki 可导入", names)
        self.assertIn("console 入口 sa / study-arca", names)
        self.assertIn("包内资源完整性", names)
        for spec in EXTRAS:
            self.assertIn(f"可选依赖 [{spec.name}]", names)
        self.assertIn("agent skill 漂移抽检", names)
        self.assertTrue({check.status for check in checks} <= {"PASS", "WARN"})
        self.assertFalse(any(check.status == "FAIL" for check in checks))

    def test_resources_count_matches_baseline(self):
        checks = {check.name: check for check in doctor()}
        resources = checks["包内资源完整性"]
        self.assertEqual(resources.status, "PASS")
        self.assertIn("templates 70", resources.detail)
        self.assertIn("docs 14", resources.detail)
        self.assertIn("skills 19", resources.detail)
        self.assertIn("合计 103", resources.detail)

    def test_missing_optional_dependency_is_warn_with_install_hint(self):
        real = install_mod._module_available

        def fake(module_name: str) -> bool:
            return False if module_name == "docx" else real(module_name)

        with patch.object(install_mod, "_module_available", side_effect=fake):
            checks = {check.name: check for check in doctor()}
        docx_check = checks["可选依赖 [docx]"]
        self.assertEqual(docx_check.status, "WARN")
        self.assertIn("python-docx", docx_check.detail)
        self.assertIn('study-arca[docx]', docx_check.hint)

    def test_resource_mismatch_is_fail(self):
        checks = doctor(baseline={"templates": 1, "docs": 14, "skills": 19})
        resources = next(check for check in checks if check.name == "包内资源完整性")
        self.assertEqual(resources.status, "FAIL")
        self.assertFalse(doctor_payload(checks)["ok"])

    def test_skill_drift_spot_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent_init(tmp)
            self.assertEqual(
                next(c for c in doctor(tmp) if c.name == "agent skill 漂移抽检").status, "PASS"
            )
            skill_md = Path(tmp) / ".agents" / "skills" / "presentation-design" / "SKILL.md"
            skill_md.write_bytes(skill_md.read_bytes() + b"\n<!-- drift -->\n")
            drifted = next(c for c in doctor(tmp) if c.name == "agent skill 漂移抽检")
            self.assertEqual(drifted.status, "WARN")
            self.assertIn("presentation-design", drifted.detail)

    def test_cli_json_and_exit_code(self):
        code, out, _ = run_cli(["doctor", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.strip())
        self.assertEqual(payload["schema"], "sa.doctor/1")
        self.assertTrue(payload["ok"])
        self.assertEqual(
            payload["summary"]["pass"] + payload["summary"]["warn"], len(payload["checks"])
        )

    def test_cli_exit_1_when_fail(self):
        with patch.object(install_mod, "RESOURCE_BASELINE", {"templates": 1, "docs": 1, "skills": 1}):
            code, out, _ = run_cli(["doctor"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)


class DocsExportTests(unittest.TestCase):
    """P8.3 批 2：docs 资源区已重建（zh 6 篇 + en 6 篇），恢复正向导出用例。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_export_all_docs_keeps_chinese_names(self):
        payload = export_docs(self.root / "docs")
        self.assertEqual(payload["lang"], "all")
        self.assertEqual(payload["files"], 14)
        self.assertGreater(payload["bytes"], 0)
        exported = self.root / "docs"
        self.assertTrue((exported / "00-安装与起步.md").is_file())
        self.assertTrue((exported / "05-blob分发.md").is_file())
        self.assertTrue((exported / "en" / "README.md").is_file())

    def test_export_en_subtree(self):
        payload = export_docs(self.root / "en-docs", lang="en")
        self.assertEqual(payload["lang"], "en")
        self.assertEqual(payload["files"], 7)
        self.assertTrue((self.root / "en-docs" / "README.md").is_file())
        self.assertFalse((self.root / "en-docs" / "en").exists())

    def test_refuses_overwrite_then_force(self):
        dest = self.root / "docs"
        export_docs(dest)
        with self.assertRaises(DocsExportConflict):
            export_docs(dest)
        forced = export_docs(dest, force=True)
        self.assertTrue(forced["overwritten"])

    def test_cli_exit_codes(self):
        dest = self.root / "cli-docs"
        code, out, _ = run_cli(["docs", "export", str(dest)])
        self.assertEqual(code, 0)
        self.assertIn("14 个文件", out)
        code, _, err = run_cli(["docs", "export", str(dest)])
        self.assertEqual(code, 2)
        self.assertIn("--force", err)


class OptionalDependencyTests(unittest.TestCase):
    def test_pyproject_declares_three_extras(self):
        import tomllib

        data = tomllib.loads((PRODUCT / "pyproject.toml").read_text(encoding="utf-8"))
        extras = data["project"]["optional-dependencies"]
        # `dev` 是 P7.1 D-81 引入的测试工具组；可选安装组仍是 docx/pptx/preview。
        self.assertEqual(set(extras), {"dev", "docx", "pptx", "preview"})
        self.assertTrue(any("python-docx" in item for item in extras["docx"]))
        self.assertTrue(any("python-pptx" in item for item in extras["pptx"]))
        self.assertTrue(any("pywin32" in item for item in extras["preview"]))
        # 硬依赖不得混入可选库（分组化的前提：docx/pptx/pillow 从不在 dependencies 里）
        hard = " ".join(data["project"]["dependencies"])
        for name in ("python-docx", "python-pptx", "pillow", "pywin32"):
            self.assertNotIn(name, hard)

    def test_extras_table_matches_pyproject(self):
        import tomllib

        data = tomllib.loads((PRODUCT / "pyproject.toml").read_text(encoding="utf-8"))
        extras = data["project"]["optional-dependencies"]
        product_extras = [name for name in extras if name != "dev"]
        self.assertEqual([spec.name for spec in EXTRAS], product_extras)
        for spec in EXTRAS:
            declared = " ".join(extras[spec.name]).lower()
            for _, dist_name in spec.modules:
                with self.subTest(extra=spec.name, dist=dist_name):
                    self.assertIn(dist_name.lower(), declared)

    def test_missing_docx_gives_hint_and_exit_2(self):
        from study_arca import docx_render

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            with patch.object(docx_render, "DOCX_AVAILABLE", False):
                code, _, err = run_cli(["render", "docx", str(project)])
        self.assertEqual(code, 2)
        self.assertIn('study-arca[docx]', err)
        self.assertNotIn("Traceback", err)

    def test_missing_pptx_gives_hint(self):
        from study_arca import deck
        from study_arca.project import ProjectError, new_project

        with tempfile.TemporaryDirectory() as tmp:
            project = new_project("deck-dep", "Deck Dep", root=tmp, git=False, workflow="cycle")
            plan = {
                "schema": "sa.deck-plan/1",
                "artifact_id": "a-plan-v1",
                "format": "pptx",
                "snapshot": "a-ir-v1",
                "title": "T",
                "theme": {"font": "Microsoft YaHei"},
                "texts": {"s1-title": "T"},
                "slides": [{"id": "s1", "title": "T", "notes": ""}],
            }
            layout = {
                "schema": "sa.render-layout/1",
                "plan": "a-plan-v1",
                "canvas": [800, 450],
                "slides": [
                    {
                        "id": "s1",
                        "background": "#FFFFFF",
                        "elements": [
                            {
                                "id": "title",
                                "type": "text",
                                "frame": [40, 30, 720, 70],
                                "content_ref": "s1-title",
                                "size": 30,
                                "color": "111111",
                            }
                        ],
                    }
                ],
            }
            with patch.dict(sys.modules, {"pptx": None}):
                with self.assertRaises(ProjectError) as ctx:
                    deck.build_pptx(project, plan, layout, "output/deck.pptx")
        self.assertIn('study-arca[pptx]', str(ctx.exception))

    def test_missing_pillow_and_pywin32_hints(self):
        from study_arca import preview
        from study_arca.project import ProjectError

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(sys.modules, {"PIL": None}):
                with self.assertRaises(ProjectError) as ctx:
                    preview.make_contact_sheets([root / "a.png"], root)
            self.assertIn('study-arca[preview]', str(ctx.exception))

            with patch.dict(sys.modules, {"win32com": None}):
                with self.assertRaises(ProjectError) as ctx:
                    preview.render_powerpoint(root / "a.pptx", root / "out")
            self.assertIn('study-arca[preview]', str(ctx.exception))

    def test_docx_module_imports_without_docx(self):
        """缺 python-docx 时模块仍可导入（模块级 RGBColor 常量不得 NameError）。"""

        code = (
            "import sys; sys.modules['docx'] = None\n"
            "import study_arca.docx_render as m\n"
            "print('DOCX_AVAILABLE', m.DOCX_AVAILABLE)\n"
        )
        env = dict(os.environ, PYTHONPATH=str(PRODUCT / "src"))
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(PRODUCT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("DOCX_AVAILABLE False", result.stdout)

    def test_doctor_extra_specs_cover_all_modules(self):
        # 分组表的模块必须是真实 import 名（防止 pyproject 写了、代码里却没用到）
        modules = {module for spec in EXTRAS for module, _ in spec.modules}
        self.assertTrue({"docx", "pptx", "PIL", "win32com"} <= modules)


if __name__ == "__main__":
    unittest.main()
