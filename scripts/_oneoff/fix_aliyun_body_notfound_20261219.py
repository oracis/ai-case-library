# -*- coding: utf-8 -*-
"""修复阿里云已发布文章 1802095（20-0）正文首行坏图 —— v2（带抓 toast / 网络响应）。

根因：sync_longtail 默认 --cover-mode body 把 OSS 外链封面 `![](https://case.ydtgo.top/covers/20-0.png)`
拼在正文首行；阿里云抓不到该外链，落成 `https://ucc.alicdn.com/notfound.png` 占位，
公开页第一屏显示「图片无法显示」。对照正常已发布文章（1783930 / 1779976）正文无首行图。

v1（21:23）失败复盘：正文已剥成 2137 字、notfound 归零，用户拖过滑块后页面
「快速弹了一个消息」（toast 未捕获），随后两个阿里云标签消失；重开 `?publish=1802095`
读回的仍是旧 2179 字 ⇒ 发布没生效。v2 用 MutationObserver 抓 toast 文案 +
fetch/XHR 响应记录（window.__wb_net），失败时能说清平台到底报了什么。

用法：
  python -X utf8 scripts/_oneoff/fix_aliyun_body_notfound_20261219.py        # dry
  python -X utf8 scripts/_oneoff/fix_aliyun_body_notfound_20261219.py --go   # 真改+发布
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import yun_finalize as F          # noqa: E402
import juejin_publish as J        # noqa: E402

AID = "1802095"
EDIT_URL = "https://developer.aliyun.com/article/new/cloudnative?publish=%s" % AID

READ_JS = r"""(function(){
  var ta = document.querySelector('.mditor textarea.textarea');
  var t = document.querySelector('#title');
  var m = document.querySelector('#article-editor');
  var cap = document.querySelector('.aliyunCaptcha-top'); var cr = '';
  if (cap) { var r = cap.getBoundingClientRect(); cr = Math.round(r.width)+'x'+Math.round(r.height); }
  return JSON.stringify({
    href: location.href,
    title: t ? t.value : '',
    len: ta ? ta.value.length : -1,
    head: ta ? ta.value.slice(0, 140) : '',
    bad: ta ? (ta.value.indexOf('notfound.png') >= 0) : null,
    mirrorLen: m ? m.value.length : -1,
    cap: cr
  });
})()"""

STRIP_JS = r"""(function(){
  var ta = document.querySelector('.mditor textarea.textarea');
  if (!ta) return 'no-textarea';
  var before = ta.value;
  var re = /^!\[\]\(https:\/\/ucc\.alicdn\.com\/notfound\.png\)\s*\n+/;
  if (!re.test(before)) return 'not-at-head len=' + before.length;
  var nv = before.replace(re, '');
  var setter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype, 'value').set;
  setter.call(ta, nv);
  ta.dispatchEvent(new Event('input', {bubbles: true}));
  return JSON.stringify({before: before.length, after: ta.value.length,
                         head: ta.value.slice(0, 60)});
})()"""

# 抓 toast（.next-message 等一闪而过的提示）+ 网络响应
HOOK_JS = r"""(function(){
  if (window.__wb_hooked) return 'already';
  window.__wb_hooked = 1;
  window.__wb_toast = [];
  window.__wb_net = [];
  var of = window.fetch;
  if (of) {
    window.fetch = function(){
      var a = arguments, u = (a[0] && a[0].url) || a[0] || '';
      var p = of.apply(this, a);
      try {
        p.then(function(r){
          try { r.clone().text().then(function(t){
            window.__wb_net.push({m: (r.request && r.request.method) || 'GET',
                                  u: String(u).slice(0, 180), s: r.status, t: t.slice(0, 600)});
          }); } catch (e) {}
        });
      } catch (e) {}
      return p;
    };
  }
  var oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(m, u){ this.__u = u; this.__m = m; return oo.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function(){
    var x = this;
    x.addEventListener('loadend', function(){
      try { window.__wb_net.push({m: x.__m || '', u: String(x.__u || '').slice(0, 180),
                                  s: x.status, t: String(x.responseText || '').slice(0, 600)}); } catch (e) {}
    });
    return os.apply(this, arguments);
  };
  var sel = '.next-message, .next-message-body, [role=alert], .next-toast';
  try {
    new MutationObserver(function(muts){
      muts.forEach(function(mu){
        (mu.addedNodes || []).forEach(function(n){
          if (n.nodeType !== 1) return;
          var txt = (n.textContent || '').trim();
          if (!txt) return;
          if (n.matches && n.matches(sel) || (n.querySelector && n.querySelector(sel)) || (n.className && /message|toast|notice/i.test(String(n.className)))) {
            window.__wb_toast.push({at: Date.now(), t: txt.slice(0, 300)});
          }
        });
      });
    }).observe(document.body, {childList: true, subtree: true});
  } catch (e) {}
  return 'hooked';
})()"""

DUMP_JS = r"""(function(){
  var ta = document.querySelector('.mditor textarea.textarea');
  return JSON.stringify({
    href: location.href,
    toasts: (window.__wb_toast || []).slice(-12),
    net: (window.__wb_net || []).slice(-12).map(function(x){
      return {m: x.m, u: x.u.slice(0, 120), s: x.s, t: (x.t || '').replace(/\s+/g, ' ').slice(0, 220)};
    }),
    len: ta ? ta.value.length : -1,
    bad: ta ? (ta.value.indexOf('notfound.png') >= 0) : null
  });
})()"""

DIAG_JS = r"""(function(){
  var vis = function(e){ return !!(e.offsetWidth || e.offsetHeight); };
  var btns = [].slice.call(document.querySelectorAll('button')).filter(vis)
    .map(function(b){ return (b.textContent||'').trim(); }).filter(Boolean).slice(0, 24);
  var dlg = [].slice.call(document.querySelectorAll('.next-dialog')).filter(vis)
    .map(function(d){ return [].slice.call(d.querySelectorAll('button'))
      .map(function(b){ return (b.textContent||'').trim(); }).join(','); });
  var cap = ''; var e = document.querySelector('.aliyunCaptcha-top');
  if (e) { var r = e.getBoundingClientRect(); cap = Math.round(r.width)+'x'+Math.round(r.height); }
  return JSON.stringify({href: location.href, btns: btns, dlg: dlg, cap: cap});
})()"""

CONFIRM_JS = """(function(){
  var cands = [].slice.call(document.querySelectorAll('.next-dialog button')).filter(function(b){
    var t = (b.textContent||'').trim();
    return (t === '确认' || t === '继续发布') && b.offsetParent !== null;
  });
  return cands[0] || null;
})()"""


def log(*a):
    print(*a, flush=True)


def safe_eval(cdp, js):
    try:
        return cdp.eval(js)
    except Exception as e:      # noqa: BLE001
        return "__ERR__:%s" % str(e)[:120]


def read_state(cdp):
    r = safe_eval(cdp, READ_JS)
    try:
        return json.loads(r or "{}")
    except Exception:      # noqa: BLE001
        return {"_raw": str(r)[:120]}


def diag(cdp):
    r = safe_eval(cdp, DIAG_JS)
    try:
        return json.loads(r or "{}")
    except Exception:      # noqa: BLE001
        return {}


def attach_editor_tab(cdp):
    """复用 9228 上已打开的 ?publish=<aid> 编辑页标签；没有就新开。"""
    for t in cdp._http("/json"):
        if t.get("type") != "page":
            continue
        if ("publish=%s" % AID) in (t.get("url") or "") or ("edit=%s" % AID) in (t.get("url") or ""):
            tid = t["id"]
            cdp.ws = J._WS(t["webSocketDebuggerUrl"])
            try:
                cdp.send_browser("Target.activateTarget", {"targetId": tid})
            except Exception:      # noqa: BLE001
                pass
            log("复用已打开的编辑页标签:", tid)
            return tid, False
    log("没找到已打开的编辑页，新开:", EDIT_URL)
    tid = cdp.open(EDIT_URL)
    time.sleep(12)
    return tid, True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="真的改写正文并点发布")
    ap.add_argument("--captcha-wait", type=int, default=420)
    a = ap.parse_args()

    proc, cdp = F._connect(headed=True)
    try:
        cdp.bws.sock.settimeout(90)
        tid, opened = attach_editor_tab(cdp)
        cdp.ws.sock.settimeout(90)
        st = {}
        for _ in range(40):
            st = read_state(cdp)
            if st.get("len", -1) > 0 and not st.get("cap", "").replace("0x0", ""):
                break
            if st.get("cap") and st.get("cap") != "0x0":
                break
            time.sleep(1)
        log("  编辑页状态:", json.dumps({k: st.get(k) for k in ("len", "bad", "cap", "mirrorLen")}, ensure_ascii=False),
            "title=%r" % (st.get("title") or "")[:36])
        if st.get("cap") and st.get("cap") != "0x0":
            F._wait_captcha(cdp, a.captcha_wait, where="（读取编辑页时）")
            for _ in range(30):
                st = read_state(cdp)
                if st.get("len", -1) > 0:
                    break
                time.sleep(1)
            log("  过滑块后: len=%s bad=%s head=%r" % (st.get("len"), st.get("bad"), (st.get("head") or "")[:100]))
        if st.get("len", -1) <= 0:
            raise SystemExit("✗ 正文没带出来（len<=0），停手")
        if st.get("bad") is False:
            log("✅ 正文里已经没有 notfound.png（可能此前已改过），无需处理")
            return 0
        if not re.match(r"^!\[.*notfound\.png\)", st.get("head") or ""):
            log("  ⚠ 正文含 notfound.png 但不在首行前缀，需人工看:", st.get("head"))
            return 3

        # 备份改前全文到 tmp/
        full_js = "(function(){var e=document.querySelector('.mditor textarea.textarea');return e?e.value:'';})()"
        full_before = safe_eval(cdp, full_js) or ""
        bpath = os.path.join(ROOT, "tmp", "ali_1802095_body_before_%s.txt" % time.strftime("%Y%m%d_%H%M%S"))
        with open(bpath, "w", encoding="utf-8", newline="\n") as f:
            f.write(full_before)
        log("  改前正文已备份: %s (%d chars)" % (os.path.relpath(bpath, ROOT), len(full_before)))
        expect = re.sub(r"^!\[\]\(https://ucc\.alicdn\.com/notfound\.png\)\s*\n+", "", full_before, count=1)
        log("  预览: 剥后 %d 字，首段=%r" % (len(expect), expect[:44]))
        if not a.go:
            log("（dry，未写入编辑器、未点发布）")
            return 0

        log("  安装 hook:", safe_eval(cdp, HOOK_JS))
        r = safe_eval(cdp, STRIP_JS)
        log("  剥离写入:", str(r)[:200])
        time.sleep(2)
        st2 = read_state(cdp)
        full_after = safe_eval(cdp, full_js) or ""
        log("  写入后回读: len=%s bad=%s mirrorLen=%s" % (st2.get("len"), st2.get("bad"), st2.get("mirrorLen")))
        if st2.get("bad") is not False:
            raise SystemExit("✗ 写入后编辑器正文仍含 notfound.png，停手")
        if len(full_after) != len(expect) or full_after[:30] != expect[:30]:
            log("  ⚠ 写入后长度/首段与预期有差：写入=%d 预期=%d 首=%r" % (len(full_after), len(expect), full_after[:30]))
            raise SystemExit("✗ 正文改写结果和预期不一致，停手（未点发布）")
        log("  ✅ 正文改写一致，首段=%r" % full_after[:40])

        # 点「发布文章」
        pos = F._pos_of(cdp, """
          [].filter.call(document.querySelectorAll('button'),
            function(e){ return (e.textContent||'').trim() === '发布文章'; })[0]""")
        if not isinstance(pos, dict):
            raise SystemExit("✗ 没找到「发布文章」按钮")
        log("  点「发布文章」@ %s,%s" % (pos["x"], pos["y"]))
        F._click_real(cdp, pos)
        time.sleep(2.5)
        d0 = diag(cdp)
        log("  点击后:", json.dumps({k: d0.get(k) for k in ("href", "dlg", "cap")}, ensure_ascii=False))

        deadline = time.time() + 120 + a.captcha_wait
        clicked_confirm = 0
        warned = False
        seen_toasts = 0
        last_dump = 0
        while time.time() < deadline:
            d = diag(cdp)
            href = d.get("href") or ""
            if re.search(r"/article/%s" % AID, href):
                log("  ✅ 已跳转回文章页:", href)
                time.sleep(1.5)
                log("  DUMP:", (safe_eval(cdp, DUMP_JS) or "")[:1500])
                return 0
            # 抓 toast
            try:
                dd = json.loads(safe_eval(cdp, DUMP_JS) or "{}")
                ts = dd.get("toasts") or []
                if len(ts) > seen_toasts:
                    for t in ts[seen_toasts:]:
                        log("  🔔 TOAST:", t.get("t"))
                    seen_toasts = len(ts)
            except Exception:      # noqa: BLE001
                pass
            if d.get("dlg"):
                p = F._pos_of(cdp, CONFIRM_JS)
                if isinstance(p, dict) and clicked_confirm < 6:
                    log("  确认框 → 真实点击 (%s,%s) 弹窗按钮=%s" % (p["x"], p["y"], d["dlg"]))
                    F._click_real(cdp, p)
                    clicked_confirm += 1
                    time.sleep(2.2)
                    continue
            cap = d.get("cap") or ""
            if cap and cap not in ("0x0", ""):
                if not warned:
                    log("  ⚠ 滑块弹出了（%s）：请在 9228 窗口里人工拖一下，脚本原地等" % cap)
                    warned = True
                F._wait_captcha(cdp, a.captcha_wait, where="（点发布后）")
                time.sleep(2)
                continue
            if time.time() - last_dump > 20:
                last_dump = time.time()
                log("  …等待中 href=%s dlg=%s cap=%s" % (href[-60:], d.get("dlg"), cap))
            time.sleep(1.0)
        log("  最终 DUMP:", (safe_eval(cdp, DUMP_JS) or "")[:2500])
        try:
            import base64
            dat = (cdp.send("Page.captureScreenshot", {"format": "png"}).get("result") or {}).get("data")
            if dat:
                p = os.path.join(ROOT, "tmp", "ali_body_fix_stuck.png")
                open(p, "wb").write(base64.b64decode(dat))
                log("  截图: tmp/ali_body_fix_stuck.png")
        except Exception as e:      # noqa: BLE001
            log("  截图失败:", e)
        return 2
    finally:
        try:
            cdp.close()
        except Exception:      # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
