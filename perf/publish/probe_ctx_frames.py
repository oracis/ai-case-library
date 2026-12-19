#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓上下文为什么抓不到：把 `_enable_and_grab_context` 窗口里**实际收到的帧**
打出来（2026-12-19）。

`probe_wechat_fetch.py` 已证明：公众号只读对账 12 次抓上下文 = 73.4s，且
`_main_context` 恒为 None（每次 eval 都重抓）。本探针回答「那 6s 里到底有没有
帧可读、收到的都是什么帧」。

用法（**只读**，跑 `wechat_fifo.py` 默认模式，不带 `--go`）::

    python -X utf8 perf/publish/probe_ctx_frames.py
"""

import collections
import json
import os
import runpy
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
for p in (SCRIPTS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import cdp_core                                                # noqa: E402

_orig_ctx = cdp_core.CDP._enable_and_grab_context
_orig_readable = cdp_core.CDP._ws_readable
_orig_recv = cdp_core.WS.recv_text

_state = {"in_ctx": False, "window": [], "windows": [],
          "readable_true": 0, "readable_false": 0}
_method_hist = collections.Counter()
_t0 = time.time()


def _spy_readable(self, timeout=0.3):
    r = _orig_readable(self, timeout=timeout)
    if _state["in_ctx"]:
        if r:
            _state["readable_true"] += 1
        else:
            _state["readable_false"] += 1
    return r


def _spy_recv(self):
    raw = _orig_recv(self)
    if _state["in_ctx"]:
        try:
            ev = json.loads(raw)
            m = ev.get("method") or ("resp id=%s" % ev.get("id"))
            if m == "Runtime.executionContextCreated":
                p = ev.get("params", {})
                m += " id=%s aux=%s" % (
                    p.get("id"), json.dumps(p.get("auxData", {}),
                                            ensure_ascii=False)[:120])
        except Exception:                                    # noqa: BLE001
            m = "<非 JSON>"
        _method_hist[m.split(" id=")[0]] += 1
        _state["window"].append((round(time.time() - _t0, 2), m))
    return raw


def _spy_ctx(self, timeout=6, full=False):
    _state["in_ctx"] = True
    _state["window"] = []
    t = time.time()
    try:
        return _orig_ctx(self, timeout=timeout, full=full)
    finally:
        _state["in_ctx"] = False
        _state["windows"].append({
            "seconds": round(time.time() - t, 2),
            "frames": list(_state["window"]),
            "known_before": None,
        })


def main():
    target = os.path.join(SCRIPTS, "wechat_fifo.py")
    cdp_core.CDP._enable_and_grab_context = _spy_ctx
    cdp_core.CDP._ws_readable = _spy_readable
    cdp_core.WS.recv_text = _spy_recv
    sys.argv = [target]
    rc = 0
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as e:
        rc = int(e.code or 0)

    print("\n==== 抓上下文窗口帧审计 ====")
    print("窗口 %d 个 ｜ 窗口内 select 可读 %d 次 / 不可读 %d 次" % (
        len(_state["windows"]), _state["readable_true"],
        _state["readable_false"]))
    print("窗口内收到的帧类型：")
    for m, c in _method_hist.most_common(12):
        print("   ×%-4d %s" % (c, m))
    print("前 3 个窗口：")
    for w in _state["windows"][:3]:
        print("  窗口 %.2fs，帧 %d 条" % (w["seconds"], len(w["frames"])))
        for t, m in w["frames"][:8]:
            print("     +%6.2fs %s" % (t, m))
    return rc


if __name__ == "__main__":
    sys.exit(main())
