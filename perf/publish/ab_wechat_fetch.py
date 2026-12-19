#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号只读对账的 A/B 配对测（同一时段交替跑 old / new）。

口径：每轮起一个子进程跑 `wechat_fifo.py` 默认（只读）模式，量墙钟；
A=old（复刻 12-19 之前实现）、B=new（当前工作区），按 A,B,A,B… 交替，
避免机器负载/网络抖动把结论带偏。

    python -X utf8 perf/publish/ab_wechat_fetch.py --pairs 3
"""

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ONCE = os.path.join(HERE, "wechat_fetch_once.py")
WALL_RE = re.compile(r"@@WALL ([0-9.]+)")


def run_once(mode):
    p = subprocess.run([sys.executable, "-X", "utf8", ONCE, "--mode", mode],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    m = WALL_RE.search(p.stderr or "")
    if not m:
        raise RuntimeError("没抓到 @@WALL：%s" % (p.stderr or "")[-400:])
    # 关键产出（对账结果行）也抓出来，证明两条路径结论一致
    summary = ""
    for line in (p.stdout or "").splitlines():
        if "远端对账（只读）" in line:
            summary = line.strip()
            break
    return float(m.group(1)), summary, p.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=3)
    ap.add_argument("--out", default=os.path.join(HERE, "ab_wechat_fetch.json"))
    a = ap.parse_args()

    rows = []
    summaries = {}
    for i in range(a.pairs):
        for mode in ("old", "new"):
            wall, summary, rc = run_once(mode)
            rows.append({"round": i + 1, "mode": mode, "wall": wall, "rc": rc})
            summaries.setdefault(mode, set()).add(summary)
            print("  第 %d 轮 %-3s %6.1fs rc=%d" % (i + 1, mode, wall, rc),
                  flush=True)

    old = [r["wall"] for r in rows if r["mode"] == "old"]
    new = [r["wall"] for r in rows if r["mode"] == "new"]

    def p(v, q):
        v = sorted(v)
        if not v:
            return None
        k = max(0, min(len(v) - 1, int(round(q * (len(v) - 1)))))
        return v[k]

    res = {
        "rows": rows,
        "old": {"n": len(old), "p50": p(old, .5), "p75": p(old, .75),
                "min": min(old), "max": max(old)},
        "new": {"n": len(new), "p50": p(new, .5), "p75": p(new, .75),
                "min": min(new), "max": max(new)},
        "speedup_p75": (p(old, .75) / p(new, .75)) if old and new else None,
        "speedup_p50": (p(old, .5) / p(new, .5)) if old and new else None,
        "summaries": {k: sorted(v) for k, v in summaries.items()},
    }
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("\n==== A/B 配对（公众号只读对账，%d 对） ====" % a.pairs)
    print("old p50=%.1fs p75=%.1fs（%.1f–%.1f）" % (
        res["old"]["p50"], res["old"]["p75"], res["old"]["min"], res["old"]["max"]))
    print("new p50=%.1fs p75=%.1fs（%.1f–%.1f）" % (
        res["new"]["p50"], res["new"]["p75"], res["new"]["min"], res["new"]["max"]))
    print("提速：p75 %.2fx ｜ p50 %.2fx" % (res["speedup_p75"], res["speedup_p50"]))
    same = res["summaries"]["old"] == res["summaries"]["new"]
    print("对账结论一致：%s" % ("是" if same else "否 ⚠"))
    for k, v in res["summaries"].items():
        for line in v:
            print("  [%s] %s" % (k, line))
    return 0


if __name__ == "__main__":
    sys.exit(main())
