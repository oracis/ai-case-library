#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""棘轮：/api/data 端点 p75 只许降不许升。

用法：
  python perf/bench/ratchet.py init  --result perf/bench/http_paired.json --ceilings perf/bench/ceilings.json
  python perf/bench/ratchet.py check --result perf/bench/http_paired.json --ceilings perf/bench/ceilings.json [--update]

比较 B（优化版）的 p75（毫秒）。变差（超 5% 容差）退出码 1。
"""
import argparse
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["init", "check"])
    ap.add_argument("--result", required=True)
    ap.add_argument("--ceilings", required=True)
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--tolerance", type=float, default=0.05)
    args = ap.parse_args()

    with open(os.path.join(ROOT, args.result), encoding="utf-8") as fh:
        r = json.load(fh)
    value = r["B_cached"]["summary"]["p75"]
    key = "api_data::p75_ms"

    cpath = os.path.join(ROOT, args.ceilings)
    try:
        with open(cpath, encoding="utf-8") as fh:
            ceilings = json.load(fh)
    except FileNotFoundError:
        ceilings = {}

    if args.action == "init":
        ceilings[key] = value
        print(f"上限已记下：{key} = {value} ms")
    else:
        if key not in ceilings:
            print("没有上限记录，先 init", file=sys.stderr)
            sys.exit(2)
        limit = ceilings[key]
        allowed = limit * (1 + args.tolerance)
        if value > allowed:
            print(f"✗ 变差：{key} = {value}，上限 {limit}（容差内最多 {allowed:.1f}）")
            sys.exit(1)
        print(f"✓ {key} = {value} ms，上限 {limit} ms")
        if value < limit and args.update:
            ceilings[key] = value
            print(f"  上限下调到 {value} ms")

    with open(cpath, "w", encoding="utf-8") as fh:
        json.dump(ceilings, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    import sys  # noqa: E402
    main()
