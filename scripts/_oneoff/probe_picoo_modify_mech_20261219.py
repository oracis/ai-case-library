# -*- coding: utf-8 -*-
"""只读探查：picoo 修改页（2247485167）正文修改到底怎么提交。

1) hook XHR/fetch 抓 content_check 的 POST 参数与**服务端响应**（看整体替换被拒的真因）；
2) 找正文是否也有逐字 diff span（`span.character`）与 vm.modifyTextList；
3) 全程不 submit（preview=1 不消耗次数），结束恢复原值。

用法：
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/probe_picoo_modify_mech_20261219.py
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp           # noqa: E402
import wechat_set_digest as WSD       # noqa: E402

APPMSGID = "2247485167"
OLD = "本文都不知道；。"
NEW = "本文都不知道；能确认的只有公开产品描述和支付网关数字。"

HOOK_JS = r"""(function(){
  window.__wb_req=[]; window.__wb_resp=[];
  var O=XMLHttpRequest.prototype.open, S=XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open=function(m,u){this.__wb_m=m;this.__wb_u=u;return O.apply(this,arguments);};
  XMLHttpRequest.prototype.send=function(b){
    var x=this;
    try{
      var rec={m:String(x.__wb_m||''),url:String(x.__wb_u||''),body:String(b||'').slice(0,4000)};
      window.__wb_req.push(rec);
      x.addEventListener('load',function(){
        try{ window.__wb_resp.push({url:rec.url.slice(0,160),
          status:x.status, text:String(x.responseText||'').slice(0,1500)}); }catch(e){}
      });
    }catch(e){}
    return S.apply(this,arguments);
  };
  return 'HOOKED';
})()"""

FIND_VM = r"""(function(){
  var all=document.querySelectorAll('body *'), seen=[], stack=[];
  for(var i=0;i<all.length;i++) if(all[i].__vue__) stack.push(all[i].__vue__);
  while(stack.length){
    var vm=stack.pop(); if(!vm||seen.indexOf(vm)>=0) continue; seen.push(vm);
    if(vm.pageData && typeof vm.pageData.content==='string' && typeof vm.request==='function'){
      window.__mv=vm;
      var d=vm.$data||{};
      return JSON.stringify({found:true,
        keys:Object.keys(d).slice(0,60),
        max_text:d.maxModifyTextCount, max_title:d.maxModifyTitleCount,
        has_modifyTextList: Array.isArray(vm.modifyTextList)||Array.isArray(d.modifyTextList),
        curr_text:d.currModifyTextCount, curr_title:d.currModifyTitleCount,
        url:location.href});
    }
    var ch=vm.$children||[]; for(var j=0;j<ch.length;j++) stack.push(ch[j]);
    if(vm.$parent) stack.push(vm.$parent);
  }
  return JSON.stringify({found:false, url:location.href});
})()"""

CHARS_JS = r"""(function(){
  var out={};
  var spans=Array.from(document.querySelectorAll('span.character'));
  var byCls={};
  spans.forEach(function(e){
    var c=String(e.className||'').slice(0,70);
    byCls[c]=(byCls[c]||0)+1;
  });
  out.classes=byCls;
  // 找包含目标字「。」且属于正文（非标题）的 span
  var hits=spans.filter(function(e){
    var t=e.textContent||'';
    return t==='。' || t==='；';
  }).slice(0,6).map(function(e){
    var r=e.getBoundingClientRect();
    return {cls:String(e.className).slice(0,70), ch:e.textContent,
            x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2),
            w:Math.round(r.width), h:Math.round(r.height)};
  });
  out.hits=hits;
  var mt=document.querySelectorAll('.appmsg_modify_cd__content, [class*="modify"][class*="content"]');
  out.content_boxes=Array.from(mt).slice(0,4).map(function(e){
    return {cls:String(e.className).slice(0,80), len:(e.innerText||'').length};
  });
  return JSON.stringify(out);
})()"""

SET_JS = r"""(function(c){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__orig_c=vm.pageData.content;
  vm.pageData.content=c; vm.content=c;
  return 'SET '+c.length;
})(%s)"""

PREVIEW_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__pv=null;
  try{ vm.request(true, function(r){window.__pv={ok:true,r:JSON.parse(JSON.stringify(r||{}))};},
       function(e){window.__pv={ok:false,e:JSON.stringify(e||{}).slice(0,600)};});
       return 'CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

RESTORE_JS = r"""(function(){
  var vm=window.__mv;
  if(!vm||typeof window.__orig_c==='undefined') return 'NOOP';
  vm.pageData.content=window.__orig_c; vm.content=window.__orig_c;
  return 'RESTORED';
})()"""

DUMP_JS = r"""(function(){
  return JSON.stringify({pv:window.__pv||null,
    req:(window.__wb_req||[]).slice(-4),
    resp:(window.__wb_resp||[]).slice(-4)});
})()"""


def jload(raw):
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}


def main():
    wp._autostart_chrome_if_needed(port=9222)
    cdp = wp.CDP(9222)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("NO_TOKEN")

    url = WSD.modify_url(APPMSGID, tok)
    t = cdp.new_target(url)["id"]
    cdp.connect_target(t)
    time.sleep(9)
    print("[hook] %s" % cdp.eval(HOOK_JS, refresh_context=True), flush=True)
    info = jload(cdp.eval(FIND_VM, refresh_context=True))
    print("[vm] %s" % json.dumps(info, ensure_ascii=False)[:1500], flush=True)
    if not info.get("found"):
        raise SystemExit("✗ 未找到 Vue 实例")

    print("[chars] %s" % cdp.eval(CHARS_JS, refresh_context=True)[:1500], flush=True)

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                   refresh_context=True)
    if not isinstance(raw, str) or raw.count(OLD) != 1:
        raise SystemExit("✗ 读不到 content 或旧句次数 != 1")
    new_raw = raw.replace(OLD, NEW, 1)

    print("[set] %s" % cdp.eval(SET_JS % json.dumps(new_raw), refresh_context=True),
          flush=True)
    print("[preview] %s" % cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    for _ in range(15):
        time.sleep(1)
        d = jload(cdp.eval(DUMP_JS, refresh_context=True))
        if d.get("pv") or d.get("resp"):
            break
    print("[dump] %s" % json.dumps(d, ensure_ascii=False)[:4000], flush=True)
    print("[restore] %s" % cdp.eval(RESTORE_JS, refresh_context=True), flush=True)
    try:
        cdp.close_target(t)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
