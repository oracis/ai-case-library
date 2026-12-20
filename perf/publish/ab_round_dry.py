#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""整轮发布（**干跑/只读**）的串行 vs 并行 A/B 配对测。

口径：`scripts/publish_parallel.py` 缺省干跑 —— 每个平台只跑「选稿 + 全套闸 +
打印将执行的命令」，**不产生任何写操作**。A=串行（`CASE_LIB_PUBLISH_PARALLEL=0`），
B=并行（按浏览器分 lane），同一时段 A,B,A,B 交替。

    python -X utf8 perf/publish/ab_round_dry.py --pairs 3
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
SCRIPT = os.path.join(ROOT, "scripts", "publish_parallel.py")
WALL_RE = re.compile(r"总墙钟 ([0-9.]+)s")


def run_once(parallel):
    env = dict(os.environ)
    env["CASE_LIB_PUBLISH_PARALLEL"] = "1" if parallel else "0"
    t0 = time.time()
    p = subprocess.run([sys.executable, "-X", "utf8", SCRIPT],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, cwd=ROOT)
    wall = time.time() - t0
    m = WALL_RE.search(p.stdout or "")
    rows = re.findall(r"^\s+(\S+)\s+rc=(-?\d+)\s+([0-9.]+)s", p.stdout or "",
                      re.M)
    return {"wall": round(wall, 1),
            "inner_wall": float(m.group(1)) if m else None,
            "rows": [{"platform": a, "rc": int(b), "seconds": float(c)}
                     for a, b, c in rows],
            "rc": p.returncode}


def pct(v, q):
    v = sorted(v)
    if not v:
        return None
    k = max(0, min(len(v) - 1, int(round(q * (len(v) - 1)))))
    return v[k]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=3)
    ap.add_argument("--out", default=os.path.join(HERE, "ab_round_dry.json"))
    a = ap.parse_args()

    rounds = []
    for i in range(a.pairs):
        for par in (False, True):
            r = run_once(par)
            r["round"] = i + 1
            r["mode"] = "parallel" if par else "serial"
            rounds.append(r)
            print("  第 %d 轮 %-8s 墙钟 %6.1fs rc=%d" % (
                i + 1, r["mode"], r["wall"], r["rc"]), flush=True)

    ser = [r["wall"] for r in rounds if r["mode"] == "serial"]
    par = [r["wall"] for r in rounds if r["mode"] == "parallel"]
    res = {
        "rounds": rounds,
        "serial": {"p50": pct(ser, .5), "p75": pct(ser, .75),
                   "min": min(ser), "max": max(ser)},
        "parallel": {"p50": pct(par, .5), "p75": pct(par, .75),
                     "min": min(par), "max": max(par)},
        "speedup_p75": pct(ser, .75) / pct(par, .75),
        "speedup_p50": pct(ser, .5) / pct(par, .5),
    }
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("\n==== 整轮干跑 A/B（%d 对） ====" % a.pairs)
    print("串行 p50=%.1fs p75=%.1fs（%.1f–%.1f）" % (
        res["serial"]["p50"], res["serial"]["p75"],
        res["serial"]["min"], res["serial"]["max"]))
    print("并行 p50=%.1fs p75=%.1fs（%.1f–%.1f）" % (
        res["parallel"]["p50"], res["parallel"]["p75"],
        res["parallel"]["min"], res["parallel"]["max"]))
    print("提速：p75 %.2fx ｜ p50 %.2fx" % (res["speedup_p75"], res["speedup_p50"]))
    last = rounds[-1]
    print("最后一轮各平台：")
    for row in sorted(last["rows"], key=lambda x: -x["seconds"]):
        print("   %-13s %6.1fs rc=%d" % (row["platform"], row["seconds"],
                                          row["rc"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
