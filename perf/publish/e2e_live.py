#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端**真发**测量：并行执行器跑一次全平台，记录每平台墙钟 + 整轮墙钟。

为什么不做 A/B 配对（与 ab_round_dry.py 不同）：
  真发不可重复 —— 同一篇发出去第二次就是重复稿（红线 #20）。所以端到端
  只能「并行跑一次」，拿真实墙钟；串行基线用：
    ① 各平台历史真发墙钟（perf/publish/基线.md：公众号 104s / B站 202s /
       小红书 26s / 头条 142s / 腾讯云 199s / 阿里云 191s …）
    ② 并行模型 parallel_model.py 的串行关键路径（1174s）
  两者都标「模型/历史」，不冒充本次实测。

🚨 真发前置（用户 2026-12-19 确认「你在场配合」）：
  · 公众号终点需管理员微信扫码（headed Chrome，必须同命令内起）
  · 本脚本**不加 --yes 时只打印将执行的命令**（干跑）

用法：
    python -X utf8 perf/publish/e2e_live.py --dry
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 perf/publish/e2e_live.py --go \
        --platforms wechat,bilibili,xhs --timeout 400
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
ONE = os.path.join(SCRIPTS, "publish_one.py")

#: 历史真发墙钟（perf/publish/基线.md），只作对照，不冒充本次实测
HISTORY = {
    "wechat": 104.0, "bilibili": 202.0, "xhs": 26.0, "toutiao": 142.0,
    "tencentcloud": 199.0, "aliyun": 191.0, "csdn": 100.0,
    "cnblogs": 4.0, "zhihu": 4.0,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="真发（缺省干跑只打印）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--platforms", default="wechat,bilibili,xhs")
    ap.add_argument("--timeout", type=int, default=400)
    ap.add_argument("--out", default=os.path.join(HERE, "e2e_live.json"))
    a = ap.parse_args()
    plats = [p.strip() for p in a.platforms.split(",") if p.strip()]

    cmd = [sys.executable, "-X", "utf8", ONE]
    for p in plats:
        cmd += ["--platform", p]
    if a.go:
        cmd += ["--yes", "--parallel", str(len(plats)), "--timeout", str(a.timeout)]

    print("== 端到端真发测量 ==", flush=True)
    print("平台:", ",".join(plats), flush=True)
    print("历史单平台墙钟(基线.md):",
          ", ".join("%s=%ss" % (p, HISTORY.get(p, 0)) for p in plats), flush=True)
    print("串行历史合计: %.1fs（非本次实测）" % sum(HISTORY.get(p, 0) for p in plats),
          flush=True)
    print("命令:", " ".join(cmd), flush=True)
    if not a.go:
        print("\n[dry] 未真发。加 --go 执行（公众号终点需扫码）。")
        return 0

    env = dict(os.environ)
    env.setdefault("NO_PROXY", "*")
    env.setdefault("no_proxy", "*")
    t0 = time.time()
    p = subprocess.run(cmd, cwd=ROOT, env=env)
    wall = time.time() - t0
    res = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "platforms": plats,
        "wall_seconds": round(wall, 2),
        "serial_history_seconds": sum(HISTORY.get(p, 0) for p in plats),
        "speedup_vs_history": round(sum(HISTORY.get(p, 0) for p in plats) / wall, 2),
        "rc": p.returncode,
        "note": "并行真发墙钟为本次实测；串行基线取 perf/publish/基线.md 历史真发墙钟，非同轮配对。",
    }
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print("\n== 结果 ==", flush=True)
    print("本次并行墙钟: %.2fs" % wall, flush=True)
    print("历史串行合计: %.1fs" % res["serial_history_seconds"], flush=True)
    print("相对历史串行: %.2fx" % res["speedup_vs_history"], flush=True)
    print("rc=%d，证据写入 %s" % (p.returncode, a.out), flush=True)
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
