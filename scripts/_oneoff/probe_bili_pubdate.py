#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：读 B站几篇未登记已发文章的公开页发表时间（innerText 里的 YYYY年MM月DD日）。"""
import os
import re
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
import chrome_cdp_launch as L         # noqa: E402

AIDS = ["54137336", "54098186", "54071707", "54053402"]
PORT = bp.PUB_PORT
wp._autostart_chrome_if_needed(PORT, profile=L.PLAT_PROFILE)
cdp = wp.CDP(PORT)
DATE = re.compile(r"(20\d{2})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2}:\d{2})")
for aid in AIDS:
    try:
        tid = cdp.new_target("https://www.bilibili.com/read/cv%s" % aid)["id"]
        sub = wp.CDP(PORT)
        if not sub.connect_target(tid):
            print(aid, "connect fail"); continue
        time.sleep(5)
        txt = sub.eval("(function(){return document.body.innerText||''})()", refresh_context=True)
        m = DATE.search(str(txt or ""))
        head = re.sub(r"\s+", " ", str(txt or ""))[:90]
        print("%s | %s | %s" % (aid, m.group(0) if m else "(无日期)", head))
        sub.close()
        cdp.close_target(tid)
    except Exception as e:
        print(aid, "ERR", str(e)[:80])
