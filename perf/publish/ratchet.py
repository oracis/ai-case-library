#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布链棘轮：把最近一次实测的 p75 与 `ceilings.json` 的上限比，只许降不许升。

    python -X utf8 perf/publish/ratchet.py

任一项超上限 ⇒ rc=1（该次改动应回退）。缺实测文件 ⇒ 该项跳过并如实打印。
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    p = os.path.join(HERE, name)
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def main():
    ceil = load("ceilings.json") or {}
    checks = []

    w = load("ab_wechat_fetch.json")
    if w:
        checks.append(("wechat_readonly_p75", w["new"]["p75"],
                       ceil.get("wechat_readonly_p75", {}).get("ceiling")))
    for key, fn in (("xhs_drafts_p75", "ab_cmd.json"),
                    ("toutiao_drafts_p75", "ab_cmd_toutiao.json")):
        d = load(fn)
        if d:
            checks.append((key, d["new"]["p75"],
                           ceil.get(key, {}).get("ceiling")))
    r = load("ab_round_dry.json")
    if r:
        checks.append(("round_dry_parallel_p75", r["parallel"]["p75"],
                       ceil.get("round_dry_parallel_p75", {}).get("ceiling")))

    bad = 0
    for key, val, cap in checks:
        if cap is None:
            print("  ? %-26s 实测 %.1fs（无上限）" % (key, val))
            continue
        ok = val <= cap
        bad += 0 if ok else 1
        print("  %s %-26s 实测 %6.1fs ≤ 上限 %6.1fs" % (
            "✓" if ok else "✗", key, val, cap))
    if not checks:
        print("  （没有可用的实测文件，先跑 ab_wechat_fetch.py / ab_cmd.py / "
              "ab_round_dry.py）")
    print("棘轮：%s" % ("全绿" if not bad else "%d 项超上限 ⇒ 回退" % bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
