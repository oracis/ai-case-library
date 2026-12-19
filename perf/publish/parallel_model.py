#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布链的**确定性计数**与并行模型（2026-12-19，huashu-flash 第 5 步）。

真实墙钟噪音大，适合当结论、不适合当每一步的闸门；这里数的是同样代码跑多少
次都是同一个数的东西：

1. **固定 `time.sleep` 秒数**（AST 口径，沿用 `wait_budget.py`）；
2. **`eval(refresh_context=True)` 处数** —— 本轮实测证明它就是主因：旧实现每次
   重抓上下文都等满 6s 且永远抓不到（读错 `params.context` 层级），公众号只读
   对账 12 次 = 73.3s 纯空等；
3. **lane 模型**：按浏览器分组算「串行总和」与「并行关键路径」。

    python -X utf8 perf/publish/parallel_model.py            # 打印
    python -X utf8 perf/publish/parallel_model.py --json     # 机器可读
"""

import ast
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import publish_parallel as PP                                  # noqa: E402

# 平台 → 它的发布脚本（只读口径与真发口径共用同一批文件）
PLATFORM_SCRIPTS = {
    "wechat": ["wechat_fifo.py", "wechat_publish.py", "wechat_sync.py"],
    "toutiao": ["toutiao_publish.py"],
    "xhs": ["xhs_publish.py"],
    "bilibili": ["bilibili_publish.py"],
    "bilibili2": ["bilibili_publish.py"],
    "csdn": ["csdn_publish.py", "csdn_set_cover.py"],
    "tencentcloud": ["yun_finalize.py", "tc_manage.py"],
    "aliyun": ["yun_finalize.py"],
    "cnblogs": ["cnblogs_publish.py"],
    "zhihu": ["zhihu_publish.py"],
}

# 单平台单篇**真实墙钟**基线（秒）。来源：perf/publish/报告.md 的 12-03~12-19
# 真实日志；本轮只读 A/B 的实测值单列在 READONLY_MEASURED。
WALL_BASELINE = {
    "wechat": 104.0,        # 12-19 只读对账实测（旧实现）；真发另需扫码
    "toutiao": 142.0,       # 固定空等预算口径
    "xhs": 26.0,
    "bilibili": 202.0,      # 大头是平台「已发表列表生效」等待
    "bilibili2": 202.0,
    "csdn": 100.0,          # 89–106s
    "tencentcloud": 199.0,  # 12-19 真发实测（180s 空等已定位，未复测）
    "aliyun": 191.0,        # 含人工滑块
    "cnblogs": 4.0,
    "zhihu": 4.0,
}

# 本轮只读 A/B 实测（秒，p75）：old = 旧实现，new = 当前工作区
READONLY_MEASURED = {
    "wechat": {"cmd": "wechat_fifo.py（只读对账）", "old": 98.5, "new": 18.6},
    "xhs": {"cmd": "xhs_publish.py drafts", "old": 86.6, "new": 15.8},
    "toutiao": {"cmd": "toutiao_publish.py drafts", "old": 30.2, "new": 8.3},
}


def scan(path):
    """AST 数固定 sleep 秒数与 refresh_context=True 处数。"""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    sleep_total, sleep_calls, refresh = 0.0, 0, 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = getattr(fn, "attr", None) or getattr(fn, "id", None)
        if name == "sleep" and node.args:
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, (int, float)):
                sleep_total += float(a.value)
                sleep_calls += 1
        if name == "eval":
            for kw in node.keywords:
                if kw.arg == "refresh_context" and isinstance(
                        kw.value, ast.Constant) and kw.value.value is True:
                    refresh += 1
                    break
    return {"sleep_calls": sleep_calls, "sleep_seconds": round(sleep_total, 1),
            "refresh_context_true": refresh}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv

    rows = []
    for plat, files in PLATFORM_SCRIPTS.items():
        agg = {"sleep_calls": 0, "sleep_seconds": 0.0, "refresh_context_true": 0}
        for fn in files:
            p = os.path.join(SCRIPTS, fn)
            if not os.path.isfile(p):
                continue
            s = scan(p)
            agg["sleep_calls"] += s["sleep_calls"]
            agg["sleep_seconds"] = round(agg["sleep_seconds"] + s["sleep_seconds"], 1)
            agg["refresh_context_true"] += s["refresh_context_true"]
        rows.append({"platform": plat, "lane": PP.LANE_OF.get(plat),
                     "human": plat in PP.HUMAN_PLATFORMS,
                     "files": files, **agg,
                     "wall_baseline": WALL_BASELINE.get(plat)})

    # lane 模型：组内串行求和，组间取最大
    lanes = {}
    for r in rows:
        lanes.setdefault(r["lane"], 0.0)
        lanes[r["lane"]] += float(r["wall_baseline"] or 0)
    serial = sum(lanes.values())
    parallel = max(lanes.values())

    out = {
        "rows": rows,
        "lanes": {k: round(v, 1) for k, v in lanes.items()},
        "serial_sum": round(serial, 1),
        "parallel_critical_path": round(parallel, 1),
        "model_speedup": round(serial / parallel, 2) if parallel else None,
        "readonly_measured": READONLY_MEASURED,
    }
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    print("平台        lane        固定sleep  refresh=True  单篇墙钟基线")
    print("-" * 66)
    for r in sorted(rows, key=lambda x: (x["lane"] or "", x["platform"])):
        print("%-11s %-10s %6.1fs/%-3d %8d      %6.1fs%s" % (
            r["platform"], r["lane"], r["sleep_seconds"], r["sleep_calls"],
            r["refresh_context_true"], r["wall_baseline"] or 0,
            "  👤" if r["human"] else ""))
    print("-" * 66)
    print("lane 串行和：")
    for k, v in sorted(out["lanes"].items(), key=lambda kv: -kv[1]):
        print("   %-10s %7.1fs" % (k, v))
    print("整轮串行 %.1fs ｜ 并行关键路径 %.1fs ｜ 模型提速 %.2fx" % (
        out["serial_sum"], out["parallel_critical_path"], out["model_speedup"]))
    print("\n本轮只读 A/B 实测（p75）：")
    for k, v in READONLY_MEASURED.items():
        print("   %-8s %-28s %6.1fs → %5.1fs  = %.2fx" % (
            k, v["cmd"], v["old"], v["new"], v["old"] / v["new"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
