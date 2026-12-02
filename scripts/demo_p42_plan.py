#!/usr/bin/env python
"""P4.2 演示：对杀菌剂 fixture 真跑 plan，输出人可读的方案摘要 + 完整 JSON。

用法（在开发仓根）::

    study-arca\\.venv\\Scripts\\python.exe study-arca\\scripts\\demo_p42_plan.py

默认只读 `_fixtures/p-20261020-ag-fungicide`，完整方案写到
`<dev>/.tmp/p42-fungicide-plan.json`（不碰 `_dev/`、不写 fixture）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parents[2]
SRC = DEV_ROOT / "study-arca" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from study_arca.migrate.plan import plan  # noqa: E402
from study_arca.migrate.v0 import scan  # noqa: E402

PROJECT = "p-20261020-ag-fungicide"


def main() -> int:
    parser = argparse.ArgumentParser(description="P4.2 杀菌剂迁移方案演示")
    parser.add_argument("--fixtures", default=str(DEV_ROOT / "_fixtures"))
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument(
        "--out", default=str(DEV_ROOT / ".tmp" / "p42-fungicide-plan.json")
    )
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    snapshot = scan(Path(args.fixtures), project_ids=[args.project])
    result = plan(snapshot)
    out = result.write(args.out)
    data = result.to_dict()

    print("=" * 78)
    print("P4.2 迁移方案初稿（待用户确认）")
    print("=" * 78)
    print(f"项目：{args.project}")
    print(f"快照记录：{data['coverage']['records_total']}；已分组：{data['coverage']['records_covered']}；"
          f"低置信度：{data['coverage']['records_low_confidence']}；覆盖完整：{data['coverage']['complete']}")
    print(f"完整方案：{out}")
    print()
    print("分组（category / 记录数 / 落点 / 置信度）")
    print("-" * 78)
    for group in data["groups"]:
        target = group["target"]
        landing = target["mode"]
        if target.get("template_id"):
            landing += f" + {target['template_id']}"
        print(
            f"  {group['category']:<24} {group['source']['record_count']:>4}  "
            f"{landing:<44} {group['confidence']}"
        )
    print()
    print("preserved-bytes（原字节打包，不解释语义）")
    print("-" * 78)
    for entry in data["preserved"]:
        print(
            f"  {entry['label']:<20} {entry['file_count']:>5} 文件 / "
            f"{entry['bytes'] / 1_048_576:.1f} MiB   <- {entry['source_dir']}"
        )
    print()
    print("语义降级（逐条登记，P4 verify 的 L2 输入）")
    print("-" * 78)
    for item in data["degradations"]:
        print(
            f"  {item['id']:<4} [{item['category']}] {item['severity']:<6} "
            f"影响 {item['affected_records']:>3} 条"
        )
        print(f"       v0：{item['v0_semantics']}")
        print(f"       新：{item['new_expression']}")
        print(f"       丢：{item['lost']}")
    if data["low_confidence"]:
        print()
        print("低置信度（暂停上报，不自行决定）")
        print("-" * 78)
        for item in data["low_confidence"]:
            print(f"  {item['domain']}:{item['legacy_id']}  {item['reason']}")
    else:
        print()
        print("低置信度：0（两 fixture 的记录均有明确映射规则）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
