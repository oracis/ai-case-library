#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集（获取源数据）基准：在沙箱数据目录里真跑 harvest.main()，分阶段计时。

为什么要在沙箱里跑：
  harvest.py 会写 data/inbox.json、inbox_archive.json、last_harvest.json、
  trustmrr_profiles.json、ih_slugs.json。基准不能碰真队列（红线：整份重写
  的脚本不与晋升/发布并发），所以把用到的数据文件复制到 tmp 下的沙箱目录，
  把 harvest.DATA_DIR 指过去再跑。真实数据文件一个字节都不动。

测什么：
  · total_s：一次完整采集的墙钟（含抓取、过滤、入队、落盘、简报）
  · phases：每个阶段函数实际耗时（harvest_hn / harvest_indiehackers /
    harvest_trustmrr / harvest_trustmrr_sitemap / enrich_added / prune+save …）
  · calls：外部请求计数（http_json / _fetch_html / _fetch_html_bounded /
    _fetch_text）与观测到的最大并发请求数
  · counts：各阶段返回条数、新增条数

用法：
  python -X utf8 perf/harvest/bench_harvest.py --source all --limit 40 --out perf/harvest/after.json
  python -X utf8 perf/harvest/bench_harvest.py --source all --limit 40 --dry-run
  CASE_LIB_HARVEST_SERIAL=1 python -X utf8 perf/harvest/bench_harvest.py ...  # 串行旧路径对照
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

SANDBOX_FILES = (
    "inbox.json", "inbox_archive.json", "last_harvest.json",
    "trustmrr_profiles.json", "ih_slugs.json", "candidates.json",
    "sources.json", "arrclub.json",
)


def _prepare_sandbox():
    base = os.path.join(ROOT, "tmp", "harvest_bench_data")
    if os.path.isdir(base):
        shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)
    for name in SANDBOX_FILES:
        src = os.path.join(ROOT, "data", name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(base, name))
    return base


def run(source="all", limit=40, dry_run=False, extra_argv=None):
    import harvest as H

    sandbox = _prepare_sandbox()
    orig_dir = H.DATA_DIR
    H.DATA_DIR = sandbox

    lock = threading.Lock()
    counters = {"calls": {}, "active": 0, "max_active": 0}
    phases = {}
    counts = {}

    def _wrap_net(name, fn):
        def wrapped(*a, **kw):
            with lock:
                counters["calls"][name] = counters["calls"].get(name, 0) + 1
                counters["active"] += 1
                if counters["active"] > counters["max_active"]:
                    counters["max_active"] = counters["active"]
            try:
                return fn(*a, **kw)
            finally:
                with lock:
                    counters["active"] -= 1
        wrapped.__name__ = getattr(fn, "__name__", name)
        return wrapped

    net_orig = {}
    for name in ("http_json", "_fetch_html", "_fetch_html_bounded", "_fetch_text"):
        fn = getattr(H, name, None)
        if callable(fn):
            net_orig[name] = fn
            setattr(H, name, _wrap_net(name, fn))

    phase_names = ("harvest_hn", "harvest_indiehackers", "harvest_producthunt",
                   "harvest_trustmrr", "harvest_trustmrr_sitemap",
                   "harvest_arr_club", "harvest_toolify", "enrich_added",
                   "prune_inbox", "write_report")
    phase_orig = {}

    def _wrap_phase(name, fn):
        def wrapped(*a, **kw):
            t0 = time.time()
            r = fn(*a, **kw)
            dt = time.time() - t0
            with lock:
                phases[name] = round(phases.get(name, 0.0) + dt, 2)
                if isinstance(r, list):
                    counts[name] = counts.get(name, 0) + len(r)
                elif isinstance(r, tuple) and r and isinstance(r[0], list):
                    counts[name] = counts.get(name, 0) + len(r[0])
            return r
        wrapped.__name__ = getattr(fn, "__name__", name)
        return wrapped

    for name in phase_names:
        fn = getattr(H, name, None)
        if callable(fn):
            phase_orig[name] = fn
            setattr(H, name, _wrap_phase(name, fn))

    argv = ["harvest.py", "--source", source, "--limit", str(limit)]
    if dry_run:
        argv.append("--dry-run")
    argv += list(extra_argv or [])

    buf = io.StringIO()
    old_argv = sys.argv
    started = time.time()
    rc = 1
    err = None
    try:
        sys.argv = argv
        with contextlib.redirect_stdout(buf):
            rc = H.main()
    except BaseException as exc:                                # noqa: BLE001
        err = "%s: %s" % (type(exc).__name__, exc)
    finally:
        total = round(time.time() - started, 2)
        sys.argv = old_argv
        H.DATA_DIR = orig_dir
        for k, v in net_orig.items():
            setattr(H, k, v)
        for k, v in phase_orig.items():
            setattr(H, k, v)

    out = {
        "source": source, "limit": limit, "dry_run": bool(dry_run),
        "rc": rc, "err": err, "total_s": total,
        "phases_s": dict(sorted(phases.items(), key=lambda kv: -kv[1])),
        "counts": counts,
        "calls": counters["calls"], "max_active_net": counters["max_active"],
        "serial_env": os.environ.get("CASE_LIB_HARVEST_SERIAL", ""),
        "workers_env": {k: v for k, v in os.environ.items()
                        if k.startswith("CASE_LIB_HARVEST")},
        "stdout_tail": buf.getvalue().splitlines()[-25:],
    }
    return out


def main():
    ap = argparse.ArgumentParser(description="harvest 采集基准（沙箱数据目录）")
    ap.add_argument("--source", default="all")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default="")
    ap.add_argument("--extra", default="", help="追加给 harvest.py 的参数串")
    args = ap.parse_args()

    res = run(args.source, args.limit, args.dry_run,
              extra_argv=args.extra.split() if args.extra else None)
    txt = json.dumps(res, ensure_ascii=False, indent=1)
    print(txt)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt + "\n")
    return 0 if res.get("rc") == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
