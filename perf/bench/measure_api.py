#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""进程内测 /api/data 的数据装配链路（build_payload）基线。

不依赖 playwright / 网络，直接在进程里 import server 反复调用 build_payload，
报 p50/p75/p95（毫秒），并把各段拆开。用同一脚本测优化前后，口径一致。

用法：
  python perf/bench/measure_api.py --out perf/bench/api_before.json
  python perf/bench/measure_api.py --out perf/bench/api_after.json
"""
import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import server  # noqa: E402


def pct(values, p):
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    if len(v) == 1:
        return round(v[0], 3)
    return round(statistics.quantiles(v, n=100, method="inclusive")[p - 1], 3)


def stat_block(name, times, extra=None):
    d = {
        "p50": pct(times, 50),
        "p75": pct(times, 75),
        "p95": pct(times, 95),
        "min": round(min(times), 3),
        "max": round(max(times), 3),
    }
    if extra:
        d.update(extra)
    print(f"{name:26s} p50={d['p50']:>8} p75={d['p75']:>8} p95={d['p95']:>8} ms")
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    # 预热一次，排除 import / lazy 初始化的首帧开销（首帧单独记）
    t0 = time.perf_counter()
    first = server.build_payload(include_private=False)
    first_ms = (time.perf_counter() - t0) * 1000

    full = []
    serial = []
    for _ in range(args.runs):
        t = time.perf_counter()
        payload = server.build_payload(include_private=False)
        full.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        serial.append((time.perf_counter() - t) * 1000)

    # 拆解：各数据源读取
    def time_call(fn, n=8):
        out = []
        for _ in range(n):
            t = time.perf_counter()
            fn()
            out.append((time.perf_counter() - t) * 1000)
        return out

    parts = {
        "load_json(cases)": time_call(lambda: server.load_json("cases")),
        "load_json(inbox)": time_call(lambda: server.load_json("inbox")),
        "load_json(sources)": time_call(lambda: server.load_json("sources")),
        "load_json(graveyard)": time_call(lambda: server.load_json("graveyard")),
        "load_json(anti_cases)": time_call(lambda: server.load_json("anti_cases")),
        "load_json(candidates)": time_call(lambda: server.load_json("candidates")),
        "load_site()": time_call(server.load_site),
        "load_verifications()": time_call(server.load_verifications),
    }

    n_cases = len(payload["cases"])
    n_inbox = len(payload["inbox"])
    result = {
        "first_call_ms": round(first_ms, 3),
        "build_payload": stat_block("build_payload (full)", full,
                                    {"bytes_json": len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))}),
        "json_serialize": stat_block("json.dumps", serial),
        "parts": {k: stat_block(k, v) for k, v in parts.items()},
        "counts": {"cases": n_cases, "inbox": n_inbox},
        "runs": args.runs,
    }
    with open(os.path.join(ROOT, args.out), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print(f"\n写入 {args.out}")


if __name__ == "__main__":
    main()
