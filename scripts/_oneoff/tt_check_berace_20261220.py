# -*- coding: utf-8 -*-
"""回读头条已发表列表：确认 berace（BERACE：赛事预测产品的工程账）是否命中 + 是否出现「无标题」"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) )
import toutiao_publish as T

cdp, t = T._open(T.TT_ARTICLES_PAGE, wait=8)
try:
    arts = T.fetch_published_articles(cdp, max_page=3)
finally:
    cdp.close_target(t["id"])
print("已发表条数:", len(arts))
for a in arts[:12]:
    print(" -", a.get("title"), a.get("gid"), a.get("url"))
hits = [a for a in arts if "BERACE" in (a.get("title") or "")]
print("BERACE 命中:", json.dumps(hits, ensure_ascii=False))
unt = [a for a in arts if "无标题" in (a.get("title") or "")]
print("无标题条数:", len(unt))
