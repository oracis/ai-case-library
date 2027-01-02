#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""并行发布执行器（2026-12-19，发布提速第二轮 / huashu-flash）。

## 为什么不是「十个平台一起跑」

每个平台脚本都连一个**常驻 CDP Chrome**，而端口与 profile 必须成对
（`xhs_publish.py` / `toutiao_publish.py` 的注释里都写着「9222 是公众号的
ChromeCDP，登录态在 chrome-debug-profile ⇒ 用 9223」）。同一个浏览器被两个
脚本同时驱动，会互相抢当前 tab、互相 `Page.navigate` —— 轻则读到别人的页面，
重则把稿发到另一个账号。所以并行单位是**浏览器（lane）**，不是平台：

| lane | 平台 | 端口 / profile |
|---|---|---|
| `cdp:9222` | 公众号 | ChromeCDP |
| `cdp:9223` | 头条 / 小红书 / B站一号 | chrome-debug-profile |
| `cdp:9224` | B站二号 / CSDN | chrome-bili2-profile / CSDN |
| `cdp:9228` | 腾讯云 / 阿里云 | chrome-yun-profile |
| `cdp:9333` | 开源中国 / 思否 / 51CTO | chrome-oschina-profile（阶段 B） |
| `rest` | 博客园 / 知乎 | 纯 API，无浏览器 |

**lane 内串行、lane 间并行**。十三个平台 ⇒ 6 条 lane，理论吞吐上限 ≈ 6x。

## 人工门禁另抢一条「人工道」

公众号要管理员扫码、阿里云要人拖滑块（`yun_finalize` 必须 `--headed`）。
两个窗口同时弹出来，人只有一个 ⇒ 这两个平台额外抢一把**全局人工道锁**，
同一时刻只让一个人工平台在跑（自动平台不受影响，照常并行）。

## 并行安全（这一轮真正要防的坑）

1. **manifest 读-改-写竞态**：`multiplatform.state.patch_manifest_one()` 与
   `Manifest.save()` 都是「读磁盘 → 改一条 → 整本原子写回」。两个进程同时
   发布 = 后写者静默吃掉先写者那条（红线 #22/#24 的并发版）。已在
   `multiplatform/state.py` 套 `atomicio.file_lock`。
2. **临时文件撞名**：`save_manifest_obj` 原先固定写 `path + ".tmp"`，两个
   进程同时写同一个 tmp 再各自 `os.replace` ⇒ 可能把半截内容换上去。已改
   成带 pid 的临时名。
3. **SQLite 写锁**：WAL 下并发写会撞 `database is locked`（默认只等 5s）。
   `db.get_conn()` 已加 `timeout=30` + `PRAGMA busy_timeout=30000`。
4. **平台限流**：lane 内串行已经天然限速；跨 lane 是不同站点，不共享配额。

## 门禁（一条都不放松）

- 缺省**干跑**：只打印分组计划，不起任何子进程。
- 真发必须 `--yes`（红线 #14：发布先确认）。
- 每个平台仍走 `publish_one.py --platform X --yes` 完整链路：选稿 → 全套闸
  → 发布 → 回读判据 → 台账。本模块**只改调度**，不改任何判据。
- 逃生开关：`CASE_LIB_PUBLISH_PARALLEL=0` ⇒ 退回全串行（等价旧 `--all`）。
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

from _bootstrap import ROOT, SCRIPTS

HERE = SCRIPTS                     # 兼容旧字段名（本模块内 PUBLISH_ONE 用它拼路径）

PY = sys.executable or "python"
PUBLISH_ONE = os.path.join(HERE, "publish_one.py")
# 人工道锁放系统临时区（按仓库路径取短 hash 防多仓撞名）：不往工作区 tmp/ 落文件，
# file_lock 退出时自动删除锁文件；并行日志只带前缀打到终端，不再落盘。
HUMAN_LOCK = os.path.join(
    tempfile.gettempdir(),
    "ai-case-library-publish-human-%s.lock"
    % hashlib.sha256(ROOT.encode("utf-8")).hexdigest()[:10],
)

