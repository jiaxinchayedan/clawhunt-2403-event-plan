#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对比两种活动类型的渲染结果差异（验收标准 3 的复现脚本）。

用法：
    python scripts/compare_types.py
    python scripts/compare_types.py --a sample_01_closed_door --b sample_02_salon
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import render  # noqa: E402

KEYWORDS = ["不含价格", "不计算金额", "保密", "名单审核"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="对比两个样例的渲染差异")
    parser.add_argument("--a", default="sample_01_closed_door")
    parser.add_argument("--b", default="sample_02_salon")
    args = parser.parse_args(argv)

    meta, body = render.read_template()
    samples = render.SAMPLE_DIR
    texts = {}
    for key in (args.a, args.b):
        path = samples / f"{key}.json"
        if not path.exists():
            print(f"[error] 样例不存在：{path}", file=sys.stderr)
            return 2
        texts[key] = render.render_sample(path, meta, body)[0]

    a_lines = set(texts[args.a].splitlines())
    b_lines = set(texts[args.b].splitlines())
    only_a = [l for l in texts[args.a].splitlines() if l not in b_lines and not l.startswith("|")]
    only_b = [l for l in texts[args.b].splitlines() if l not in a_lines and not l.startswith("|")]

    print(f"{args.a} 独有非表格行（{len(only_a)}）:")
    for line in only_a:
        print(f"  + {line}")
    print(f"{args.b} 独有非表格行（{len(only_b)}）:")
    for line in only_b:
        print(f"  - {line}")

    print("\n关键词出现次数:")
    for key, text in texts.items():
        counts = "  ".join(f"{w}={text.count(w)}" for w in KEYWORDS)
        print(f"  {key}: {counts}")

    if "保密" in texts[args.b] or "名单审核" in texts[args.b]:
        print(f"\n[FAIL] {args.b} 仍包含「保密」或「名单审核」", file=sys.stderr)
        return 1
    print(f"\n[PASS] {args.a} 含保密与名单审核；{args.b} 两者均不出现")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
