#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：用二号 CDP 匿名空间文章 API 核 AEO Checker(aid=54138367) 的正文/封面。"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import wechat_publish as wp           # noqa: E402
import bili_draft_api as ba           # noqa: E402

AID = "54138367"
wp._autostart_chrome_if_needed(9224, profile=os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile"))
cdp = wp.CDP(9224)
ba._bili_tab(cdp)
js = ('fetch("https://api.bilibili.com/x/article/viewinfo?id=' + AID + '",'
      '{credentials:"include"}).then(r=>r.text())')
r = cdp.eval(js)
try:
    d = json.loads(r)
    print("code:", d.get("code"))
    info = d.get("data") or {}
    for k in ("title", "summary", "words", "image_urls", "publish_time"):
        v = info.get(k)
        print("%s: %s" % (k, (str(v)[:220] if k != "image_urls" else str(v)[:140])))
except Exception as e:
    print("parse fail:", str(r)[:300], e)
