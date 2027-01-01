#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""12-20 重提后回读：两篇 articleList 现状 + 匿名公开页 + 下载线上封面图核对新封面。"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(_k, None)

import yun_draft_cdp as Y  # noqa: E402

LIST_JS = """(async function(){
  const r = await fetch('/developer/api/creator/articleList',{method:'POST',
    credentials:'include',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({hostStatus:0,sortType:'create',page:1,pageSize:100})});
  const j = await r.json();
  const out = {};
  (j.list||[]).forEach(function(a){
    const id = String(a.articleId);
    if (id==='2815819' || id==='2815326') out[id] = {hs:a.hostStatus, st:a.status,
      title:a.title, reason:((a.rejectInfo||{}).reason||''), pic:(a.pic||'').split('?')[0],
      pub:(a.publishTime||''), create:a.createTime};
  });
  return JSON.stringify(out);
})()"""

proc, cdp = Y._connect()
cdp.open("https://cloud.tencent.com/developer/creator/article")
time.sleep(8)
st = json.loads(cdp.eval(LIST_JS) or "{}")
print("articleList:", json.dumps(st, ensure_ascii=False, indent=1))

op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for aid in ("2815819", "2815326"):
    url = "https://cloud.tencent.com/developer/article/%s" % aid
    try:
        r = op.open(urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}), timeout=25)
        h = r.read().decode("utf-8", "ignore")
        low = h.lower()
        print("public %s: HTTP %s len=%d | 标题在=%s | markdown已渲染(h2=%s) | 广告/引流字样=%s"
              % (aid, r.status, len(h), "工程拆解" in h, "<h2" in low,
                 ("内容包含广告" in h)))
        # 公开页 og:image
        import re
        m = re.search(r'property=["\']og:image["\']\s+content=["\']([^"\']+)', h) or \
            re.search(r'content=["\']([^"\']+)["\']\s+property=["\']og:image', h)
        if m:
            print("   og:image:", m.group(1)[:120])
    except urllib.error.HTTPError as e:
        print("public %s: HTTP %s" % (aid, e.code))
    except Exception as e:  # noqa: BLE001
        print("public %s: ERR %s" % (aid, str(e)[:80]))

# 下载线上封面图（去掉签名参数）
for aid, pic in ((k, v.get("pic", "")) for k, v in st.items()):
    if not pic:
        continue
    try:
        r = op.open(urllib.request.Request(pic, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}), timeout=25)
        data = r.read()
        out = os.path.join(ROOT, "tmp", "tc_cover_online_%s.bin" % aid)
        with open(out, "wb") as f:
            f.write(data)
        print("cover %s: HTTP %s bytes=%d → %s" % (aid, r.status, len(data), out))
    except Exception as e:  # noqa: BLE001
        print("cover %s: ERR %s" % (aid, str(e)[:100]))
