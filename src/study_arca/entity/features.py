"""特征（标签）受控词汇与依赖图。

与 §2.10.4「组件 session」；全稿 `research/p3-lineage-redesign.md` §三。

核心口径（裁定与实现取舍）：

- **标签 = 模板**：一个特征标签对应一个特征模板（`ftl-*` / `tst-*`）；组合索引用
  模板的 `features[]` 声明启用哪些特征模板，实例化时把各特征模板的 sections
  **并进生效集**。
- **依赖图 = 代码常量**：标签不是孤立开关，是带依赖序的受控词汇图。依赖关系属
  「规则的世界」（schema 侧），因此定在本模块（代码），特征模板只声明 `tag` 引用
  受控词汇、不重复写依赖——单一事实源，check 按 :data:`FEATURE_DEPENDS` 的依赖序
  逐层验（打「互动」→ 先验「话题」→ 再查 `participants` 段）。
- **段落契约**：标签的形式后果 = 页内必有约定锚点的规范化段落；锚点字面量 =
  `{#<锚点>}`（见 §2.10.3「block_id 约定字面量方案」）。内容可以空，标记缺席才违规
  （check 为 warn 级）。
- **准入判据**：有形式后果才是标签。删掉的伪标签「单口」不进本表（无形式后果，
  缺席即信息）。
- **第三谱系根 `view`**：视图的骨架（视图定义 + 输出格式标签）也是段落契约；
  但**输出格式（PPT/HTML/Word）不是标签**——它们是实例级、逐次发布的产物类型，声明在
  模板 `constraints[]` 与 `view-outputs` 段，不进入 `FEATURE_ORDER`（不污染依赖图）。
- **第四谱系根 `app`**（1.6.0）：把 session 当程序用——入口（`app-entry`）+ 只读契约
  （`app-contract`）两段是段落契约；契约本身不做运行时强制（只读只靠文档约定），
  它只是把「这是应用、启动入口与写权限边界在这里」钉在页上。
"""

from __future__ import annotations

from typing import Iterable, Sequence


FEATURE_ORDER: tuple[str, ...] = (
    "topic",
    "task",
    "view",
    "interactive",
    "survey",
    "material",
    "app",
)


FEATURE_SECTIONS: dict[str, tuple[str, ...]] = {
    "topic": (),
    "task": ("goal", "progress", "conclusions"),
    "view": ("view-definition", "view-outputs"),
    "interactive": ("participants",),
    "survey": ("survey",),
    "material": ("materials",),
    "app": ("app-entry", "app-contract"),
}


FEATURE_DEPENDS: dict[str, tuple[tuple[str, ...], ...]] = {
    "topic": (),
    "task": (),
    "view": (),
    "interactive": (("topic",),),
    "survey": (("topic", "task"),),
    "material": (),
    "app": (),
}


FEATURE_SECTION_TITLES: dict[str, str] = {
    "goal": "目标",
    "progress": "进展",
    "conclusions": "结论",
    "view-definition": "视图定义",
    "view-outputs": "输出与格式",
    "participants": "参与方",
    "survey": "调查与来源",
    "materials": "材料",
    "app-entry": "启动入口",
    "app-contract": "只读契约",
}


FEATURE_SECTION_GUIDANCE: dict[str, str] = {
    "goal": "要做什么、为了什么；范围与非目标可随进展充实。",
    "progress": "已经做了什么、下一步做什么；大步骤可另起子任务。",
    "conclusions": "当前结论与产出；结论可有可无，未定论就如实留白。",
    "view-definition": (
        "目标 / 受众 / 传达 / 重点 / 节选范围：选择性是视图存在的理由，缺省不是全面。"
    ),
    "view-outputs": (
        "输出格式标签族（PPT/HTML/Word，与 output_registry 的 pptx/html/docx 同源）："
        "逐项声明已产出/计划产出的格式与落点；一个视图可多输出。"
    ),
    "participants": "参与方逐条登记：姓名/称呼、角色、所属方（双方或多方）。",
    "survey": "来源逐条登记：来源标识、定位（路径或来源 id）、一句话摘要。",
    "materials": "材料逐条登记：材料标识/FileId、一句话摘要、为何相关。",
    "app-entry": (
        "启动入口：怎么跑起来——入口形态（python/node/compiled/cli）、启动命令、"
        "工作目录与端口约定；启动器只是壳，语义以 `__src__/app.json` 为准。"
    ),
    "app-contract": (
        "只读契约：除 `__cache__/<app_id>/` 外不得写任何路径；publish 由 `sa` 执行，"
        "app 自身不改正文、卡与 manifest。只读靠文档约定，不做运行时摘要检测。"
    ),
}