# 平台 → lane（浏览器）。新增平台必须在这里登记，缺登记会在 plan() 里报错，
# 不许默默塞进某条 lane。
LANE_OF = {
    "wechat": "cdp:9222",
    "toutiao": "cdp:9223",
    "xhs": "cdp:9223",
    "bilibili": "cdp:9223",
    "bilibili2": "cdp:9224",
    "csdn": "cdp:9224",
    "tencentcloud": "cdp:9228",
    "aliyun": "cdp:9228",
    "cnblogs": "rest",
    "zhihu": "rest",
    # 阶段 B：三家登录态共用 chrome-oschina-profile（9333），必须同 lane 串行
    "oschina": "cdp:9333",
    "segmentfault": "cdp:9333",
    "51cto": "cdp:9333",
}

LANE_NOTE = {
    "cdp:9222": "公众号（ChromeCDP 9222）",
    "cdp:9223": "头条/小红书/B站一号（chrome-debug-profile 9223）",
    "cdp:9224": "B站二号/CSDN（9224）",
    "cdp:9228": "腾讯云/阿里云（chrome-yun-profile 9228）",
    "cdp:9333": "开源中国/思否/51CTO（chrome-oschina-profile 9333）",
    "rest": "博客园/知乎（纯 API，无浏览器）",
}

# 需要人动手的平台：扫码 / 拖滑块。同一时刻只放一个（全局人工道）。
HUMAN_PLATFORMS = ("wechat", "aliyun")
HUMAN_NOTE = {
    "wechat": "公众号发表需管理员扫码（9222 窗口）",
    "aliyun": "阿里云提交需人工拖滑块（9228 有头窗口）",
}

# lane 的固定顺序：人工平台放最后，避免一上来就弹窗抢人。
LANE_ORDER = ("rest", "cdp:9228", "cdp:9224", "cdp:9223", "cdp:9333", "cdp:9222")

_print_lock = threading.Lock()
_human_lock = threading.Lock()          # 进程内互斥（跨进程靠 atomicio 文件锁）


def parallel_enabled():
    """`CASE_LIB_PUBLISH_PARALLEL=0` ⇒ 退回全串行。"""
    return os.environ.get("CASE_LIB_PUBLISH_PARALLEL", "1").strip() != "0"


def lanes_for(platforms):
    """平台列表 → [(lane, [平台…])]，lane 内保持传入顺序，lane 按 LANE_ORDER。"""
    buckets = {}
    for p in platforms or []:
        lane = LANE_OF.get(p)
        if not lane:
            raise SystemExit("平台 %r 没有登记 lane（scripts/publish_parallel.py "
                             "的 LANE_OF）⇒ 不知道它连哪个浏览器，拒绝并行"
                             % p)
        buckets.setdefault(lane, []).append(p)
    order = [l for l in LANE_ORDER if l in buckets]
    order += [l for l in buckets if l not in order]          # 兜底：未排序的 lane
    return [(l, buckets[l]) for l in order]


def plan(platforms, as_json=False):
    """分组计划（只读，不起任何子进程）。"""
    groups = lanes_for(platforms)
    rows = []
    for lane, plats in groups:
        for i, p in enumerate(plats):
            rows.append({
                "lane": lane,
                "lane_note": LANE_NOTE.get(lane, ""),
                "platform": p,
                "order_in_lane": i + 1,
                "human": p in HUMAN_PLATFORMS,
                "human_note": HUMAN_NOTE.get(p, ""),
            })
    if as_json:
        print(json.dumps({
            "parallel": parallel_enabled(),
            "lanes": [{"lane": l, "platforms": ps} for l, ps in groups],
            "rows": rows,
        }, ensure_ascii=False, indent=1))
        return 0
    print("并行发布计划（lane 内串行 / lane 间并行）%s" % (
        "" if parallel_enabled() else "  ⚠ CASE_LIB_PUBLISH_PARALLEL=0 ⇒ 已退回串行"))
    for lane, plats in groups:
        print("  %-9s %s" % (lane, LANE_NOTE.get(lane, "")))
        for i, p in enumerate(plats):
            print("      %d. %-13s%s" % (
                i + 1, p, ("  👤 " + HUMAN_NOTE[p]) if p in HUMAN_PLATFORMS else ""))
    print("  并发上限 = %d 条 lane；人工道同时只放 1 个平台。" % len(groups))
    return 0


def _emit(prefix, line):
    with _print_lock:
        sys.stdout.write("[%s] %s\n" % (prefix, line))
        sys.stdout.flush()


