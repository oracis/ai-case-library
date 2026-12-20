#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探测 CodeMirror 虚拟滚动下：.cm-content 可挂的 view 对象 / 滚动后 innerText 长度 / doc.length。"""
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
cdp.open("https://cloud.tencent.com/developer/article/write-new/2815819?draftId=366149")
time.sleep(10)

M = """JSON.stringify((function(){
  var c = document.querySelector('.cm-content');
  var s = document.querySelector('.cm-scroller');
  var own = c ? Object.keys(c).filter(function(k){return /cm|view|View|state/i.test(k);}) : [];
  var v = c && c.cmView;
  var out = {ownKeys: own, hasCmView: !!v, cmViewKeys: v ? Object.keys(v).slice(0,20) : [],
    innerLen: ((c||{innerText:''}).innerText||'').length,
    scrollerH: s ? s.scrollHeight : null, clientH: s ? s.clientHeight : null};
  try {
    var view = v && (v.view || (v.rootView && v.rootView.view));
    out.viewFound = !!view;
    if (view && view.state && view.state.doc) out.docLen = view.state.doc.length;
  } catch(e) { out.err = String(e).slice(0,80); }
  // 找一组可能的挂载点
  out.probe = {};
  ['cm-editor','cm-scroller','cm-content'].forEach(function(cls){
    var e = document.querySelector('.'+cls);
    if (!e) return;
    out.probe[cls] = Object.keys(e).filter(function(k){return !/^on/.test(k);}).slice(0,25);
  });
  return out;
})())"""
print("TOP:", str(cdp.eval(M))[:1800])

# 滚到底再看 innerText
print("scroll:", cdp.eval("""JSON.stringify((function(){
  var s=document.querySelector('.cm-scroller'); if(!s) return {err:'no scroller'};
  s.scrollTop = s.scrollHeight; return {scrollTop:s.scrollTop, scrollH:s.scrollHeight, clientH:s.clientHeight};
})())"""))
time.sleep(1.2)
print("BOTTOM innerLen:", cdp.eval("(document.querySelector('.cm-content').innerText||'').length"),
      "tail:", repr(str(cdp.eval("(document.querySelector('.cm-content').innerText||'').slice(-90)"))[-100:]))
