#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：拉小红书创作中心已发表列表，找 Roster 那篇的真实 note_id。"""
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
import chrome_cdp_launch as L         # noqa: E402
import xhs_webapi as xw               # noqa: E402

PORT = L.PLAT_PORT
wp._autostart_chrome_if_needed(PORT, profile=L.PLAT_PROFILE)
notes, _ = xw.posted_notes(pages=6, page_size=50, port=PORT)
print("线上已发表 %d 篇" % len(notes))
for n in notes:
    t = n.get("title") or ""
    if "roster" in t.lower() or "排班" in t or "Slack" in t:
        print("HIT:", n.get("note_id"), "|", t)
print("=== 最近 8 篇 ===")
for n in notes[:8]:
    print("  ", n.get("note_id"), "|", (n.get("title") or "")[:50])