SKILL_HOOK_PREFIX = "skill:"


ANCHOR_LABELS: tuple[str, ...] = (
    "task",
    "view",
    "interactive",
    "survey",
    "material",
    "app",
)


def anchored_parts() -> tuple[str, ...]:
    """启用 ``ANCHOR_LABELS`` 时页内应带 `{#part}` 锚点的段落（单一事实源）。

        `instantiate`（预铺占位块）与 `page.write_body`（段落改写）都从这里取——两处曾各
        维护一份 frozenset， 新增 `view-definition`/`view-outputs` 时暴露了漂移风险。
    """

    return contracted_sections(ANCHOR_LABELS)


def validate_tag(tag: object) -> str:
    """校验一个标签字面量；非法抛 ``ValueError``（模板层会转写为 TemplateError）。"""

    if not isinstance(tag, str) or tag not in FEATURE_ORDER:
        raise ValueError(
            f"标签必须是受控词汇之一 {'/'.join(FEATURE_ORDER)}：{tag!r}"
        )
    return tag


def order_tags(tags: Iterable[str]) -> tuple[str, ...]:
    """按受控词汇顺序归一（去重保序——用于卡里的 `features` 稳定字节）。"""

    seen = set(tags)
    return tuple(label for label in FEATURE_ORDER if label in seen)


def contracted_sections(tags: Iterable[str]) -> tuple[str, ...]:
    """启用标签集合 → 需要的规范化段落（按标签顺序、去重保序）。"""

    parts: list[str] = []
    for label in order_tags(tags):
        for part in FEATURE_SECTIONS[label]:
            if part not in parts:
                parts.append(part)
    return tuple(parts)


def dependency_issues(tags: Sequence[str] | set[str]) -> list[str]:
    """依赖图检查：返回缺口说明（空 = 依赖成立）。

    判定按**依赖序**：先看根标签是否在场，再看每个标签的依赖组。例：启用「互动」
    但宿主没有「话题」→ 返回「互动 依赖 话题（当前标签：…）」。
    """

    present = {label for label in tags if label in FEATURE_ORDER}
    issues: list[str] = []
    for label in order_tags(present):
        for group in FEATURE_DEPENDS[label]:
            if not (set(group) & present):
                wanted = " 或 ".join(group)
                issues.append(
                    f"标签 `{label}` 依赖 {wanted}，当前标签只有 "
                    f"{'/'.join(order_tags(present)) or '（空）'}"
                )
    return issues


def lineage_prefix(root_tag: str | None) -> str:
    """实体 id 前缀由**入口模板的根标签**决定：`task` → `task-`、`view` → `view-`、`app` → `app-`，否则 `ses-`。

        P3-2 收紧（终修轮裁定）：只有**根标签**（entry 模板的 `tag` 字段）参与前缀派生；
        `features[]` 里的特征标签**不参与**——组合里的 `tst-task` 只是段落契约，不把话题
        session 变成任务谱系。语义回顾（01 §2.10.2）：谱系由「核心动词」声明，根标签就是
        这个声明；特征标签描述「多了什么」，不描述「这是什么」。

        1.1.0：第三支谱系 `view`（呈）的入口模板根标签派生 `view-`；输出格式
        （PPT/HTML/Word）不是根标签——它们是视图内部的输出标签族，不改变实体谱系。
        1.6.0：第四支谱系 `app`（用）的入口模板根标签派生 `app-`；`ftl-app` 是特征模板，
        不能直接实例化，`app-` 前缀只能由 `stp-app` 派生。
    """

    if root_tag == "task":
        return "task"
    if root_tag == "view":
        return "view"
    if root_tag == "app":
        return "app"
    return "ses"


__all__ = [
    "ANCHOR_LABELS",
    "FEATURE_DEPENDS",
    "FEATURE_ORDER",
    "FEATURE_SECTION_GUIDANCE",
    "FEATURE_SECTION_TITLES",
    "FEATURE_SECTIONS",
    "SKILL_HOOK_PREFIX",
    "anchored_parts",
    "contracted_sections",
    "dependency_issues",
    "lineage_prefix",
    "order_tags",
    "validate_tag",
]
