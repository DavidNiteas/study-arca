"""skill 首批（业务语义规范）的结构与防漂移护栏（P3.3 ②）。

设计权威：01 §2.10.6（规范性二分：schema=形式 / skill=语义）+ §2.10.8（模板职责收窄：
铺骨架 + 指向 skill 钩子）；内容格式 = study-arca-forge `docs/skill-format-v1.md`。

落地位置：`src/study_arca/resources/skills/<skill-name>/`（P5.1「各库 resources」约定；
forge 的 `af skill inject` 目前只读自己包内 resources——业务 skill 的注入由 P5.1
「forge 收集」接通，本测试先钉住**内容格式 + 字节级注入等价**）。

护栏：

- 四件 skill 齐全，目录名 = `skill-index.json.skill_name`；`SKILL.md` 是入口；
- 索引清单结构合规（优先用 forge 的 `validate_skill_index`；forge 不可导入时退本地最小校验）；
- 每个 path 真实存在、NFC、无越界；topic 文件非空且带 Markdown 标题；
- 模板 description 里的 `skill:<name>` 钩子必须解析到真实 skill（未标「待接入」的）；
- 字节级注入等价：复制到目标目录后 content_sha256 不变；改一个字节即漂移可见。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import unicodedata
import unittest
from importlib.resources import files as resource_files
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1]
SKILLS_DIR = PRODUCT / "src" / "study_arca" / "resources" / "skills"
BUILTIN_DIR = PRODUCT / "src" / "study_arca" / "resources" / "templates" / "builtin"

EXPECTED_SKILLS = (
    "interactive-writing",
    "material-mount",
    "minutes-thread",
    "survey-log",
)

#: v0 随仓 agent skill（`.agents/skills/`）在 P5.1 一并收进 resources/skills/；
#: 它们没有 skill-index（协议 skill 才要求），但同样可通过 forge 注入。
EXPECTED_AGENT_SKILLS = (
    "presentation-design",
    "research-cycle",
    "workspace-system",
)

ALL_SKILLS = tuple(sorted(EXPECTED_SKILLS + EXPECTED_AGENT_SKILLS))

#: 每件 skill 必须覆盖的关键词（防止「文件名对、内容空」）
REQUIRED_TERMS = {
    "interactive-writing": ("participants", "双方", "多方"),
    "survey-log": ("survey", "basis", "source"),
    "material-mount": ("materials", "__files__/", "cmp-materials"),
    "minutes-thread": ("section", "主 session", "cites"),
}

HOOK_RE = re.compile(r"skill:([a-z][a-z0-9-]*)")


def skill_dirs() -> dict[str, Path]:
    if not SKILLS_DIR.is_dir():
        return {}
    return {path.name: path for path in sorted(SKILLS_DIR.iterdir()) if path.is_dir()}


def collect_entries(root: Path) -> list[tuple[str, bytes]]:
    """收集 skill 目录的（POSIX relpath, bytes）——与 forge 的收集口径一致（跳 __pycache__）。"""

    entries: list[tuple[str, bytes]] = []
    for path in sorted(root.rglob("*")):
        if path.is_dir() or "__pycache__" in path.parts:
            continue
        if path.name == ".forge-skill.json" and path.parent == root:
            continue
        entries.append((path.relative_to(root).as_posix(), path.read_bytes()))
    return entries


def content_sha256(entries: list[tuple[str, bytes]]) -> str:
    """forge `content_sha256` 的同一算法（备选实现；优先用 forge 的公开函数）。"""

    digest = hashlib.sha256()
    for relpath, data in sorted(entries, key=lambda item: item[0]):
        digest.update(relpath.encode("utf-8"))
        digest.update(b"\n")
        digest.update(str(len(data)).encode("ascii"))
        digest.update(b"\n")
        digest.update(data)
    return digest.hexdigest()


def forge_skills():
    try:  # pragma: no cover - 取决于本机是否装了 forge（开发联邦里是）
        import arca_forge.skills as forge_module
    except Exception:  # noqa: BLE001 - 不可导入即退本地校验
        return None
    return forge_module


class SkillLayoutTests(unittest.TestCase):
    def test_expected_skills_exist(self):
        self.assertEqual(tuple(skill_dirs()), ALL_SKILLS)

    def test_each_skill_has_entry_and_required_terms(self):
        for name in EXPECTED_SKILLS:
            root = skill_dirs()[name]
            with self.subTest(skill=name):
                entry = root / "SKILL.md"
                self.assertTrue(entry.is_file(), f"{name} 缺 SKILL.md")
                text = entry.read_text(encoding="utf-8")
                self.assertTrue(text.startswith(f"# {name}"), "SKILL.md 第一行应为 '# <skill-name>'")
                for term in REQUIRED_TERMS[name]:
                    self.assertIn(term, text, f"{name} 的 SKILL.md 未覆盖关键概念 {term!r}")

    def test_resources_are_importable_from_the_package(self):
        # 打包视角：importlib.resources 能取到（P5.1 wheel 内 resources 的前提）
        root = resource_files("study_arca").joinpath("resources").joinpath("skills")
        names = sorted(child.name for child in root.iterdir() if child.is_dir())
        self.assertEqual(names, list(ALL_SKILLS))


class SkillIndexTests(unittest.TestCase):
    def test_index_matches_directory_and_paths_exist(self):
        for name in EXPECTED_SKILLS:
            root = skill_dirs()[name]
            with self.subTest(skill=name):
                index_path = root / "skill-index.json"
                self.assertTrue(index_path.is_file(), f"{name} 缺 skill-index.json")
                payload = json.loads(index_path.read_text(encoding="utf-8"))
                self.assertEqual(payload["schema"], "forge.skill-index/1")
                self.assertEqual(payload["skill_name"], name)
                topics = payload["topics"]
                self.assertTrue(topics)
                seen: set[str] = set()
                stack = list(topics)
                while stack:
                    node = stack.pop()
                    self.assertNotIn(node["id"], seen, f"topic id 重复：{node['id']}")
                    seen.add(node["id"])
                    rel = node["path"]
                    self.assertEqual(unicodedata.normalize("NFC", rel), rel, f"path 非 NFC：{rel}")
                    self.assertFalse(rel.startswith("..") or ":" in rel, f"path 越界：{rel}")
                    target = root / rel
                    self.assertTrue(target.is_file(), f"path 指向不存在的文件：{rel}")
                    text = target.read_text(encoding="utf-8")
                    self.assertTrue(text.strip().startswith("#"), f"{rel} 应以 Markdown 标题开头")
                    stack.extend(node.get("children") or [])

    def test_forge_validator_accepts_every_skill(self):
        forge = forge_skills()
        if forge is None:  # pragma: no cover
            self.skipTest("arca_forge 不可导入（非联邦开发环境），索引结构已由本地校验覆盖")
        for name in EXPECTED_SKILLS:
            root = skill_dirs()[name]
            with self.subTest(skill=name):
                report = forge.validate_skill_index(collect_entries(root), expected_name=name)
                self.assertTrue(report.present)
                self.assertTrue(report.ok, report.problems)
                self.assertGreaterEqual(report.topic_count, 2)


class TemplateHookTests(unittest.TestCase):
    """模板职责收窄（A19 §2.10.6）：description 的 skill 钩子必须指向真实 skill。"""

    def test_hooks_resolve_to_existing_skills(self):
        available = set(skill_dirs())
        hooks: list[tuple[str, str]] = []
        for path in sorted(BUILTIN_DIR.glob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            description = payload.get("description") or ""
            for match in HOOK_RE.finditer(description):
                hooks.append((path.name, match.group(1)))
        self.assertTrue(hooks, "builtin 模板里应至少有一个 skill 钩子")
        for template_file, skill_name in hooks:
            with self.subTest(template=template_file, skill=skill_name):
                description = json.loads((BUILTIN_DIR / template_file).read_text(encoding="utf-8")).get("description") or ""
                if f"skill:{skill_name}（待接入）" in description:
                    continue  # 前向声明：skill 尚未随包（topic-writing / task-progress 等）
                self.assertIn(
                    skill_name,
                    available,
                    f"{template_file} 指向不存在的 skill：{skill_name}",
                )

    def test_no_stale_pending_marker_for_shipped_skills(self):
        available = set(skill_dirs())
        for path in sorted(BUILTIN_DIR.glob("*.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            description = payload.get("description") or ""
            for skill_name in available:
                if f"skill:{skill_name}" in description:
                    self.assertNotIn(
                        f"skill:{skill_name}（待接入）",
                        description,
                        f"{path.name} 的 {skill_name} 已随包提供，不应再标「待接入」",
                    )


class SkillInjectionEquivalenceTests(unittest.TestCase):
    """注入等价（P3.3 W2：`af skill inject --from <package>` 已打通业务 skill 交付）。"""

    def test_injected_copy_has_same_content_hash_and_drift_is_visible(self):
        forge = forge_skills()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            for name, root in skill_dirs().items():
                with self.subTest(skill=name):
                    entries = collect_entries(root)
                    copied = target / name
                    shutil.copytree(root, copied)
                    same = collect_entries(copied)
                    self.assertEqual(same, entries)
                    if forge is not None:
                        self.assertEqual(
                            forge.content_sha256_of(entries), forge.content_sha256_of(same)
                        )
                    self.assertEqual(content_sha256(entries), content_sha256(same))
                    # 漂移可见：改一个字节，哈希必须变
                    changed_path = copied / "SKILL.md"
                    changed_path.write_text(
                        changed_path.read_text(encoding="utf-8") + "\n<!-- drift -->\n",
                        encoding="utf-8",
                    )
                    self.assertNotEqual(
                        content_sha256(entries), content_sha256(collect_entries(copied))
                    )

    def test_forge_primitive_injects_business_skills_end_to_end(self):
        """真跑 forge 原语：`--from study_arca` 等价于注入本包的 skills（W2 验收）。"""

        forge = forge_skills()
        if forge is None:  # pragma: no cover - 非联邦开发环境
            self.skipTest("arca_forge 不可导入")
        with tempfile.TemporaryDirectory() as tmp:
            for name, root in skill_dirs().items():
                with self.subTest(skill=name):
                    result = forge.inject(name, tmp, package="study_arca")
                    self.assertEqual(result.status, "committed", result.to_dict())
                    receipt = result.result
                    self.assertEqual(receipt["package"], "study_arca")
                    self.assertEqual(
                        receipt["content_sha256"], forge.content_sha256_of(collect_entries(root))
                    )
                    checked = forge.verify(name, tmp, package="study_arca")
                    self.assertEqual(checked.status, "ok", checked.to_dict())


if __name__ == "__main__":
    unittest.main()
