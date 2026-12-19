#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""护栏：/api/data 装配结果逐字段一致（generated_at 是实时字段，归一化掉）。

用法：
  python perf/bench/golden_check.py --save      # 优化前：存 golden
  python perf/bench/golden_check.py --verify    # 优化后：对比
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import server  # noqa: E402

GOLDEN = os.path.join(ROOT, "perf", "bench", "golden.json")


def snapshot():
    out = {}
    for private in (False, True):
        p = server.build_payload(include_private=private)
        p.pop("generated_at", None)  # 实时字段，不进 golden
        out["private" if private else "public"] = p
    return out


def canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()

    snap = snapshot()
    if args.save:
        with open(GOLDEN, "w", encoding="utf-8") as fh:
            fh.write(canon(snap))
        print(f"golden 已存：{GOLDEN}（{len(canon(snap))} 字节）")
        return

    if args.verify:
        with open(GOLDEN, "r", encoding="utf-8") as fh:
            golden = fh.read()
        cur = canon(snap)
        if cur == golden:
            print("[OK] golden 一致：public/private 两种装配逐字段相同")
            return
        # 找出差异的顶层键，方便定位
        g = json.loads(golden)
        for scope in ("public", "private"):
            if canon(snap[scope]) != canon(g[scope]):
                for k in set(g[scope]) | set(snap[scope]):
                    if canon(g[scope].get(k)) != canon(snap[scope].get(k)):
                        print(f"[FAIL] {scope}.{k} 不一致")
        sys.exit(1)


if __name__ == "__main__":
    main()