def _run_platform(platform, yes, extra, timeout):
    """跑一个平台的 publish_one 子进程；输出带前缀打到终端，不落日志文件。"""
    cmd = [PY, "-X", "utf8", PUBLISH_ONE, "--platform", platform]
    cmd += list(extra or [])
    if yes:
        cmd.append("--yes")
    t0 = time.time()
    rc = 1
    try:
        proc = subprocess.Popen(
            cmd, cwd=ROOT, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace",
            env=dict(os.environ, NO_PROXY="*", no_proxy="*",
                     PYTHONUNBUFFERED="1"))
        for line in proc.stdout:
            _emit(platform, line.rstrip("\n"))
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = 124
            _emit(platform, "✗ 超时 %ds，已杀子进程" % timeout)
    except OSError as e:
        _emit(platform, "✗ 起子进程失败：%s" % e)
        rc = 127
    return {"platform": platform, "rc": rc, "seconds": round(time.time() - t0, 1)}


def _run_lane(lane, platforms, yes, extra, timeout):
    """一条 lane：组内串行。人工平台额外抢全局人工道。"""
    out = []
    for p in platforms:
        if p in HUMAN_PLATFORMS:
            _emit(p, "👤 人工道：%s（等前一个人工平台跑完）" % HUMAN_NOTE[p])
            import atomicio
            with _human_lock:
                with atomicio.file_lock(HUMAN_LOCK, timeout=float(timeout) + 600):
                    if yes:
                        _emit(p, "👤 %s —— 请留意对应浏览器窗口（弹窗会出现"
                                 "置前+响铃提醒）" % HUMAN_NOTE[p])
                        try:
                            import human_alert
                            human_alert.beep(1)
                        except Exception:          # noqa: BLE001  提醒失败不阻断发布
                            pass
                    out.append(_run_platform(p, yes, extra, timeout))
        else:
            out.append(_run_platform(p, yes, extra, timeout))
    return out


def run(platforms, yes=False, workers=None, extra=(), timeout=900):
    """按 lane 并行跑完所有平台。返回 (rc, [每平台结果])。

    缺省干跑（yes=False）：每个平台只跑 `publish_one --platform X`（选稿 + 全套
    闸 + 打印将执行的命令），**不产生任何写操作**。
    """
    groups = lanes_for(platforms)

    if not parallel_enabled():
        # 逃生开关：按**传入顺序**全串行（等价旧的 `--all` 循环），不重排。
        groups = [("serial", list(platforms or []))]

    n = len(groups) if not workers else max(1, min(int(workers), len(groups)))
    results = []
    t0 = time.time()
    if n == 1:
        for lane, plats in groups:
            results += _run_lane(lane, plats, yes, extra, timeout)
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=n) as ex:
            futs = [ex.submit(_run_lane, lane, plats, yes, extra, timeout)
                    for lane, plats in groups]
            for f in futs:
                results += f.result()
    wall = round(time.time() - t0, 1)

    print("\n并行发布结果（总墙钟 %.1fs，%s）" % (
        wall, "真发" if yes else "干跑"))
    for r in sorted(results, key=lambda x: x["platform"]):
        print("  %-13s rc=%-3d %6.1fs" % (
            r["platform"], r["rc"], r["seconds"]))
    rc = 0
    for r in results:
        rc |= int(r["rc"] or 0)
    return rc, results


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(
        description="按浏览器分组并行跑 publish_one（缺省干跑）")
    ap.add_argument("--platform", action="append",
                    help="要跑的平台（可多次；缺省=全部已登记平台）")
    ap.add_argument("--yes", action="store_true", help="真发（缺省干跑）")
    ap.add_argument("--parallel", type=int, default=0,
                    help="并发 lane 上限（缺省=lane 数）")
    ap.add_argument("--timeout", type=int, default=900, help="单平台超时秒数")
    ap.add_argument("--json", action="store_true", help="只出分组计划（机器可读）")
    ap.add_argument("--plan", action="store_true", help="只打印分组计划，不跑")
    a = ap.parse_args(argv)

    plats = a.platform or list(LANE_OF)
    if a.json or a.plan:
        return plan(plats, as_json=a.json)
    rc, _ = run(plats, yes=a.yes, workers=a.parallel or None,
                timeout=a.timeout)
    return rc


if __name__ == "__main__":
    sys.exit(main())
