#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：复用 9222 登录态，拉公众号已发表列表，确认 roster-for-slack 是否已发表。不写盘。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import wechat_publish as wp           # noqa: E402
import wechat_sync as ws              # noqa: E402

PORT = wp.CDP_PORT
# 不 autostart：复用 --go 正在用的 9222 窗口（若端口在）。端口不在则说明窗口被回收。
cdp = wp.CDP(PORT)
_tid, tok = wp._connect_mp(cdp)
if not tok:
    print("NO_TOKEN")
    sys.exit(2)
pubs, ok = ws.fetch_published_remote(cdp, tok)
print("已发表列表 ok=%s 共 %d 条" % (ok, len(pubs or [])))
for p in (pubs or [])[:12]:
    title = p.get("title") or ""
    if "Roster" in title or "排班" in title:
        print("HIT:", p.get("appmsgid"), "|", p.get("publish_time"), "|", title[:60])
print("=== 最近 6 条 ===")
for p in (pubs or [])[:6]:
    print("  ", p.get("appmsgid"), "|", (p.get("title") or "")[:50])
