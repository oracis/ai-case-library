# -*- coding: utf-8 -*-
"""回读头条已发表列表：按关键词核对今日稿，并查「无标题」残留。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import toutiao_publish as T

kws = sys.argv[1:] or ["BERACE", "MausBot", "Powder Toy"]
cdp, t = T._open(T.TT_ARTICLES_PAGE, wait=8)
try:
    arts = T.fetch_published_articles(cdp, max_page=3)
finally:
    cdp.close_target(t["id"])
print("已发表条数:", len(arts))
for a in arts[:8]:
    print(" -", a.get("title"), "| gid=", a.get("gid"))
for k in kws:
    hits = [a for a in arts if k.lower() in (a.get("title") or "").lower()]
    print("命中[%s]: %d %s" % (k, len(hits), json.dumps(hits, ensure_ascii=False)))
print("无标题条数:", len([a for a in arts if "无标题" in (a.get("title") or "")]))
