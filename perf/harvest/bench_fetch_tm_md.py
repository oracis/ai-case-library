#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_tm_md 基准：固定 40 个真实 slug（perf/harvest/fixture_tm_md.json），
在临时 OUT 目录里真跑 fetch_tm_md.main()（全无缓存），量墙钟与成功/失败数。

不改 tmp/tm_md 与任何台账：把模块级 F.OUT 指到 tmp 下的隔离目录再跑。
串行旧路径对照：CASE_LIB_TM_MD_WORKERS=1（或 CASE_LIB_HARVEST_SERIAL=1）。
"""
import argparse
import contextlib
import importlib
import io
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def run(workers_env=None):
    os.environ.pop("CASE_LIB_HARVEST_SERIAL", None)
    if workers_env is not None:
        os.environ["CASE_LIB_TM_MD_WORKERS"] = str(workers_env)
    else:
        os.environ.pop("CASE_LIB_TM_MD_WORKERS", None)
    import fetch_tm_md as F
    import case_store as CS

    with open(os.path.join(ROOT, "perf", "harvest", "fixture_tm_md.json"),
              encoding="utf-8") as f:
        slugs = json.load(f)
    cands = [{"id": s, "trustmrr_slug": s} for s in slugs]

    out = os.path.join(ROOT, "tmp", "harvest_bench_tm_md")
    if os.path.isdir(out):
        shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)

    o_out = F.OUT
    o_load = F.CSt.load_candidates
    o_cases = CS.load_cases
    buf = io.StringIO()
    F.OUT = out
    F.CSt.load_candidates = lambda path=None: list(cands)
    CS.load_cases = lambda: []
    started = time.time()
    rc = 0
    err = None
    try:
        with contextlib.redirect_stdout(buf):
            F.main()
    except BaseException as exc:                                  # noqa: BLE001
        rc, err = 1, "%s: %s" % (type(exc).__name__, exc)
    finally:
        total = round(time.time() - started, 2)
        F.OUT = o_out
        F.CSt.load_candidates = o_load
        CS.load_cases = o_cases

    summary = {}
    sp = os.path.join(out, "summary.json")
    if os.path.exists(sp):
        with open(sp, encoding="utf-8") as f:
            summary = json.load(f)
    mds = [x for x in os.listdir(out) if x.endswith(".md")]
    tail = buf.getvalue().splitlines()[-8:]
    return {"workers_env": workers_env, "slugs": len(slugs), "total_s": total,
            "rc": rc, "err": err, "summary_keys": len(summary),
            "md_files": len(mds), "stdout_tail": tail}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    res = run(args.workers)
    txt = json.dumps(res, ensure_ascii=False, indent=1)
    print(txt)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt + "\n")
    return 0 if res.get("rc") == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
