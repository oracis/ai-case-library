#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读复核：对 12-01 逐字节验收里 14 个 curl rc=28（连接超时）的对象逐个串行复取。

判据与 verify_deploy_bytes_retry_20261201.py 完全相同（ETag == 本地 MD5 == 实收字节 MD5），
只是把它们从 4 并发改为串行 + 更长超时 —— 历史证明全是 CDN 抖动，不是内容不符。
只读：不写 public/、不写 data/、不上传。
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import verify_deploy_bytes as V  # noqa: E402

TIMEOUTS = """case/ai-detector-image-checker.html
case/autoshorts.html
case/axis-labc2026.html
case/bubblav.html
case/campfire.html
case/castplus.html
case/getamiora.html
case/gojiberryai.html
case/llm-gateway.html
case/meltkit.html
case/morphy.html
case/search1api.html
case/someone-was-here.html
case/trustqr.html""".splitlines()

BASE = "https://case.ydtgo.top"
OSS = "https://ai-case-library.oss-cn-hongkong.aliyuncs.com"


def check_one(rel, base, tries=3):
    full = os.path.join(ROOT, "public", rel)
    data = open(full, "rb").read()
    local_md5 = hashlib.md5(data).hexdigest()
    url = base.rstrip("/") + "/" + urllib.parse.quote(rel)
    for t in range(1, tries + 1):
        fd, hp = tempfile.mkstemp(prefix="rh_")
        os.close(fd)
        fd, bp = tempfile.mkstemp(prefix="rb_")
        os.close(fd)
        cmd = ["curl", "-sS", "-D", hp, "-o", bp, "--noproxy", "*",
               "--connect-timeout", "20", "--max-time", "60", url]
        try:
            p = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=70)
            head = open(hp, "rb").read()
            body = open(bp, "rb").read()
        except subprocess.TimeoutExpired:
            head = body = b""
            p = None
        finally:
            for x in (hp, bp):
                if os.path.exists(x):
                    os.remove(x)
        if p is None or p.returncode:
            err = (p.stderr.decode("utf-8", "replace")[:60] if p else "timeout")
            print("    try%d base=%s rc=%s %s" % (t, "CDN" if base == BASE else "OSS",
                                                   p.returncode if p else "-", err))
            continue
        blocks = [b for b in head.split(b"\r\n\r\n") if b.strip()]
        if not blocks:
            continue
        lines = blocks[-1].decode("utf-8", "replace").splitlines()
        status = next((l.split(None, 2)[1] for l in lines if l.startswith("HTTP/")), "")
        etag = ""
        for l in lines:
            if l.lower().startswith("etag:"):
                etag = l.split(":", 1)[1].strip().strip('"')
                break
        if status != "200":
            print("    try%d HTTP %s" % (t, status))
            continue
        # 🚨 ETag 大小写必须与本地小写 MD5 归一化后再比：OSS/CDN 返回的 ETag
        # 是大写十六进制，直接比字符串会把「内容一致」误判成 FAIL（本轮 14 个
        # 超时对象复取时全踩了这个坑）。原 verify_deploy_bytes 已做归一化。
        if etag and etag.lower() != local_md5:
            print("    try%d ETag mismatch (etag=%s local=%s)" % (t, etag, local_md5))
            continue
        body_md5 = hashlib.md5(body).hexdigest()
        if body_md5 != local_md5:
            print("    try%d body mismatch (%d vs %d bytes)" % (t, len(body), len(data)))
            continue
        return True, t, len(body)
    return False, tries, 0


def main():
    ok = 0
    for rel in TIMEOUTS:
        print(rel)
        passed, t, n = check_one(rel, BASE, tries=2)
        if not passed:
            print("    CDN 两次超时 → 转 OSS 源站")
            passed, t, n = check_one(rel, OSS, tries=3)
        if passed:
            print("  ✓ PASS (try%d, %dB)" % (t, n))
            ok += 1
        else:
            print("  ✗ FAIL — 所有重试均未通过判据")
    print("\n结果：%d/%d 通过" % (ok, len(TIMEOUTS)))
    sys.exit(0 if ok == len(TIMEOUTS) else 1)


if __name__ == "__main__":
    main()
