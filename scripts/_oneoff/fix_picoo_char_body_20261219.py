# -*- coding: utf-8 -*-
"""一次性：给公众号已发表稿 picoo（2247485167）正文补回丢掉的后半句（真提交）。

背景：本地 out/articles/picoo.html 的同句丢了「能确认的只有公开产品描述和支付网关数字。」，
线上已发表正文同样只剩「本文都不知道；。」。用户「把线上那篇也一起改了吧」。

🚨 通道（2026-12-19 实测，勿换）：
  · **整体替换 `vm.pageData.content` 会被服务端拒**（preview 走 error 回调、
    POST 只带 content、无 modify_detail）——必须走平台自己的**逐字 diff 交互**：
    点 `span.character` → 菜单「修改」→ 填 `input.frm_input` → 「确定」。
  · 逐字交互后 `vm.modifyTextList` 生成 1 条记录（index=2484 / modifyType=1 /
    beforeText="。" / afterText=新句 / diffCount=19），`vm.request(true,…)`
    preview 返回 `ret=0`（**不消耗次数**），`vm.submit()` 才真提交。
  · 正文改动上限 `maxModifyTextCount=120`，本篇 remain_modify_count=3。

用法（起浏览器与本脚本须同一条命令内；提交后可能要管理员扫码）：
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/fix_picoo_char_body_20261219.py --dry
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/fix_picoo_char_body_20261219.py --go --wait 300

判据（红线 #18/#20）：**独立回读** —— ① appmsgpublish 的 remain_modify_count
递减；② 另开 tab 重新加载修改页，逐字断言新句命中、旧「；。」清零。
脚本自报成功一律不算数。
"""
import argparse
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
ANCHOR = "本文都不知道；。"
TAIL = "能确认的只有公开产品描述和支付网关数字。"
EXPECT_AFTER = "本文都不知道；" + TAIL

FIND_VM = r"""(function(){
  var all=document.querySelectorAll('body *'), seen=[], stack=[];
  for(var i=0;i<all.length;i++) if(all[i].__vue__) stack.push(all[i].__vue__);
  while(stack.length){
    var vm=stack.pop(); if(!vm||seen.indexOf(vm)>=0) continue; seen.push(vm);
    if(vm.pageData && typeof vm.pageData.content==='string' && typeof vm.request==='function'){
      window.__mv=vm;
      var d=vm.$data||{};
      return JSON.stringify({found:true, max_text:d.maxModifyTextCount,
        curr_content:d.currModifyContentCount, list_len:(vm.modifyTextList||[]).length});
    }
    var ch=vm.$children||[]; for(var j=0;j<ch.length;j++) stack.push(ch[j]);
    if(vm.$parent) stack.push(vm.$parent);
  }
  return JSON.stringify({found:false, url:location.href,
    head:(document.body.innerText||'').slice(0,160)});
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
  var dup=text.indexOf(anchor, idx+1)>=0;
  var el=spans[idx+anchor.length-1];
  if(!el) return JSON.stringify({found:false, reason:'no span'});
  el.scrollIntoView({block:'center', inline:'center'});
  var r=el.getBoundingClientRect();
  return JSON.stringify({found:true, n:spans.length, idx:idx, dup:dup,
    ch:el.textContent, ctx:text.slice(Math.max(0,idx+anchor.length-13), idx+anchor.length+12),
    x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2),
    w:Math.round(r.width), h:Math.round(r.height)});
})(%s)"""

MENU_JS = r"""(function(label){
  var els=Array.from(document.querySelectorAll('.weui-desktop-popover-menu__item'))
    .filter(function(e){
      var r=e.getBoundingClientRect();
      return r.width>0&&r.height>0 && (e.innerText||'').trim()===label;
    });
  if(!els.length) return JSON.stringify({found:false});
  var r=els[0].getBoundingClientRect();
  return JSON.stringify({found:true,x:Math.round(r.left+r.width/2),
                         y:Math.round(r.top+r.height/2)});
})(%s)"""

SET_INPUT_JS = r"""(function(txt){
  var els=Array.from(document.querySelectorAll('input.frm_input,input,textarea'))
    .filter(function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0;});
  if(!els.length) return 'NO_INPUT';
  var e=els[0], vm=window.__mv;
  e.focus(); e.value=txt;
  e.dispatchEvent(new Event('input',{bubbles:true}));
  e.dispatchEvent(new Event('change',{bubbles:true}));
  if(vm) vm.textModifyingAfter=txt;
  return JSON.stringify({val:e.value, len:e.value.length});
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
  return JSON.stringify({list:vm.modifyTextList||[], list_len:(vm.modifyTextList||[]).length,
    curr_content:d.currModifyContentCount, max_text:d.maxModifyTextCount,
    over:d.modifyingTextOverCount, disabled:d.modifyingDisabled});
})()"""

