"""study-arca git hooks（version-chain M2-B）。

`pre-commit` 是机制的第二道闸：即使有人绕过 `managed_write`，staged 的 blob /
未注册超阈值文本 / 对象区文件也不得进入 git。

- 分类逻辑**只**调用 :mod:`study_arca.blob_policy` 与 :mod:`study_arca.large_text`；
- hook 脚本只做「定位解释器 + 交给本包」，分类在 Python 侧；
- 解释器/模块不可用 => fail-closed（拒绝提交并给修复指引）。
"""

from __future__ import annotations

__all__: list[str] = []
