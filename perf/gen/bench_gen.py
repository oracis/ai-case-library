#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写稿链路基准 / 配对测：真实 LLM 跑 gen_platform_md.main，输出到临时目录。

用法：
  python -X utf8 perf/gen/bench_gen.py --out perf/gen/bench.json
  python -X utf8 perf/gen/bench_gen.py --ids picoo --platforms zhihu,cnblogs,csdn,aliyun,tencentcloud

环境变量（由被测代码读取，原样透传）：
  CASE_LIB_GEN_WORKERS=5   并行线程数（默认 5；1=串行旧行为）
  CASE_LIB_GEN_FAST=1      单次扩写合并去AI味（1=默认；0=旧两次调用）
"""
import argparse
import json
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import gen_platform_md as GM   # noqa: E402
import ai_verify as A          # noqa: E402
import meta_scrub as MS        # noqa: E402
import platform_tone as T      # noqa: E402


def _last_ep():
    fn = getattr(A, "last_endpoint", None)
    if fn is not None:
        try:
            return fn()
        except Exception:
            pass
    return dict(getattr(A, "LAST_ENDPOINT", {}))


def run(ids, platforms, overwrite=True):
    calls = []
    lock = threading.Lock()
    t0 = time.time()
    real_llm = A.llm

    def wrapped(messages, temperature=0.2, max_tokens=None):
        st = time.time()
        try:
            out = real_llm(messages, temperature, max_tokens)
        except Exception as e:
            with lock:
                calls.append({"start": round(st - t0, 2),
                              "sec": round(time.time() - st, 2),
                              "model": _last_ep().get("model", ""),
                              "error": str(e)[:200]})
            raise
        ep = _last_ep()
        with lock:
            calls.append({"start": round(st - t0, 2),
                          "sec": round(time.time() - st, 2),
                          "model": ep.get("model", ""),
                          "tag": ep.get("tag", ""),
                          "max_tokens": max_tokens,
                          "content_len": len(out or "")})
        return out

    tmp = tempfile.mkdtemp(prefix="gen_bench_")
    old_root = GM.ROOT
    old_llm = A.llm
    argv = ["--ids", ids, "--platforms", platforms]
    if overwrite:
        argv.append("--overwrite")
    rc = None
    err = None
    try:
        GM.ROOT = tmp
        A.llm = wrapped
        rc = GM.main_from(argv)
    except Exception as e:                       # noqa: BLE001
        err = "%s: %s" % (type(e).__name__, e)
    finally:
        A.llm = old_llm
        GM.ROOT = old_root
    wall = round(time.time() - t0, 2)

    cases = GM.load_cases()
    outputs = {}
    for cid in [x.strip() for x in ids.split(",") if x.strip()]:
        c = cases.get(cid) or {"id": cid, "name": cid}
        for plat in [x.strip() for x in platforms.split(",") if x.strip()]:
            fp = os.path.join(tmp, "drafts", "newbatch", plat, cid + ".md")
            if not os.path.exists(fp):
                outputs["%s/%s" % (plat, cid)] = {"exists": False}
                continue
            md = open(fp, encoding="utf-8").read()
            outputs["%s/%s" % (plat, cid)] = {
                "exists": True,
                "chars": GM.body_char_count(md),
                "red_hits": len(MS.scan(md)),
                "tone_comments": md.count("<!-- 调性体检："),
                "tone_hits": T.tone_issues(plat, GM.make_title(
                    c, money=True, platform=plat), md),
            }
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

    return {
        "task": "gen_platform_md main bench",
        "env": {k: os.environ.get(k) for k in
                ("CASE_LIB_GEN_WORKERS", "CASE_LIB_GEN_FAST",
                 "CASE_LIB_AI_MODEL") if os.environ.get(k) is not None},
        "ids": ids, "platforms": platforms,
        "wall_sec": wall, "rc": rc, "error": err,
        "llm_calls": len(calls),
        "llm_sum_sec": round(sum(c.get("sec", 0) for c in calls), 2),
        "calls": calls,
        "outputs": outputs,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="picoo")
    ap.add_argument("--platforms",
                    default="zhihu,cnblogs,csdn,aliyun,tencentcloud")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    r = run(a.ids, a.platforms)
    line = json.dumps(r, ensure_ascii=False)
    print("BENCH", line)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(r, ensure_ascii=False, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
