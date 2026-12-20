# -*- coding: utf-8 -*-
"""只读：独立回读 picoo（2247485167）修改后的线上正文。

改过一次后再进修改页必须带 `appmsgId` + `modify_version=1`，否则是
「内容已修改」空壳页（#125 / wechat_set_digest.modify_url 注释）。

先从 appmsgpublish 原始 row 里找 appmsgId；找不到就把候选逐个试，
直到页面里出现 Vue 实例且能读到 pageData.content，再逐字断言。

用法：
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/readback_picoo_published_20261219.py
"""
import html
import json
import os
import re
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
EXPECT = "本文都不知道；能确认的只有公开产品描述和支付网关数字。"
OLD = "本文都不知道；。"

FIND_VM = r"""(function(){
  var all=document.querySelectorAll('body *'), seen=[], stack=[];
  for(var i=0;i<all.length;i++) if(all[i].__vue__) stack.push(all[i].__vue__);
  while(stack.length){
    var vm=stack.pop(); if(!vm||seen.indexOf(vm)>=0) continue; seen.push(vm);
    if(vm.pageData && typeof vm.pageData.content==='string' && typeof vm.request==='function'){
      window.__mv=vm;
      return JSON.stringify({found:true, len:vm.pageData.content.length,
        url:location.href});
    }
    var ch=vm.$children||[]; for(var j=0;j<ch.length;j++) stack.push(ch[j]);
    if(vm.$parent) stack.push(vm.$parent);
  }
  return JSON.stringify({found:false, url:location.href,
    head:(document.body.innerText||'').slice(0,160)});
})()"""

BODY_TEXT_JS = r"""(function(){
  var spans=Array.from(document.querySelectorAll('span.character'))
    .filter(function(e){
      var c=String(e.className||'');
      return c.indexOf('page_title_char')<0 && c.indexOf('digest_char')<0;
    });
  return JSON.stringify({n:spans.length,
    text:spans.map(function(e){return e.textContent||'';}).join('')});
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

    row = WSD.remote_row(cdp, tok, APPMSGID)
    print("[row] %s" % json.dumps(row, ensure_ascii=False)[:1500], flush=True)
    if not row:
        raise SystemExit("✗ 读不到该篇")

    cands = []
    for k in ("appmsg_id", "appmsgid", "content_url", "link"):
        v = row.get(k)
        if v:
            cands.append((k, str(v)))
    extra = re.findall(r"appmsgId=(\d+)", json.dumps(row, ensure_ascii=False))
    for e in extra:
        cands.append(("regex", e))
    print("[候选 appmsgId] %s" % cands, flush=True)

    def try_url(u):
        t = cdp.new_target(u)["id"]
        cdp.connect_target(t)
        time.sleep(9)
        info = jload(cdp.eval(FIND_VM, refresh_context=True))
        return t, info

    t, info = try_url(WSD.modify_url(APPMSGID, tok))
    print("[试 0 无 appmsgId] %s" % json.dumps(info, ensure_ascii=False)[:250], flush=True)
    if not info.get("found"):
        try:
            cdp.close_target(t)
        except Exception:
            pass
        got = False
        for label, v in cands:
            if not v.isdigit():
                continue
            u = WSD.modify_url(APPMSGID, tok, appmsg_id=v, modify_version=1)
            t, info = try_url(u)
            print("[试 %s=%s] %s" % (label, v,
                                      json.dumps(info, ensure_ascii=False)[:250]),
                  flush=True)
            if info.get("found"):
                got = True
                break
            try:
                cdp.close_target(t)
            except Exception:
                pass
        if not got:
            raise SystemExit("✗ 所有候选都打不开真实修改页；正文逐字回读未完成")

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                   refresh_context=True)
    if isinstance(raw, str):
        txt = re.sub(r"<[^>]+>", "", html.unescape(html.unescape(raw)))
    else:
        txt = ""
    body = jload(cdp.eval(BODY_TEXT_JS, refresh_context=True))
    dom_txt = body.get("text") or ""
    print("[content] %d 字 ｜ [DOM 逐字 span] %d 个 / %d 字"
          % (len(txt), body.get("n") or 0, len(dom_txt)), flush=True)

    for name, s in (("content", txt), ("DOM", dom_txt)):
        if not s:
            continue
        i = s.find("本文都不知道")
        print("[%s] 新句命中=%s ｜ 旧「；。」清零=%s"
              % (name, EXPECT in s, OLD not in s), flush=True)
        if i >= 0:
            print("[%s 上下文] %r" % (name, s[max(0, i - 30):i + 60]), flush=True)
        print("[%s 连号标点] %s"
              % (name, re.findall(r"[。，；：][ \t]*[。，；：]", s)[:5]), flush=True)

    try:
        cdp.close_target(t)
    except Exception:
        pass
    ok = (EXPECT in txt and OLD not in txt) or (EXPECT in dom_txt and OLD not in dom_txt)
    print("[结论] %s" % ("PASS" if ok else "UNCONFIRMED"), flush=True)
    return 0 if ok else 4


if __name__ == "__main__":
    sys.exit(main())
