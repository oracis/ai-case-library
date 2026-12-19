#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""空等审计：跑一条只读链路，把每个 `time.sleep` 的调用点与累计秒数抓出来。

为什么需要它：`perf/publish/wait_budget.py` 是 **AST 静态口径**（数代码里写了
多少秒固定 sleep），但真正决定墙钟的是**这条链路实际执行到的** sleep —— 静态
预算里可能一大半根本不在关键路径上。用运行时口径才能回答「这 104s 花在哪」。

用法（只读链路，别拿它跑真发）::

    python -X utf8 perf/publish/sleep_audit.py scripts/wechat_fifo.py -- --dry
    python -X utf8 perf/publish/sleep_audit.py scripts/publish_one.py -- --platform cnblogs

实现：进 `runpy` 之前把 `time.sleep` 换成记账版（按「文件名:行号 函数名」聚合）。
`from time import sleep` 的写法抓不到 —— 报告里会如实提示（`--warn-bypass`）。
"""

import collections
import os
import runpy
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

_agg = collections.Counter()
_cnt = collections.Counter()
_orig_sleep = time.sleep
_t0 = time.time()


def _spy(seconds):
    stack = traceback.extract_stack()
    # 找第一个属于 scripts/ 的调用帧（跳过本文件与 time 自身）
    key = "?"
    for fr in reversed(stack[:-1]):
        base = os.path.basename(fr.filename)
        if base in ("sleep_audit.py", "threading.py", "time.py"):
            continue
        key = "%s:%d %s" % (base, fr.lineno, fr.name)
        break
    _agg[key] += float(seconds)
    _cnt[key] += 1
    _orig_sleep(seconds)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    target = argv[0]
    rest = argv[1:]
    if rest and rest[0] == "--":
        rest = rest[1:]
    if not os.path.isabs(target):
        cand = os.path.join(SCRIPTS, target)
        target = cand if os.path.isfile(cand) else os.path.abspath(target)
    if not os.path.isfile(target):
        print("✗ 找不到脚本：%s" % target)
        return 2

    time.sleep = _spy
    sys.argv = [target] + rest
    rc = 0
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as e:
        rc = int(e.code or 0)
    except Exception as e:                                    # noqa: BLE001
        print("✗ 目标脚本抛异常：%r" % (e,))
        rc = 1
    finally:
        time.sleep = _orig_sleep

    wall = time.time() - _t0
    total = sum(_agg.values())
    print("\n==== 空等审计：%s %s ====" % (os.path.basename(target), " ".join(rest)))
    print("墙钟 %.1fs ｜ time.sleep 累计 %.1fs（%d 次，占 %.0f%%）" % (
        wall, total, sum(_cnt.values()), 100.0 * total / wall if wall else 0))
    for key, sec in _agg.most_common(20):
        print("  %7.1fs  ×%-4d %s" % (sec, _cnt[key], key))
    print("（只统计 `time.sleep`；`from time import sleep` 的调用点不在此列）")
    return rc


if __name__ == "__main__":
    sys.exit(main())
