# -*- coding: utf-8 -*-
"""只读：打开公众号已发表文章 VectoSolve 的修改页，读正文确认是否含「数据时点」段。
同时找修改页需要的 appmsgId（编辑页 id）。不写任何东西。needs 9222 headed + 登录态。
"""
import json
import os
import sys
import time
import urllib.request

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
import wechat_publish as wp  # noqa: E402

TITLE_KEY = "VectoSolve"
NEEDLE = "数据时点：以下数字"

cdp = wp.CDP(9222)
tid, tok = wp._connect_mp(cdp)
if not tok:
    raise SystemExit("NO_TOKEN")

# 从 appmsgpublish 原始 XHR 找目标篇的 appmsgId（编辑页 id）
url = ("https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list"
       "&search_field=null&begin=0&count=20&token=%s&lang=zh_CN&f=json&ajax=1" % tok)
js = ("(function(){var x=new XMLHttpRequest();x.open('GET',%s,false);"
      "x.send();return x.responseText;})()" % json.dumps(url))
raw = cdp.eval(js, refresh_context=True)
d = json.loads(raw) if isinstance(raw, str) else raw
pp = d.get("publish_page")
if isinstance(pp, str):
    pp = json.loads(pp)
lst = pp.get("publish_list") or []

target = None
for it in lst:
    pi = it.get("publish_info")
    if isinstance(pi, str):
        try:
            pi = json.loads(pi)
        except Exception:
            continue
    if not isinstance(pi, dict):
        continue
    for a in (pi.get("appmsg_info") or []):
        if not isinstance(a, dict):
            continue
        if TITLE_KEY.lower() in str(a.get("title", "")).lower():
            target = a
            break
    if target:
        break

if not target:
    raise SystemExit("NOT_FOUND_IN_RAW")
print("TARGET_KEYS", list(target.keys()), flush=True)
print("TARGET", json.dumps(target, ensure_ascii=False)[:1200], flush=True)
# 关键字段：appmsgid(群发id) / appmsg_id? / 各种 id
