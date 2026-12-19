#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""任意**只读**命令的 old/new 配对测（cdp_core 上下文修复的跨平台验证）。

`old` = 把 `CDP._enable_and_grab_context` 换回 2026-12-19 之前的实现
（`send()` 发 Runtime.enable、读 `params.id`、等满 timeout）；
`new` = 当前工作区实现。其余代码完全相同。

⚠ 只用来跑**只读**子命令（列草稿/查状态/回读列表），别拿它跑真发。

    python -X utf8 perf/publish/ab_cmd.py --pairs 2 -- \
        scripts/xhs_publish.py drafts
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
RUNNER = os.path.join(HERE, "ab_runner.py")


def run_once(mode, cmd):
    t0 = time.time()
    p = subprocess.run([sys.executable, "-X", "utf8", RUNNER, mode] + cmd,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=ROOT)
    wall = time.time() - t0
    return {"wall": round(wall, 1), "rc": p.returncode,
            "tail": (p.stdout or "")[-600:], "err": (p.stderr or "")[-400:]}


def pct(v, q):
    v = sorted(v)
    if not v:
        return None
    k = max(0, min(len(v) - 1, int(round(q * (len(v) - 1)))))
    return v[k]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=2)
    ap.add_argument("--out", default=os.path.join(HERE, "ab_cmd.json"))
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = [c for c in a.cmd if c != "--"]
    if not cmd:
        print(__doc__)
        return 2

    rows = []
    for i in range(a.pairs):
        for mode in ("old", "new"):
            r = run_once(mode, cmd)
            r["round"] = i + 1
            r["mode"] = mode
            rows.append(r)
            print("  第 %d 轮 %-3s %6.1fs rc=%d" % (i + 1, mode, r["wall"],
                                                     r["rc"]), flush=True)
            if r["rc"] != 0:
                print("     stderr: %s" % r["err"].replace("\n", " ")[:200])

    old = [r["wall"] for r in rows if r["mode"] == "old"]
    new = [r["wall"] for r in rows if r["mode"] == "new"]
    res = {"cmd": cmd, "rows": rows,
           "old": {"p50": pct(old, .5), "p75": pct(old, .75)},
           "new": {"p50": pct(new, .5), "p75": pct(new, .75)},
           "speedup_p75": (pct(old, .75) / pct(new, .75)) if new else None}
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("\n==== A/B：%s ====" % " ".join(cmd))
    print("old p50=%.1fs p75=%.1fs ｜ new p50=%.1fs p75=%.1fs ｜ p75 提速 %.2fx"
          % (res["old"]["p50"], res["old"]["p75"], res["new"]["p50"],
             res["new"]["p75"], res["speedup_p75"] or 0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