PREVIEW_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__pv=null;
  try{ vm.request(true, function(r){window.__pv={ok:true,r:JSON.parse(JSON.stringify(r||{}))};},
       function(e){window.__pv={ok:false,e:JSON.stringify(e||{}).slice(0,600)};});
       return 'CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

SUBMIT_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  try{ vm.submit(); return 'SUBMIT_CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

QR_JS = r"""(function(){
  var bt=document.body.innerText||'';
  return JSON.stringify({qr:/扫码|二维码|管理员验证|安全验证/.test(bt),
                         tail:bt.slice(-260), url:location.href});
})()"""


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


def plain_text(raw):
    return re.sub(r"<[^>]+>", "", html.unescape(html.unescape(raw)))


def open_modify(cdp, url, wait=9):
    t = cdp.new_target(url)["id"]
    cdp.connect_target(t)
    time.sleep(wait)
    return t, jload(cdp.eval(FIND_VM, refresh_context=True))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--wait", type=int, default=300)
    a = ap.parse_args()
    if not (a.dry or a.go):
        raise SystemExit("需 --dry 或 --go")

    wp._autostart_chrome_if_needed(port=9222)
    cdp = wp.CDP(9222)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("NO_TOKEN（需人工扫码登录）")

    before = WSD.remote_row(cdp, tok, APPMSGID)
    if not before:
        raise SystemExit("✗ 已发表列表读不到该篇，停手")
    remain0 = before.get("remain_modify_count")
    print("[基线] remain_modify_count=%s ｜ can_modify=%s ｜ wording=%r"
          % (remain0, before.get("can_modify"), before.get("modify_wording")), flush=True)
    if str(before.get("can_modify")) not in ("1", "True"):
        raise SystemExit("✗ can_modify 非 1，平台不让改，停手")

    url = WSD.modify_url(APPMSGID, tok)
    tid, info = open_modify(cdp, url)
    print("[vm] %s" % json.dumps(info, ensure_ascii=False)[:300], flush=True)
    if not info.get("found"):
        raise SystemExit("✗ 未找到修改页 Vue 实例（掉登录或空壳页）")

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                   refresh_context=True)
    if not isinstance(raw, str):
        raise SystemExit("✗ 读不到 pageData.content")
    if EXPECT_AFTER in plain_text(raw):
        print("✓ 线上已是新句，幂等停住")
        return 0
    if raw.count(ANCHOR) != 1:
        raise SystemExit("✗ 锚点出现次数 != 1（线上正文可能已变），停手不写")

    loc = jload(cdp.eval(LOCATE_JS % json.dumps(ANCHOR, ensure_ascii=False),
                         refresh_context=True))
    print("[locate] %s" % json.dumps(loc, ensure_ascii=False)[:400], flush=True)
    if not loc.get("found") or loc.get("dup") or loc.get("ch") != "。":
        raise SystemExit("✗ 定位失败/锚点不唯一/末字不是「。」，停手")
    time.sleep(1.0)

    click(cdp, loc["x"], loc["y"])
    m = jload(cdp.eval(MENU_JS % json.dumps("修改", ensure_ascii=False),
                       refresh_context=True))
    if not m.get("found"):
        raise SystemExit("✗ 没有可见「修改」菜单项，停手")
    click(cdp, m["x"], m["y"])
    time.sleep(0.7)
    print("[fill] %s" % cdp.eval(SET_INPUT_JS % json.dumps(TAIL, ensure_ascii=False),
                                 refresh_context=True), flush=True)
    time.sleep(0.5)
    conf = jload(cdp.eval(CONFIRM_JS, refresh_context=True))
    if not conf.get("found"):
        raise SystemExit("✗ 找不到「确定」，停手")
    click(cdp, conf["x"], conf["y"])
    time.sleep(1.0)

    st = jload(cdp.eval(STATE_JS, refresh_context=True))
    print("[修改记录] %s" % json.dumps(st, ensure_ascii=False)[:800], flush=True)
    lst = st.get("list") or []
    if st.get("list_len") != 1:
        raise SystemExit("✗ 修改记录应为 1 条，实际 %s ⇒ 停住不提交" % st.get("list_len"))
    rec = lst[0]
    if (rec.get("modifyType") != 1 or rec.get("beforeText") != "。"
            or rec.get("afterText") != TAIL):
        raise SystemExit("✗ 修改记录内容不符 ⇒ 停住不提交：%s"
                         % json.dumps(rec, ensure_ascii=False)[:300])
    diff = int(rec.get("diffCount") or 0)
    if st.get("max_text") and diff > int(st["max_text"]):
        raise SystemExit("✗ 改动 %d 字超上限 %s，停手" % (diff, st["max_text"]))
    if st.get("disabled") or (st.get("over") or 0) > 0:
        raise SystemExit("✗ 平台标记超限/禁用，停手")
    print("  ✓ 逐字记录 1 条｜diffCount=%d ≤ %s" % (diff, st.get("max_text")), flush=True)

    print("[preview] %s" % cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    pv = None
    for _ in range(15):
        time.sleep(1)
        pv = jload(cdp.eval(r"JSON.stringify(window.__pv||{})", refresh_context=True))
        if pv:
            break
    print("[preview 结果] %s" % json.dumps(pv, ensure_ascii=False)[:500], flush=True)
    ok_pv = isinstance(pv, dict) and pv.get("ok") and \
        int((pv.get("r") or {}).get("base_resp", {}).get("ret", -1)) == 0
    if not ok_pv:
        raise SystemExit("✗ preview 未过（ret != 0），不提交")

    if a.dry:
        print("[dry] 未 submit、未消耗修改次数；关 tab 丢弃编辑态", flush=True)
        try:
            cdp.close_target(tid)
        except Exception:
            pass
        return 0

    print("\n⚠ 正在提交修改。若窗口弹出管理员扫码，请立即用微信扫一次（最多等 %d 秒）。"
          % a.wait, flush=True)
    print("[submit] %s" % cdp.eval(SUBMIT_JS, refresh_context=True), flush=True)

    deadline = time.time() + a.wait
    last_tip = 0.0
    landed = False
    row = None
    while time.time() < deadline:
        time.sleep(5)
        q = jload(cdp.eval(QR_JS, refresh_context=True))
        if q.get("qr") and time.time() - last_tip > 30:
            print("[wait] 扫码/验证弹窗仍在，等待管理员确认…", flush=True)
            last_tip = time.time()
        row = WSD.remote_row(cdp, tok, APPMSGID)
        remain = row.get("remain_modify_count") if row else None
        if remain is not None and str(remain) != str(remain0):
            print("[落库] remain_modify_count %s→%s ｜ appmsg_modified=%s ｜ wording=%r"
                  % (remain0, remain, row.get("appmsg_modified"),
                     row.get("modify_wording")), flush=True)
            landed = True
            break
    if not landed:
        print("✗ %ds 内后台修改次数未变，**未确认落库**；别重跑，先独立回读再定。"
              % a.wait, flush=True)
        return 3

    # —— 独立回读：另开 tab 重新加载修改页，逐字断言 ——
    try:
        cdp.close_target(tid)
    except Exception:
        pass
    time.sleep(2)
    url2 = WSD.modify_url(APPMSGID, tok, appmsg_id=str(row.get("appmsg_id") or "") or None)
    tid2, info2 = open_modify(cdp, url2, wait=10)
    print("[回读 vm] %s" % json.dumps(info2, ensure_ascii=False)[:300], flush=True)
    if not info2.get("found"):
        print("⚠ 回读页未找到 Vue（可能是「内容已修改」空壳页）。"
              "落库证据仅 remain_modify_count 递减，正文逐字回读**未完成**。", flush=True)
        return 4
    raw2 = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                    refresh_context=True)
    if not isinstance(raw2, str):
        print("⚠ 回读页读不到 content，正文逐字回读**未完成**。", flush=True)
        return 4
    txt2 = plain_text(raw2)
    ok_new = EXPECT_AFTER in txt2
    ok_old = ANCHOR not in txt2
    print("[回读] 新句命中=%s ｜ 旧「；。」清零=%s ｜ 正文 %d 字"
          % (ok_new, ok_old, len(raw2)), flush=True)
    i = txt2.find("本文都不知道")
    print("[回读上下文] %r" % txt2[max(0, i - 30):i + 60], flush=True)
    print("[连号标点] %s" % re.findall(r"[。，；：][ \t]*[。，；：]", txt2)[:5], flush=True)
    try:
        cdp.close_target(tid2)
    except Exception:
        pass
    print("[结论] %s" % ("PASS" if (ok_new and ok_old) else "UNCONFIRMED"), flush=True)
    return 0 if (ok_new and ok_old) else 4


if __name__ == "__main__":
    sys.exit(main())
