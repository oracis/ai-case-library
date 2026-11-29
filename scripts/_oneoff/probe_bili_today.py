#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：拉 B站一号已发表列表，列出最近 N 篇的标题/发布时间，确认今天是否已发。"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import wechat_publish as wp           # noqa: E402
import bilibili_publish as bp         # noqa: E402
import bili_draft_api as ba           # noqa: E402
import chrome_cdp_launch as L         # noqa: E402

wp._autostart_chrome_if_needed(bp.PUB_PORT, profile=L.PLAT_PROFILE)
cdp = wp.CDP(bp.PUB_PORT)
ba._bili_tab(cdp)
arts = ba.list_published_articles(cdp, ps=10, max_page=1) or []
print("已发表列表返回 %d 篇（最近）" % len(arts))
for a in arts[:10]:
    aid = a.get("id") or a.get("aid")
    title = a.get("title") or ""
    pt = a.get("publish_time") or a.get("ptime") or a.get("created")
    if isinstance(pt, (int, float)) and pt > 1e9:
        pt = time.strftime("%Y-%m-%d %H:%M", time.localtime(pt))
    print("  %s | %s | %s" % (aid, pt, title[:50]))
