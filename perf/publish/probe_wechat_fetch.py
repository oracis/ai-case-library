#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号 FIFO 只读链路的 CDP 往返审计（2026-12-19）。

背景：`sleep_audit.py` 显示 `wechat_fifo.py`（只读对账）墙钟 97.9s，但
`time.sleep` 只占 1.0s —— 时间不在「睡」，在 CDP 往返。本探针把每次
`CDP.eval` / `_enable_and_grab_context` 的耗时与调用点抓出来，回答
「这 97s 到底花在哪种往返上」。

用法（**只读**，跑的是 `wechat_fifo.py` 默认模式，不带 `--go`）::

    python -X utf8 perf/publish/probe_wechat_fetch.py
"""

import collections
import os
import runpy
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
for p in (SCRIPTS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import cdp_core                                                # noqa: E402

_eval_agg = collections.Counter()
_eval_cnt = collections.Counter()
_ctx_agg = collections.Counter()
_ctx_cnt = collections.Counter()
_t0 = time.time()

_orig_eval = cdp_core.CDP.eval
_orig_ctx = cdp_core.CDP._enable_and_grab_context


def _caller():
    for fr in reversed(traceback.extract_stack()[:-2]):
        base = os.path.basename(fr.filename)
        if base in ("probe_wechat_fetch.py", "cdp_core.py", "threading.py"):
            continue
        return "%s:%d %s" % (base, fr.lineno, fr.name)
    return "?"


def _spy_eval(self, expr, refresh_context=False, debug=False, context_id=None):
    t = time.time()
    try:
        return _orig_eval(self, expr, refresh_context=refresh_context,
                          debug=debug, context_id=context_id)
    finally:
        key = "%s%s" % (_caller(), "  [refresh]" if refresh_context else "")
        _eval_agg[key] += time.time() - t
        _eval_cnt[key] += 1


def _spy_ctx(self, timeout=6, full=False):
    t = time.time()
    try:
        return _orig_ctx(self, timeout=timeout, full=full)
    finally:
        _ctx_agg[_caller()] += time.time() - t
        _ctx_cnt[_caller()] += 1


def main():
    target = os.path.join(SCRIPTS, "wechat_fifo.py")
    cdp_core.CDP.eval = _spy_eval
    cdp_core.CDP._enable_and_grab_context = _spy_ctx
    sys.argv = [target]                       # 默认只读模式，不带 --go
    rc = 0
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as e:
        rc = int(e.code or 0)
    wall = time.time() - _t0

    print("\n==== CDP 往返审计：wechat_fifo.py（只读） ====")
    print("墙钟 %.1fs ｜ eval %d 次共 %.1fs ｜ 抓上下文 %d 次共 %.1fs" % (
        wall, sum(_eval_cnt.values()), sum(_eval_agg.values()),
        sum(_ctx_cnt.values()), sum(_ctx_agg.values())))
    print("-- eval 按调用点 --")
    for k, v in _eval_agg.most_common(15):
        print("  %7.1fs ×%-4d %s" % (v, _eval_cnt[k], k))
    print("-- _enable_and_grab_context 按调用点 --")
    for k, v in _ctx_agg.most_common(10):
        print("  %7.1fs ×%-4d %s" % (v, _ctx_cnt[k], k))
    return rc


if __name__ == "__main__":
    sys.exit(main())
