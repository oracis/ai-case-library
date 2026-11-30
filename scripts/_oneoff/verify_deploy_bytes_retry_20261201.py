#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读复核：沿用 verify_deploy_bytes 的 ETag+字节判据，给传输错误加重试。

背景：2026-12-01 部署后原脚本 8 并发 / 4 并发各跑一次，分别 146 / 120 个
FAIL，打印样本全是 `ERR ... timed out`，单独 curl 复取同一批 URL 均 200 且
字节正常 —— 失败是链路抖动，不是内容不符。本脚本**不放宽判据**：仍是匿名
GET + 普通 PUT 形态 ETag + 远端 ETag == 本地 MD5 + 实收字节 MD5 == ETag，
四项全等才算通过；只是把 urllib 45s 单次超时换成 curl 的短超时 + 重试。

只读：不写 public/、不写 data/、不上传、不改原脚本。
退出码：0 = 全量逐对象通过；1 = 有真不符或重试后仍取不到。
用法：
    python scripts/_oneoff/verify_deploy_bytes_retry_20261201.py
    python scripts/_oneoff/verify_deploy_bytes_retry_20261201.py --workers 8 --retries 4
"""

import argparse
import concurrent.futures
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import verify_deploy_bytes as V  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def verify_one(base, rel, full, retries):
    data = open(full, "rb").read()
    local_md5 = hashlib.md5(data).hexdigest()
    url = base.rstrip("/") + "/" + urllib.parse.quote(rel)
    # 🚨 header 和 body 都必须各自落独立临时文件：--retry 时 curl 会重复输出
    # header / body，任何走 stdout 的收集都可能叠加多次响应，造成
    # 「ETag 对、字节不符」的假阳性（2026-12-01 实测多例，串行复测全过）。
    fd, hpath = tempfile.mkstemp(prefix="verify_hdr_")
    os.close(fd)
    fd, bpath = tempfile.mkstemp(prefix="verify_body_")
    os.close(fd)
    cmd = [
        "curl", "-sS", "-D", hpath, "-o", bpath,
        "--noproxy", "*",
        "--connect-timeout", "15", "--max-time", "45",
        "--retry", str(retries - 1), "--retry-delay", "1", "--retry-all-errors",
        url,
    ]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=retries * 55 + 20)
        head = open(hpath, "rb").read()
        body = open(bpath, "rb").read()
    except subprocess.TimeoutExpired:
        return rel, "curl 整体超时"
    finally:
        for pth in (hpath, bpath):
            if os.path.exists(pth):
                os.remove(pth)
    if p.returncode:
        return rel, "curl rc=%s %s" % (p.returncode, p.stderr.decode("utf-8", "replace")[:100])
    blocks = [b for b in head.split(b"\r\n\r\n") if b.strip()]
    if not blocks:
        return rel, "响应无 header"
    lines = blocks[-1].decode("utf-8", "replace").splitlines()
    status = ""
    for line in lines:
        if line.startswith("HTTP/"):
            status = line.split(None, 2)[1] if len(line.split(None, 2)) > 1 else ""
    if status != "200":
        return rel, "HTTP %s" % status
    etag = ""
    for line in lines:
        if line.lower().startswith("etag:"):
            etag = line.split(":", 1)[1].strip().strip('"').lower()
            break
    if not (len(etag) == 32 and all(c in "0123456789abcdef" for c in etag)):
        return rel, "ETag 非普通 PUT 形态: %r" % etag
    if etag != local_md5:
        return rel, "ETag 不符: 远端=%s 本地=%s" % (etag, local_md5)
    if hashlib.md5(body).hexdigest() != etag:
        return rel, "字节不符"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default=None)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="只验前 N 个对象（冒烟）")
    args = ap.parse_args()

    base = args.base or V.site_base()
    objs = V.local_objects()
    if args.limit:
        objs = objs[:args.limit]
    print("[curl-verify] base=%s 对象=%d 并发=%d 每对象最多 %d 次匿名 GET"
          % (base, len(objs), args.workers, args.retries))

    bad = []
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(verify_one, base, rel, full, args.retries): rel
                for rel, full in objs}
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            done += 1
            if r:
                bad.append(r)
            if done % 50 == 0 or done == len(objs):
                print("  %d/%d" % (done, len(objs)))

    bad.sort()
    print("\n[curl-verify] 回读 %d 个：一致 %d · 不一致 %d"
          % (len(objs), len(objs) - len(bad), len(bad)))
    for rel, why in bad[:30]:
        print("  [FAIL] %s  %s" % (rel, why))
    if bad:
        print("[curl-verify] FAIL —— 仍有对象未通过 ETag + 字节判据")
        return 1
    print("[curl-verify] OK —— 全量对象匿名 GET 的 ETag + 字节与本地逐对象一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
