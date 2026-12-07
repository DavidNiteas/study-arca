"""文本 / blob 分类器（version-chain M2-A）：三层判据的边界用例。"""

from __future__ import annotations

import json

import pytest

from study_arca import blob_policy as B


def classify(name: str, data: bytes, threshold: int = B.DEFAULT_LARGE_TEXT_THRESHOLD):
    return B.classify(name, data, threshold_bytes=threshold)


# ---------------------------------------------------------------------------
# 正常文本不误判
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,data",
    [
        ("notes.md", "# 标题\n\n正文\n".encode("utf-8")),
        ("card.json", b'{"schema": "sa.session/1"}'),
        ("script.py", b"def main():\n    return 0\n"),
        ("LICENSE", b"MIT License\n"),
        ("empty.txt", b""),
        ("empty", b""),
        ("short.txt", "短文本".encode("utf-8")),
        ("svg-as-text.xml", b"<svg><rect/></svg>"),
    ],
)
def test_plain_text_is_text(name, data):
    result = classify(name, data)
    assert result.kind == B.KIND_TEXT, result
    assert result.size == len(data)


# ---------------------------------------------------------------------------
# 1) 类型硬拒
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["a.pdf", "photo.PNG", "archive.zip", "tool.exe", "font.ttf", "data.db", "clip.mp4"],
)
def test_known_blob_extension_is_blob_even_if_content_is_ascii(name):
    result = classify(name, b"plain ascii payload\n")
    assert result.kind == B.KIND_BLOB
    assert result.reason == "known_blob_extension"


def test_known_blob_extension_beats_text_content():
    # .pdf 内容即使完全可读也按 blob（类型硬拒优先于嗅探）
    result = classify("evidence.pdf", b"%PDF-1.7\n")
    assert result.kind == B.KIND_BLOB
    assert result.detected_ext == ".pdf"


# ---------------------------------------------------------------------------
# 2) 内容嗅探
# ---------------------------------------------------------------------------


def test_nul_byte_is_blob_regardless_of_extension():
    result = classify("notes.md", b"text\x00binary")
    assert result.kind == B.KIND_BLOB
    assert result.reason == "nul_byte"


def test_invalid_utf8_is_blob_regardless_of_extension():
    result = classify("notes.txt", b"\xff\xfe\xfa")
    assert result.kind == B.KIND_BLOB
    assert result.reason == "invalid_utf8"


def test_utf8_multibyte_is_still_text():
    result = classify("notes.md", "中文正文\n".encode("utf-8"))
    assert result.kind == B.KIND_TEXT


# ---------------------------------------------------------------------------
# 3) 大小阈值
# ---------------------------------------------------------------------------


def test_over_threshold_text_is_large_text():
    payload = b"x" * 11
    result = classify("long.md", payload, threshold=10)
    assert result.kind == B.KIND_LARGE_TEXT
    assert result.reason == "over_threshold"
    assert result.size == 11


def test_exactly_threshold_is_text():
    payload = b"x" * 10
    result = classify("edge.md", payload, threshold=10)
    assert result.kind == B.KIND_TEXT


def test_blob_extension_wins_over_size():
    result = classify("big.zip", b"x" * 100, threshold=10)
    assert result.kind == B.KIND_BLOB


# ---------------------------------------------------------------------------
# 项目级阈值配置
# ---------------------------------------------------------------------------


def test_threshold_prefers_project_json_then_record_json(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "__record__.json").write_text(
        json.dumps({"schema": "sa.project/1", "git": {"large_text_threshold_bytes": 2048}}),
        encoding="utf-8",
    )
    assert B.large_text_threshold(project) == 2048

    (project / "project.json").write_text(
        json.dumps({"git": {"large_text_threshold_bytes": 4096}}), encoding="utf-8"
    )
    assert B.large_text_threshold(project) == 4096


@pytest.mark.parametrize("value", [0, -1, True, "1024", None])
def test_invalid_threshold_falls_back_to_default(tmp_path, value):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "__record__.json").write_text(
        json.dumps({"schema": "sa.project/1", "git": {"large_text_threshold_bytes": value}}),
        encoding="utf-8",
    )
    assert B.large_text_threshold(project) == B.DEFAULT_LARGE_TEXT_THRESHOLD
