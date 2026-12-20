#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""12-20 探测：write-new/2815819?draftId=366149 是否回填；以及现有 tab 状态。"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(_k, None)

import yun_draft_cdp as Y  # noqa: E402

SEL_TITLE = "textarea.cdc-article-editor__title-input"
READ = """JSON.stringify({
  url: location.href,
  title: (function(){var e=document.querySelector(%s);return e?e.value:'';})(),
  bodyLen: ((document.querySelector('.cm-content')||{innerText:''}).innerText||'').length,
  bodyHead: ((document.querySelector('.cm-content')||{innerText:''}).innerText||'').slice(0,90),
  ready: document.readyState
})""" % json.dumps(SEL_TITLE)

proc, cdp = Y._connect()
print("9228:", "复用常驻" if proc is None else "本次新起", flush=True)

tabs = cdp._http("/json")
for t in tabs:
    if t.get("type") == "page" and "2815819" in (t.get("url") or ""):
        print("EXISTING TAB:", t.get("url"))
        from juejin_publish import _WS
        cdp.ws = _WS(t["webSocketDebuggerUrl"])
        print("  state:", str(cdp.eval(READ))[:300])
        # 也看下资源里有没有 editArticleDraft
        res = cdp.eval("JSON.stringify(performance.getEntriesByType('resource').map(function(e){return e.name;}).filter(function(n){return /draft|Draft|article\\/get|editor/i.test(n);}).slice(-15))")
        print("  res:", str(res)[:600])
        break

print("\n== fresh open write-new/2815819?draftId=366149 ==", flush=True)
cdp.open("https://cloud.tencent.com/developer/article/write-new/2815819?draftId=366149")
for i in range(12):
    time.sleep(3)
    try:
        r = cdp.eval(READ)
        j = json.loads(r) if isinstance(r, str) and r.startswith("{") else {}
        print("  t=%2ds url=%s title=%r bodyLen=%s head=%r" % (
            (i + 1) * 3, (j.get("url") or "")[:80], (j.get("title") or "")[:40],
            j.get("bodyLen"), (j.get("bodyHead") or "")[:40]), flush=True)
        if j.get("title") and (j.get("bodyLen") or 0) > 50:
            break
    except Exception as e:
        print("  t=%2ds err=%s" % ((i + 1) * 3, str(e)[:80]), flush=True)

res = cdp.eval("JSON.stringify(performance.getEntriesByType('resource').map(function(e){return e.name;}).filter(function(n){return /draft|Draft|article\\/get/i.test(n);}))")
print("res:", str(res)[:900])
