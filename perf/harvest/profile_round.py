#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单轮 harvest 关键路径剖面（沙箱数据目录，真实网络）。

记录每个网络调用/阶段/线程的起止时间戳（相对 t0），输出：
  · 总时长与阶段区间
  · 按开始时间排序的时间线（主线程/早补HN/各源/各请求）
  · 关键路径推断：尾部是谁在拖着（最后一个结束的请求/线程）

用法：
  python -X utf8 perf/harvest/profile_round.py [--limit 40] [--out tmp/profile.json]
"""
import argparse
import contextlib
import io
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "perf", "harvest"))

import bench_harvest as BH  # noqa: E402

EVENTS = []
_LOCK = threading.Lock()
T0 = [time.time()]


def _rec(kind, name, t_start, t_end, extra=None):
    with _LOCK:
        EVENTS.append({
            "kind": kind, "name": name,
            "start": round(t_start - T0[0], 3),
            "end": round(t_end - T0[0], 3),
            "dur": round(t_end - t_start, 3),
            "thread": threading.current_thread().name,
            "extra": extra,
        })


def _wrap(kind, mod, name, label_fn=None):
    orig = getattr(mod, name)

    def wrapped(*a, **kw):
        ts = time.time()
        ok, err = True, None
        try:
            r = orig(*a, **kw)
            return r
        except BaseException as e:                             # noqa: BLE001
            ok, err = False, "%s: %s" % (type(e).__name__, e)
            raise
        finally:
            label = label_fn(*a, **kw) if label_fn else name
            _rec(kind, label, ts, time.time(),
                 {"ok": ok, "err": err} if not ok else None)
    setattr(mod, name, wrapped)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    import harvest as H
    # 沙箱数据目录（不碰真队列）
    sandbox = BH._prepare_sandbox()
    orig_dir = H.DATA_DIR
    H.DATA_DIR = sandbox

    # 记录调用发生时的 HARVEST 阶段标签（线程局部）
    TL = threading.local()

    def _stage(name):
        orig = getattr(H, name)

        def wrapped(*a, **kw):
            old = getattr(TL, "stage", None)
            TL.stage = name
            ts = time.time()
            ok, err = True, None
            try:
                return orig(*a, **kw)
            except BaseException as e:                         # noqa: BLE001
                ok, err = False, "%s: %s" % (type(e).__name__, e)
                raise
            finally:
                TL.stage = old
                _rec("phase", name, ts, time.time(),
                     {"ok": ok, "err": err} if not ok else None)
        setattr(H, name, wrapped)

    for _n in ("harvest_hn", "harvest_indiehackers", "harvest_trustmrr",
               "harvest_trustmrr_sitemap", "enrich_added", "prune_inbox",
               "write_report", "tm_fetch_profiles", "tm_sitemap_slugs",
               "ih_listing_slugs", "fetch_hn_comments", "fetch_trustmrr_md",
               "_prewarm_dedupe_data", "_hn_process_hits",
               "load_json", "seen_keys"):
        if hasattr(H, _n):
            _stage(_n)

    def _lbl_url(fn):
        def f(url, *a, **kw):
            return "url:%s" % (url.split("?")[0].rsplit("/", 1)[-1] or url)
        return f

    for _n in ("http_json", "_fetch_html", "_fetch_html_bounded", "_fetch_text"):
        if hasattr(H, _n):
            _wrap("net", H, _n, _lbl_url(_n))

    # 流式补富线程起止（包住 _StreamEnricher.run，按线程名区分 HN/TM 两条流）
    if hasattr(H, "_StreamEnricher"):
        _wrap("thread", H._StreamEnricher, "run", lambda self: self.name)

    argv = ["harvest.py", "--source", "all", "--limit", str(args.limit)]
    buf = io.StringIO()
    old_argv = sys.argv
    T0[0] = time.time()
    rc = None
    err = None
    try:
        sys.argv = argv
        with contextlib.redirect_stdout(buf):
            rc = H.main()
    except BaseException as exc:                               # noqa: BLE001
        err = "%s: %s" % (type(exc).__name__, exc)
    finally:
        total = round(time.time() - T0[0], 3)
        sys.argv = old_argv
        H.DATA_DIR = orig_dir

    ev = sorted(EVENTS, key=lambda e: (e["start"], e["end"]))
    out = {"total_s": total, "rc": rc, "err": err, "events": ev,
           "stdout_tail": buf.getvalue().splitlines()[-12:]}
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(out, ensure_ascii=False, indent=1) + "\n")

    # ---- 摘要打印 ----
    print("TOTAL %.2fs rc=%s err=%s" % (total, rc, err))
    print("\n== phases/threads ==")
    for e in ev:
        if e["kind"] in ("phase", "thread"):
            print("  %-6s %-26s %6.2f -> %6.2f  (%5.2fs) %s"
                  % (e["kind"], e["name"], e["start"], e["end"], e["dur"],
                     e["thread"]))
    nets = [e for e in ev if e["kind"] == "net"]
    print("\n== net summary by name ==")
    by = {}
    for e in nets:
        by.setdefault(e["name"], []).append(e["dur"])
    for k, v in sorted(by.items(), key=lambda kv: -max(kv[1])):
        v2 = sorted(v)
        print("  %-42s n=%-3d min=%.2f med=%.2f max=%.2f last_end=%.2f"
              % (k, len(v), v2[0], v2[len(v2) // 2], v2[-1],
                 max(e["end"] for e in nets if e["name"] == k)))
    print("\n== last 15 finishing events ==")
    for e in sorted(ev, key=lambda e: e["end"])[-15:]:
        print("  end=%6.2f start=%6.2f dur=%5.2f %-6s %-30s %s"
              % (e["end"], e["start"], e["dur"], e["kind"],
                 e["name"][:30], e["thread"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
