# -*- coding: utf-8 -*-
"""只读探查（不 submit、不消耗修改次数）：picoo 已发表正文逐字修改机制。

目标：把线上正文里「本文都不知道；。」的最后一个「。」逐字改成
      「能确认的只有公开产品描述和支付网关数字。」——即只动 1 个字符位、
      改动 20 字（上限 maxModifyTextCount=120）。

步骤：定位目标 span.character → 真实鼠标点击 → 读可见菜单 → 点「修改」→
      读输入框约束（maxlength）→ 填新文本 → 确定 → 读 vm.modifyTextList /
      currModifyContentCount → preview（不消耗次数）→ 抓 content_check 参数。
结束直接关 tab（未 submit，编辑态随 tab 丢弃）。

用法：
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/probe_picoo_char_modify_20261219.py
"""
import json
import os
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp           # noqa: E402
import wechat_set_digest as WSD       # noqa: E402

APPMSGID = "2247485167"
ANCHOR = "本文都不知道；。"          # 定位用：整段锚点（唯一）
TAIL = "能确认的只有公开产品描述和支付网关数字。"   # 替换掉锚点最后一个「。」

HOOK_JS = r"""(function(){
  window.__wb_posts=[];
  var O=XMLHttpRequest.prototype.open, S=XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open=function(m,u){this.__wb_u=u;return O.apply(this,arguments);};
  XMLHttpRequest.prototype.send=function(b){
    try{window.__wb_posts.push({url:String(this.__wb_u||''),body:String(b||'').slice(0,20000)});}catch(e){}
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
      return JSON.stringify({found:true, max_text:d.maxModifyTextCount,
        curr_content:d.currModifyContentCount, text_count:d.modifyTextCount,
        list_len:(vm.modifyTextList||[]).length});
    }
    var ch=vm.$children||[]; for(var j=0;j<ch.length;j++) stack.push(ch[j]);
    if(vm.$parent) stack.push(vm.$parent);
  }
  return JSON.stringify({found:false});
})()"""

LOCATE_JS = r"""(function(anchor){
  var spans=Array.from(document.querySelectorAll('span.character'))
    .filter(function(e){
      var c=String(e.className||'');
      return c.indexOf('page_title_char')<0 && c.indexOf('digest_char')<0;
    });
  var text=spans.map(function(e){return e.textContent||'';}).join('');
  var idx=text.indexOf(anchor);
  if(idx<0) return JSON.stringify({found:false, n:spans.length, head:text.slice(0,80)});
  var second=text.indexOf(anchor, idx+1);
  var ti=idx+anchor.length-1;                 // 锚点最后一个字符（「。」）
  var el=spans[ti];
  if(!el) return JSON.stringify({found:false, reason:'no span at '+ti});
  var r=el.getBoundingClientRect();
  return JSON.stringify({found:true, n:spans.length, idx:idx, dup:second>=0,
    target_index:ti, ch:el.textContent,
    ctx:text.slice(Math.max(0,ti-12), ti+12),
    x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2),
    w:Math.round(r.width), h:Math.round(r.height)});
})(%s)"""

MENU_LIST_JS = r"""(function(){
  var els=Array.from(document.querySelectorAll('.weui-desktop-popover-menu__item,'
    +' .weui-desktop-popover__item, [class*="popover"] a, [class*="popover"] li'));
  var vis=els.filter(function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0;});
  return JSON.stringify(vis.map(function(e){
    var r=e.getBoundingClientRect();
    return {t:(e.innerText||'').trim().slice(0,20), cls:String(e.className).slice(0,60),
            x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2)};
  }).slice(0,20));
})()"""

MENU_JS = r"""(function(label){
  var els=Array.from(document.querySelectorAll('.weui-desktop-popover-menu__item,'
    +' .weui-desktop-popover__item, [class*="popover"] a, [class*="popover"] li'));
  var vis=els.filter(function(e){
    var r=e.getBoundingClientRect();
    return r.width>0&&r.height>0 && (e.innerText||'').trim()===label;
  });
  if(!vis.length) return JSON.stringify({found:false});
  var r=vis[0].getBoundingClientRect();
  return JSON.stringify({found:true,x:Math.round(r.left+r.width/2),
                         y:Math.round(r.top+r.height/2)});
})(%s)"""

INPUT_JS = r"""(function(){
  var els=Array.from(document.querySelectorAll('input,textarea'))
    .filter(function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0;});
  return JSON.stringify(els.slice(0,8).map(function(e){
    var r=e.getBoundingClientRect();
    return {tag:e.tagName, cls:String(e.className).slice(0,80),
            maxlength:e.getAttribute('maxlength'), val:(e.value||'').slice(0,60),
            ph:(e.getAttribute('placeholder')||'').slice(0,40),
            x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2)};
  }));
})()"""

SET_INPUT_JS = r"""(function(txt){
  var els=Array.from(document.querySelectorAll('input,textarea'))
    .filter(function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0;});
  if(!els.length) return 'NO_INPUT';
  var e=els[0], vm=window.__mv;
  e.focus(); e.value=txt;
  e.dispatchEvent(new Event('input',{bubbles:true}));
  e.dispatchEvent(new Event('change',{bubbles:true}));
  if(vm) vm.textModifyingAfter=txt;
  return JSON.stringify({val:e.value, len:e.value.length,
    after:vm?vm.textModifyingAfter:null});
})(%s)"""

CONFIRM_JS = r"""(function(){
  var els=Array.from(document.querySelectorAll('a,button,span,div,li'))
    .filter(function(e){
      var t=(e.innerText||'').trim();
      return (t==='确定'||t==='确认'||t==='保存'||t==='完成') && e.children.length===0;
    }).filter(function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0;});
  if(!els.length) return JSON.stringify({found:false});
  var r=els[0].getBoundingClientRect();
  return JSON.stringify({found:true,txt:els[0].innerText.trim(),
                         x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)});
})()"""

