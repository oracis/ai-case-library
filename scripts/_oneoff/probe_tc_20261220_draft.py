#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""12-20 探测：草稿 366149（genius-ai）/ 365844（sandra-ai）现状 + articleList 全量里两篇所在。"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(_k, None)

import yun_draft_cdp as Y  # noqa: E402

proc, cdp = Y._connect()
print("9228:", "复用常驻" if proc is None else "本次新起", flush=True)
cdp.open("https://cloud.tencent.com/developer/creator/article")
time.sleep(8)

DRAFTS = """(async function(){
  try {
    const r = await fetch('/developer/api/article/getUserArticleDrafts', {method:'POST',
      credentials:'include', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({page:1,pageSize:40,contentType:'rich'})});
    const t = await r.text();
    return t.slice(0, 4000);
  } catch(e) { return 'ERR|' + e; }
})()"""
r = cdp.eval(DRAFTS)
print("=== getUserArticleDrafts raw head ===")
print(str(r)[:2500])
try:
    j = json.loads(r)
    items = j.get("list") or (j.get("data") or {}).get("list") or []
    print("drafts count:", len(items))
    for it in items[:40]:
        print("  draftId=%s artId=%s status=%s title=%s" % (
            it.get("draftId"), it.get("articleId"), it.get("status"),
            (it.get("title") or "")[:60]))
except Exception as e:
    print("parse fail:", e)

LIST = """(async function(){
  const out = {};
  for (const st of [0,1,2,3,4,5]) {
    try {
      const r = await fetch('/developer/api/creator/articleList', {method:'POST',
        credentials:'include', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({hostStatus:st, sortType:'create', page:1, pageSize:100})});
      const j = await r.json();
      out[st] = (j.list||[]).map(function(a){return [a.articleId, a.hostStatus, a.status, (a.title||'').slice(0,30)];});
    } catch(e) { out[st] = 'ERR|'+e; }
  }
  return JSON.stringify(out);
})()"""
r2 = cdp.eval(LIST)
print("=== articleList by hostStatus ===")
try:
    j2 = json.loads(r2)
    for k, v in j2.items():
        if isinstance(v, list):
            print("hostStatus=%s count=%d" % (k, len(v)))
            if int(k) != 0:
                for row in v[:20]:
                    print("   ", row)
        else:
            print("hostStatus=%s -> %s" % (k, v))
    # find 2815819 / 2815326 in any bucket
    for k, v in j2.items():
        if isinstance(v, list):
            for row in v:
                if str(row[0]) in ("2815819", "2815326"):
                    print("HIT", k, row)
except Exception as e:
    print("parse2 fail:", e, str(r2)[:300])

print("=== tabs ===")
for t in cdp._http("/json"):
    if t.get("type") == "page":
        print(" ", t.get("url", "")[:100])
