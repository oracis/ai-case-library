# -*- coding: utf-8 -*-
"""IH 服务端延迟探针（只读，不写任何数据文件）。

测三件事：
  1. 串行抓 N 个详情页：单页延迟分布（新连接 vs 复用连接）
  2. 并发抓（宽度 30/15/10/6）：单页延迟 + 墙钟，看服务端是否对突发限速
  3. parse_ih_product 的 CPU 成本（GIL 串行化的那一部分）

用法：python -X utf8 perf/harvest/probe_ih_latency.py [N]
"""
import io
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import http.client                                    # noqa: E402
from concurrent.futures import ThreadPoolExecutor    # noqa: E402
import harvest as H                                  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 30


def fetch_raw(slug, reuse_conn=None):
    """直连抓一页，返回 (耗时, 状态, 字节数, 连接)。"""
    t0 = time.perf_counter()
    if reuse_conn is not None:
        conn = reuse_conn
        fresh = False
    else:
        conn = http.client.HTTPSConnection("www.indiehackers.com",
                                           timeout=30, context=H._SSL_CTX)
        fresh = True
    try:
        conn.request("GET", "/product/%s" % slug,
                     headers={"User-Agent": H.UA,
                              "Accept-Language": "en-US,en;q=0.9",
                              "Accept-Encoding": "gzip"})
        r = conn.getresponse()
        raw = r.read()
        return (time.perf_counter() - t0, r.status, len(raw), conn, fresh)
    except Exception as e:                             # noqa: BLE001
        try:
            conn.close()
        except Exception:                              # noqa: BLE001
            pass
        return (time.perf_counter() - t0, repr(e)[:60], 0, None, fresh)


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


def report(label, durs, wall=None, statuses=None):
    n = len(durs)
    line = ("  %-28s n=%-3d min=%.2f med=%.2f p90=%.2f max=%.2f"
            % (label, n, min(durs), pct(durs, 0.5), pct(durs, 0.9), max(durs)))
    if wall is not None:
        line += " wall=%.2f" % wall
    print(line)
    if statuses:
        from collections import Counter
        print("      statuses:", dict(Counter(statuses)))


def main():
    print("[*] 取列表页…")
    listing = H.ih_listing_slugs()
    targets = list(listing)[:N]
    print("    详情页目标 %d 个" % len(targets))
    if not targets:
        print("    [!] 没拿到目标，退出")
        return

    # ---- 1. 串行：新连接 ----
    print("\n[1] 串行 × 新连接（每页一个 TLS 握手）")
    durs, sts, sizes = [], [], []
    for s in targets[:8]:
        d, st, sz, _c, _f = fetch_raw(s)
        durs.append(d)
        sts.append(str(st))
        sizes.append(sz)
        print("    %-24s %.2fs status=%s %dKB" % (s, d, st, sz // 1024))
    report("serial fresh", durs, statuses=sts)
    print("    页面大小 min=%dKB med=%dKB max=%dKB"
          % (min(sizes) // 1024, sorted(sizes)[len(sizes) // 2] // 1024,
             max(sizes) // 1024))

    # ---- 2. 串行：复用连接（同一连接连续抓）----
    print("\n[2] 串行 × 复用单连接")
    durs2 = []
    conn = http.client.HTTPSConnection("www.indiehackers.com", timeout=30,
                                       context=H._SSL_CTX)
    for s in targets[:8]:
        d, st, sz, c, _f = fetch_raw(s, reuse_conn=conn)
        durs2.append(d)
        if c is None:
            conn = http.client.HTTPSConnection("www.indiehackers.com",
                                               timeout=30, context=H._SSL_CTX)
    conn.close()
    report("serial keepalive", durs2)

    # ---- 3. 并发扫宽度 ----
    for width in (30, 20, 10, 6):
        print("\n[3] 并发宽度=%d（%d 页）" % (width, len(targets)))
        durs3, sts3 = [], []
        t0 = time.perf_counter()
        lock = threading.Lock()
        with ThreadPoolExecutor(max_workers=width) as ex:
            futs = {s: ex.submit(fetch_raw, s) for s in targets}
            for s, f in futs.items():
                d, st, sz, _c, _f = f.result()
                with lock:
                    durs3.append(d)
                    sts3.append(str(st))
        wall = time.perf_counter() - t0
        report("concurrent w=%d" % width, durs3, wall=wall, statuses=sts3)
        time.sleep(2)                  # 波与波之间歇一下，别自我限流

    # ---- 4. parse CPU 成本 ----
    print("\n[4] parse_ih_product CPU 成本")
    page = H._fetch_html("https://www.indiehackers.com/product/%s"
                         % targets[0], timeout=30)
    t0 = time.perf_counter()
    for _ in range(5):
        p = H.parse_ih_product(page, targets[0])
    per = (time.perf_counter() - t0) / 5
    print("    单页解析 %.0f ms（30 页 = %.2f s GIL 串行）"
          % (per * 1000, per * 30))


if __name__ == "__main__":
    main()
