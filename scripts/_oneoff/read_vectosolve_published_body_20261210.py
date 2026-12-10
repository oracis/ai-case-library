# -*- coding: utf-8 -*-
"""只读：打开 VectoSolve 已发表文章的修改页，读正文确认「数据时点」段是否存在。
needs 9222 headed + 登录态。不写任何东西。
"""
import json
import os
import sys
import time

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
import wechat_publish as wp  # noqa: E402

APPMSGID = "2247485097"
NEEDLE = "数据时点：以下数字"

cdp = wp.CDP(9222)
tid, tok = wp._connect_mp(cdp)
if not tok:
    raise SystemExit("NO_TOKEN")

u = ("https://mp.weixin.qq.com/cgi-bin/masssendmodify?action=edit_new"
     "&appmsgid=%s&idx=1&lang=zh_CN&token=%s" % (APPMSGID, tok))
newt = cdp.new_target(u)["id"]
cdp.connect_target(newt)
time.sleep(6)

js = """(function(){
  var eds=document.querySelectorAll('[contenteditable="true"],[contenteditable=""]');
  var out=[];
  for(var i=0;i<eds.length;i++){
    var e=eds[i],t=(e.innerText||'');
    out.push({i:i,len:t.length,id:(e.id||''),text:t.slice(0,120)});
  }
  return JSON.stringify({title:(document.title||''),nodes:out,
    bodyTextLen:(document.body.innerText||'').length,
    hasNeedle:(document.body.innerText||'').indexOf('数据时点：以下数字')>=0});
})()"""
r = cdp.eval(js, refresh_context=True)
print(json.dumps(json.loads(r) if isinstance(r, str) else r, ensure_ascii=False, indent=1)[:2000], flush=True)
