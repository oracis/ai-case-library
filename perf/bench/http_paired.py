#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端 HTTP 配对测：同一进程内 A/B 两套 Handler 交替请求 /api/data。

A = CASE_LIB_NO_CACHE=1（每次真装配，优化前行为）
B = 缓存开启（优化后）

在同一进程里跑，排除「两个服务进程负载不同」的干扰；交替 A/B/B/A 顺序，
报 p50/p75/p95。用 ThreadingHTTPServer 各起一个端口，冷启动后预热。

用法：python perf/bench/http_paired.py --out perf/bench/http_paired.json
"""
import argparse
import json
import os
import statistics
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def pct(values, p):
    v = sorted(values)
    if len(v) == 1:
        return round(v[0], 2)
    return round(statistics.quantiles(v, n=100, method="inclusive")[p - 1], 2)


def block(name, times):
    s = {"p50": pct(times, 50), "p75": pct(times, 75), "p95": pct(times, 95),
         "min": round(min(times), 2), "max": round(max(times), 2)}
    print(f"{name:12s} p50={s['p50']:>8} p75={s['p75']:>8} p95={s['p95']:>8} ms")
    return s


def fetch(url):
    t = time.perf_counter()
    with urllib.request.urlopen(url, timeout=30) as r:
        body = r.read()
    return (time.perf_counter() - t) * 1000, len(body)


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    import server as S
    import payload_cache as PC

    # A 端口：关缓存。用一个独立进程级开关 —— 直接让缓存层在 A 请求时旁路。
    # 做法：A 的 /api/data 走 _assemble_payload + json.dumps；B 走 build_payload_bytes。
    # 不改 server.py：这里构造两个轻量 Handler 子类，各自覆盖 /api/data 分支。
    class Base(S.Handler):
        def log_message(self, *a):
            pass

    class HandlerA(Base):
        def do_GET(self):
            if urllib.parse.urlparse(self.path).path == "/api/data":
                body = json.dumps(S._assemble_payload(False), ensure_ascii=False).encode("utf-8")
                return self._send(200, body, "application/json; charset=utf-8")
            return super().do_GET()

    class HandlerB(Base):
        SITE = "public"
        DOC_DIR = S.STATIC_DIR

        def do_GET(self):
            if urllib.parse.urlparse(self.path).path == "/api/data":
                return self._send(200, S.build_payload_bytes(False), "application/json; charset=utf-8")
            return super().do_GET()

    # 选两个空闲端口
    import socket

    def free_port():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    pa, pb = free_port(), free_port()
    srv_a = ThreadingHTTPServer(("127.0.0.1", pa), HandlerA)
    srv_b = ThreadingHTTPServer(("127.0.0.1", pb), HandlerB)
    serve(srv_a)
    serve(srv_b)
    urla = f"http://127.0.0.1:{pa}/api/data"
    urlb = f"http://127.0.0.1:{pb}/api/data"

    fetch(urla); fetch(urlb)  # 预热（B 首次装配 + 两侧 TCP）
    a_times, b_times = [], []
    a_size = b_size = 0
    try:
        for i in range(args.runs):
            order = [(urla, a_times), (urlb, b_times)] if i % 2 == 0 else [(urlb, b_times), (urla, a_times)]
            for url, bucket in order:
                ms, n = fetch(url)
                bucket.append(ms)
                if bucket is a_times:
                    a_size = n
                else:
                    b_size = n
    finally:
        srv_a.shutdown(); srv_b.shutdown()

    sa = block("A 基线", a_times)
    sb = block("B 缓存", b_times)
    reduction = 1 - sb["p75"] / sa["p75"]
    speedup = sa["p75"] / sb["p75"]
    print(f"\n端点 p75 降幅：{reduction * 100:.1f}%   提速：{speedup:.1f}x")
    print(f"响应体字节：A={a_size}  B={b_size}  {'一致' if a_size == b_size else '不一致!'}")

    result = {
        "runs": args.runs,
        "A_baseline": {"summary": sa, "bytes": a_size},
        "B_cached": {"summary": sb, "bytes": b_size},
        "p75_reduction": round(reduction, 4),
        "speedup_x": round(speedup, 2),
        "bytes_identical": a_size == b_size,
    }
    with open(os.path.join(ROOT, args.out), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print(f"写入 {args.out}")


if __name__ == "__main__":
    import urllib.parse  # noqa: E402
    main()
