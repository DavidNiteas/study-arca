"""包内数据（``src/study_arca/resources/``）的唯一读取入口（P5.1 包数据化）。

纪律（对齐 ``tech-deep-dive`` §2 与 ``arca_forge.skills``）：

* 只用 :func:`importlib.resources.files`，**禁止** ``Path(__file__).parent`` 拼数据路径；
* 文本一律按 UTF-8 显式解码（Windows locale 是 GBK）；
* 需要真实文件系统路径（``shutil.copytree`` / 第三方 C 扩展）时用 :func:`resource_path`；
  Python 3.11 的 ``as_file`` 不支持目录，故这里直接取 ``Traversable`` 的路径形态
  （editable 与 pip wheel 安装都是真实目录；zipimport 不在支持范围）。

数据布局::

    src/study_arca/resources/
        templates/   # 产品自带模板资产（builtin/archive/dialect/output/ppt/...）
        docs/        # 产品文档（含中文名）
        skills/      # skill 资产（协议 skill + agent skill）
"""

from __future__ import annotations

from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

#: 资源所属包（正式发行名 study-arca，导入名 study_arca）。
PACKAGE = "study_arca"

#: 包内资源根目录名。
RESOURCES_DIR = "resources"


def resources_root() -> Traversable:
    """返回 ``study_arca/resources`` 节点。"""

    return files(PACKAGE).joinpath(RESOURCES_DIR)


def resource_node(*parts: str) -> Traversable:
    """返回 ``resources/<parts...>`` 节点。"""

    return resources_root().joinpath(*parts)


def resource_bytes(*parts: str) -> bytes:
    """按字节读取资源文件。"""

    return resource_node(*parts).read_bytes()


def resource_text(*parts: str) -> str:
    """按 UTF-8 读取资源文本（显式解码，不依赖 locale）。"""

    return resource_bytes(*parts).decode("utf-8")


def resource_path(*parts: str) -> Path:
    """返回资源节点的真实文件系统路径（用于目录复制或第三方库）。

    打包安装（editable / wheel）下 ``files()`` 解析为 ``pathlib.Path``；
    调用方应自行判断 ``is_dir()/is_file()``，缺失时由调用方决定如何报错。
    """

    return Path(str(resource_node(*parts)))


def resource_dir(*parts: str) -> Path:
    """返回资源目录路径；不存在时抛 :class:`FileNotFoundError`。"""

    path = resource_path(*parts)
    if not path.is_dir():
        raise FileNotFoundError(
            f"包内资源目录缺失：{'/'.join(parts)}（{path}）"
        )
    return path