STATE_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  var d=vm.$data||{};
  return JSON.stringify({
    list:JSON.stringify(vm.modifyTextList||[]).slice(0,1200),
    list_len:(vm.modifyTextList||[]).length,
    curr_content:d.currModifyContentCount, text_count:d.modifyTextCount,
    max_text:d.maxModifyTextCount,
    before:vm.textModifyingBefore, after:vm.textModifyingAfter,
    over:d.modifyingTextOverCount, disabled:d.modifyingDisabled,
    tips:(document.body.innerText||'').slice(-300)});
})()"""

PREVIEW_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__pv=null;
  try{ vm.request(true, function(r){window.__pv={ok:true,r:JSON.parse(JSON.stringify(r||{}))};},
       function(e){window.__pv={ok:false,e:JSON.stringify(e||{}).slice(0,600)};});
       return 'CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

POSTS_JS = r"""(function(){return JSON.stringify(window.__wb_posts||[]);})()"""


SCROLL_JS = r"""(function(anchor){
  var spans=Array.from(document.querySelectorAll('span.character'))
    .filter(function(e){
      var c=String(e.className||'');
      return c.indexOf('page_title_char')<0 && c.indexOf('digest_char')<0;
    });
  var text=spans.map(function(e){return e.textContent||'';}).join('');
  var idx=text.indexOf(anchor);
  if(idx<0) return JSON.stringify({found:false});
  var el=spans[idx+anchor.length-1];
  if(!el) return JSON.stringify({found:false});
  el.scrollIntoView({block:'center', inline:'center'});
  var r=el.getBoundingClientRect();
  return JSON.stringify({found:true,
    x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2),
    w:Math.round(r.width), h:Math.round(r.height),
    scrollY:Math.round(window.scrollY||0)});
})(%s)"""


def jload(raw):
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}


def click(cdp, x, y):
    cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    time.sleep(0.12)
    for typ in ("mousePressed", "mouseReleased"):
        cdp.send("Input.dispatchMouseEvent",
                 {"type": typ, "x": x, "y": y, "button": "left", "clickCount": 1})
        time.sleep(0.12)
    time.sleep(0.5)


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
    print("[vm] %s" % cdp.eval(FIND_VM, refresh_context=True), flush=True)

    loc = jload(cdp.eval(LOCATE_JS % json.dumps(ANCHOR, ensure_ascii=False),
                         refresh_context=True))
    print("[locate] %s" % json.dumps(loc, ensure_ascii=False)[:600], flush=True)
    if not loc.get("found") or loc.get("dup"):
        raise SystemExit("✗ 定位失败或锚点不唯一，停手")

    sc = jload(cdp.eval(SCROLL_JS % json.dumps(ANCHOR, ensure_ascii=False),
                        refresh_context=True))
    print("[scroll] %s" % json.dumps(sc, ensure_ascii=False), flush=True)
    if not sc.get("found"):
        raise SystemExit("✗ 滚动定位失败，停手")
    time.sleep(1.0)

    click(cdp, sc["x"], sc["y"])
    print("[menu] %s" % cdp.eval(MENU_LIST_JS, refresh_context=True)[:900], flush=True)

    m = jload(cdp.eval(MENU_JS % json.dumps("修改", ensure_ascii=False),
                       refresh_context=True))
    if not m.get("found"):
        raise SystemExit("✗ 没有可见「修改」菜单项，停手")
    click(cdp, m["x"], m["y"])
    time.sleep(0.7)
    print("[input] %s" % cdp.eval(INPUT_JS, refresh_context=True)[:900], flush=True)
    print("[fill] %s" % cdp.eval(SET_INPUT_JS % json.dumps(TAIL, ensure_ascii=False),
                                 refresh_context=True), flush=True)
    time.sleep(0.5)
    print("[state 填后] %s" % cdp.eval(STATE_JS, refresh_context=True)[:900], flush=True)

    conf = jload(cdp.eval(CONFIRM_JS, refresh_context=True))
    print("[confirm] %s" % json.dumps(conf, ensure_ascii=False), flush=True)
    if conf.get("found"):
        click(cdp, conf["x"], conf["y"])
    else:
        for typ in ("keyDown", "keyUp"):
            cdp.send("Input.dispatchKeyEvent",
                     {"type": typ, "key": "Enter", "code": "Enter",
                      "windowsVirtualKeyCode": 13})
    time.sleep(1.0)
    print("[state 确定后] %s" % cdp.eval(STATE_JS, refresh_context=True)[:1400], flush=True)

    print("[preview] %s" % cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    for _ in range(15):
        time.sleep(1)
        pv = jload(cdp.eval(r"JSON.stringify(window.__pv||{})", refresh_context=True))
        if pv:
            break
    print("[preview 结果] %s" % json.dumps(pv, ensure_ascii=False)[:900], flush=True)

    posts = jload(cdp.eval(POSTS_JS, refresh_context=True))
    for i, p in enumerate(posts if isinstance(posts, list) else []):
        kv = urllib.parse.parse_qs(p.get("body", ""), keep_blank_values=True)
        print("[POST %d] %s" % (i, str(p.get("url", ""))[:90]), flush=True)
        print("   keys=%s" % list(kv)[:16], flush=True)
        if "modify_detail" in kv:
            print("   modify_detail=%s" % kv["modify_detail"][0][:600], flush=True)

    print("[未 submit] 直接关 tab，编辑态丢弃、不消耗修改次数", flush=True)
    try:
        cdp.close_target(t)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
