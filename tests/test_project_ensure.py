"""`sa project ensure`：受管文件幂等对齐（record 字段 / dotfile 规则 / hooks）。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from study_arca import arca as arca_ops
from study_arca import blob_transport, cli, project_ensure
from study_arca import refs, version_control as VC


def _new_project(tmp_path: Path) -> Path:
    cache = tmp_path / "cfg" / "spaces.json"
    arca_root = tmp_path / "arca"
    space_root = arca_root / "research"
    arca_ops.init_arca(arca_root, name="demo", cache_path=cache)
    arca_ops.create_space(arca_root, name="research", cache_path=cache)
    payload = arca_ops.new_project(
        space_root,
        title="Demo",
        slug="demo",
        date=datetime(2026, 12, 9),
        cache_path=cache,
    )
    return Path(payload["project_ref"])


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


LEGACY_GITIGNORE = (
    "# 用户注释：草稿不进 git\n"
    "drafts/\n"
    "# --- study-arca 受管（版本链）---\n"
    "# blob 域不进 git：每个 Page 的 files/objects/ 任意深度\n"
    "**/files/objects/\n"
    "# 临时/派生目录\n"
    ".arca/tmp/\n"
    "# 报告派生件（预览 / 中间物 / plan·layout 缓存）；交付物走对象区\n"
    "**/files/report/*/plans/\n"
    "**/files/report/*/previews/\n"
    "**/files/report/*/artifacts/\n"
    "report/*/plans/\n"
    "report/*/previews/\n"
    "report/*/artifacts/\n"
)


def _drop_record_field(root: Path, field: str) -> list[str]:
    """模拟旧模板 record：删掉某字段，按原格式写回；返回剩余键序。"""

    path = root / refs.PROJECT_RECORD_NAME
    record = json.loads(path.read_text(encoding="utf-8"))
    keys = [key for key in record if key != field]
    record = {key: record[key] for key in keys}
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return keys


def test_ensure_new_project_is_already_aligned(tmp_path):
    root = _new_project(tmp_path)

    receipt = project_ensure.ensure(root)

    assert receipt["status"] == "ok"
    assert receipt["changed"] == []
    assert receipt["removed_rules"] == []
    assert receipt["added_rules"] == []
    assert receipt["mode"] == "local"


def test_ensure_migrates_legacy_gitignore_and_backfills_record(tmp_path):
    root = _new_project(tmp_path)
    (root / ".gitignore").write_text(LEGACY_GITIGNORE, encoding="utf-8")
    (root / ".gitattributes").write_text("* -text\n", encoding="utf-8")
    original_keys = _drop_record_field(root, "blob_transport")

    receipt = project_ensure.ensure(root)

    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    # 旧受管规则全部迁走
    for stale in VC.LEGACY_GITIGNORE_RULES:
        assert stale not in VC._active_rules(gitignore), stale
    assert receipt["removed_rules"] == list(VC.LEGACY_GITIGNORE_RULES)
    # 当前受管规则补齐（含现行 report/*/... 规则）
    for rule in VC.GITIGNORE_RULES:
        assert rule in VC._active_rules(gitignore), rule
    # 用户行/用户注释保留
    assert "drafts/" in gitignore
    assert "# 用户注释：草稿不进 git" in gitignore
    # .gitattributes 说明行补齐，规则不重复
    attributes = (root / ".gitattributes").read_text(encoding="utf-8")
    assert VC._GITATTRIBUTES_COMMENTS[VC.GITATTRIBUTES_RULE] in attributes
    assert attributes.count(VC.GITATTRIBUTES_RULE) == 1
    # P3-3：说明行并入既有位置，不新开/累积受管段；二次 ensure 字节不变
    assert attributes.count(VC._MANAGED_MARKER) <= 1
    attrs_bytes = (root / VC.GITATTRIBUTES_NAME).read_bytes()
    assert project_ensure.ensure(root)["changed"] == []
    assert (root / VC.GITATTRIBUTES_NAME).read_bytes() == attrs_bytes

    record = json.loads((root / refs.PROJECT_RECORD_NAME).read_text(encoding="utf-8"))
    assert record["blob_transport"] == "local"
    # 键序：原有键顺序不变，新字段追加在末尾
    assert list(record.keys()) == [*original_keys, "blob_transport"]


def test_ensure_is_idempotent_and_byte_stable(tmp_path):
    root = _new_project(tmp_path)
    (root / ".gitignore").write_text(LEGACY_GITIGNORE, encoding="utf-8")
    _drop_record_field(root, "blob_transport")

    project_ensure.ensure(root)
    tracked = [
        root / refs.PROJECT_RECORD_NAME,
        root / VC.GITATTRIBUTES_NAME,
        root / VC.GITIGNORE_NAME,
    ]
    first = {path.name: _sha256(path) for path in tracked}

    second = project_ensure.ensure(root)

    assert second["changed"] == []
    assert second["removed_rules"] == []
    assert second["added_rules"] == []
    assert {path.name: _sha256(path) for path in tracked} == first


def test_ensure_lfs_swap_writes_lfs_rule_and_excludes(tmp_path):
    root = _new_project(tmp_path)
    blob_transport.write_mode(root, "lfs-swap")
    # 一个已切到 LFS 的项目：对象区忽略规则应已被移除
    VC.remove_gitignore_rule(root, VC.GITIGNORE_OBJECTS_RULE)

    receipt = project_ensure.ensure(root)

    assert receipt["mode"] == "lfs-swap"
    attributes = (root / VC.GITATTRIBUTES_NAME).read_text(encoding="utf-8")
    assert VC.GITATTRIBUTES_LFS_RULE in attributes
    exclude = VC.local_exclude_path(root).read_text(encoding="utf-8")
    for rule in VC.LFS_HOOK_EXCLUDES:
        assert rule in VC._active_rules(exclude), rule
    assert receipt["hooks"]["excludes_written"] is True

    second = project_ensure.ensure(root)
    assert second["changed"] == []
    assert second["hooks"]["excludes_written"] is False


def test_ensure_local_project_has_no_lfs_rules(tmp_path):
    root = _new_project(tmp_path)

    project_ensure.ensure(root)

    attributes = (root / VC.GITATTRIBUTES_NAME).read_text(encoding="utf-8")
    assert "filter=lfs" not in attributes
    exclude_path = VC.local_exclude_path(root)
    exclude = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
    assert not (set(VC.LFS_HOOK_EXCLUDES) & VC._active_rules(exclude))


def test_ensure_then_check_and_verify_are_ok(tmp_path, capsys):
    root = _new_project(tmp_path)

    project_ensure.ensure(root)
    assert cli.main(["project", "check", str(root)]) == 0
    assert cli.main(["verify", str(root)]) == 0


def test_ensure_json_output_is_single_line(tmp_path, capsys):
    root = _new_project(tmp_path)

    assert cli.main(["project", "ensure", str(root), "--json"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    payload = json.loads(out[0])
    assert payload["status"] == "ok"
    assert payload["changed"] == []


def test_ensure_human_summary_goes_to_stderr(tmp_path, capsys):
    root = _new_project(tmp_path)

    assert cli.main(["project", "ensure", str(root)]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "project ensure" in captured.err


def test_ensure_failure_exits_nonzero(tmp_path, capsys):
    not_a_project = tmp_path / "plain"
    not_a_project.mkdir()

    assert cli.main(["project", "ensure", str(not_a_project)]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_ensure_invalid_record_mode_is_project_error(tmp_path, capsys):
    root = _new_project(tmp_path)
    record_path = root / refs.PROJECT_RECORD_NAME
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["blob_transport"] = "bogus"
    record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    assert cli.main(["project", "ensure", str(root)]) == 2
    err = capsys.readouterr().err
    assert "[ERROR]" in err
    assert "bogus" in err
    assert "Traceback" not in err


def _rewrite_record(root: Path, *, indent: str = "  ", eol: str = "\n") -> None:
    """按指定缩进/行尾重写 record（删掉 blob_transport，模拟旧模板）。"""

    path = root / refs.PROJECT_RECORD_NAME
    record = json.loads(path.read_text(encoding="utf-8"))
    record.pop("blob_transport", None)
    body = json.dumps(record, ensure_ascii=False, indent=indent)
    if eol != "\n":
        body = body.replace("\n", eol)
    body += eol
    path.write_bytes(body.encode("utf-8"))


def test_ensure_mode_field_keeps_tab_indent_and_lf(tmp_path):
    root = _new_project(tmp_path)
    _rewrite_record(root, indent="\t", eol="\n")

    blob_transport.ensure_mode_field(root)

    data = (root / refs.PROJECT_RECORD_NAME).read_bytes()
    assert b"\r" not in data
    assert b'\t"blob_transport": "local"' in data
    assert json.loads(data.decode("utf-8"))["blob_transport"] == "local"


def test_ensure_mode_field_keeps_crlf(tmp_path):
    root = _new_project(tmp_path)
    _rewrite_record(root, indent="  ", eol="\r\n")

    blob_transport.ensure_mode_field(root)

    data = (root / refs.PROJECT_RECORD_NAME).read_bytes()
    assert b"\r\n" in data
    # 所有行尾都是 CRLF，没有裸 LF
    assert data.replace(b"\r\n", b"").count(b"\n") == 0
    assert b'"blob_transport": "local"' in data


def test_ensure_mode_field_single_line_keeps_prefix_bytes(tmp_path):
    root = _new_project(tmp_path)
    record_path = root / refs.PROJECT_RECORD_NAME
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record.pop("blob_transport", None)
    compact = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    record_path.write_bytes(compact.encode("utf-8"))

    blob_transport.ensure_mode_field(root)

    data = (record_path).read_bytes()
    # 除根 `}` 前插入的新字段外，原有紧凑内容逐字节保留
    assert data.startswith(compact[:-1].encode("utf-8"))
    loaded = json.loads(data.decode("utf-8"))
    assert loaded["blob_transport"] == "local"
    assert list(loaded)[-1] == "blob_transport"


def test_ensure_attributes_comment_merges_into_existing_section(tmp_path):
    root = _new_project(tmp_path)
    comment = VC._GITATTRIBUTES_COMMENTS[VC.GITATTRIBUTES_RULE]
    (root / ".gitattributes").write_text(
        f"{VC._MANAGED_MARKER}\n{VC.GITATTRIBUTES_RULE}\n", encoding="utf-8"
    )

    project_ensure.ensure(root)

    text = (root / ".gitattributes").read_text(encoding="utf-8")
    assert text == f"{VC._MANAGED_MARKER}\n{comment}\n{VC.GITATTRIBUTES_RULE}\n"
    assert text.count(VC._MANAGED_MARKER) == 1
    before = (root / ".gitattributes").read_bytes()
    assert project_ensure.ensure(root)["changed"] == []
    assert (root / ".gitattributes").read_bytes() == before


def test_ensure_keeps_user_comment_above_legacy_rule(tmp_path):
    root = _new_project(tmp_path)
    (root / ".gitignore").write_text(
        "# --- study-arca 受管（版本链）---\n"
        "# 我的备注：这一行紧贴旧规则\n"
        "**/files/objects/\n",
        encoding="utf-8",
    )

    first = project_ensure.ensure(root)
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")

    assert "**/files/objects/" not in VC._active_rules(gitignore)
    assert "# 我的备注：这一行紧贴旧规则" in gitignore
    assert first["removed_rules"] == ["**/files/objects/"]

    second = project_ensure.ensure(root)
    assert second["changed"] == []


def test_ensure_lfs_mode_does_not_delete_objects_ignore(tmp_path):
    root = _new_project(tmp_path)
    blob_transport.write_mode(root, "lfs-swap")
    # 首次 ensure 补齐 LFS 属性/exclude；对象区忽略行仍留着（此处不由 ensure 删除）
    project_ensure.ensure(root)
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    assert VC.GITIGNORE_OBJECTS_RULE in VC._active_rules(gitignore)

    second = project_ensure.ensure(root)
    assert second["changed"] == []
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    assert VC.GITIGNORE_OBJECTS_RULE in VC._active_rules(gitignore)

