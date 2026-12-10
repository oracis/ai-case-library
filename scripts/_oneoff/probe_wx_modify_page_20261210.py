# -*- coding: utf-8 -*-
"""只读：探查 VectoSolve 已发表文章修改页的 Vue 数据结构（正文/摘要/content_check 能力）。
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
cdp = wp.CDP(9222)
tid, tok = wp._connect_mp(cdp)
if not tok:
    raise SystemExit("NO_TOKEN")
u = ("https://mp.weixin.qq.com/cgi-bin/masssendmodify?action=edit_new"
     "&appmsgid=%s&idx=1&lang=zh_CN&token=%s" % (APPMSGID, tok))
t = cdp.new_target(u)["id"]
cdp.connect_target(t)
time.sleep(7)

# 找 Vue 根实例，读 pageData 的字段名与正文/摘要
js = """(function(){
  var out={title:document.title, url:location.href};
  var apps=[...document.querySelectorAll('*')].filter(function(e){return e.__vue__;});
  out.vue_count=apps.length;
  out.vues=[];
  for(var i=0;i<apps.length;i++){
    var vm=apps[i].__vue__;
    var d=vm['$data']||{};
    var keys=Object.keys(d);
    var pd=vm.pageData||d.pageData||d;
    if(d.maxModifyTextCount||(typeof d.content==='string'&&d.content.length>500)||pd.maxModifyTextCount){
      out.vues.push({i:i,keys:keys.slice(0,40),
        content_len:(typeof pd.content==='string')?pd.content.length:null,
        maxModifyTextCount:pd.maxModifyTextCount||d.maxModifyTextCount,
        digest:(pd.digest||d.digest||'').slice(0,60)});
    }
  }
  return JSON.stringify(out);
})()"""
r = cdp.eval(js, refresh_context=True)
print(json.dumps(json.loads(r) if isinstance(r, str) else r, ensure_ascii=False, indent=1)[:3000], flush=True)
