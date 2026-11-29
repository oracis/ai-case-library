#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：拉 B站一号草稿《Boothie》的平台正文，确认内部核验注记的位置/形态。
不写任何数据、不改草稿。只用于决定「原位手术」的删除范围。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import wechat_publish as wp            # noqa: E402
import bilibili_publish as bp          # noqa: E402
import bili_draft_api as api           # noqa: E402

MARK = "我去核了一遍"
AID = "343826"

import chrome_cdp_launch as L           # noqa: E402
wp._autostart_chrome_if_needed(bp.PUB_PORT, profile=L.PLAT_PROFILE)
cdp = wp.CDP(bp.PUB_PORT)
api._bili_tab(cdp)
d = api.view_draft(cdp, AID) or {}
print("TITLE:", (d.get("title") or "").strip())
content = d.get("content") or ""
print("CONTENT_LEN:", len(content))
lines = content.splitlines()
print("LINES:", len(lines))
for i, ln in enumerate(lines):
    if MARK in ln or "所给原文" in ln or "TrustMRR" in ln and "不存在" in ln:
        print("NOTE_LINE[%d]: %r" % (i, ln[:300]))
print("=== HEAD 30 LINES ===")
for i, ln in enumerate(lines[:30]):
    print("%02d| %s" % (i, ln[:160]))
print("=== TAIL 12 LINES ===")
for i, ln in list(enumerate(lines))[-12:]:
    print("%02d| %s" % (i, ln[:160]))
