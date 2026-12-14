# -*- coding: utf-8 -*-
"""清掉公众号已发表稿 ext-ep-007-openttd(2247485179) 正文/摘要里可见的调性注释。

2026-12-14 用户明确要求「公众号已发表正文里那段可见的『调性体检』注释，这个改掉」。
根因：12-14 补稿脚本对含 `<!-- 调性体检：... -->` 的产物直接 html.escape，
注释被转成可见文本写进草稿；发表后正文 2 处 + 摘要 1 处对读者可见。

走已发表文章修改页（masssendmodify）的官方 Vue diff 通道（CHANGELOG PLATFORM_NOTES）：
  - `maxModifyTextCount=120`，每篇共 3 次机会；整体替换会被服务端拒，
    这里只删三段共 ~100 字，在额度内。
  - `vm.pageData.content` / `vm.pageData.digest` 是 content_check 的参数来源；
    `vm.request(true, cb, cb)` 只校验不消耗次数，`vm.submit()` 才真提交。
  - ⚠ 二次进修改页要带 appmsgId + modify_version=1（wechat_set_digest.modify_url）。

用法（9223 headed 同命令内）：
  python scripts/_oneoff/clean_openttd_tone_note_20261214.py --dry
  python scripts/_oneoff/clean_openttd_tone_note_20261214.py --go --wait 300
"""
import argparse
import html
import json
import os
import re
import sys
import time

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402
import wechat_set_digest as WSD  # noqa: E402

APPMSGID = "2247485179"
TITLE = "OpenTTD：用 C++ 重写运输大亨的模拟引擎"
NOTE = "调性体检：通过（wechat，硬禁忌 0 项）"
# pageData.content 是 HTML 实体转义态：注释本体双重转义，外层 p/span 单重转义
NOTE_RAW = "&amp;lt;!-- " + NOTE + " --&amp;gt;"
# raw 里属性引号也转义：&lt;span leaf=&quot;&quot;&gt;
PARA_RE = re.compile(r"&lt;p&gt;&lt;span leaf=&quot;&quot;&gt;" + re.escape(NOTE_RAW)
                     + r"&lt;/span&gt;&lt;/p&gt;")
# digest 与正文同为双重转义
NOTE_DIG = NOTE_RAW


def visible_len(s):
    """读者看到的字符数：raw 双重实体 → HTML → 纯文本（注释当可见文本保留）。"""
    h = html.unescape(html.unescape(s)).replace("<!--", "\x01").replace("-->", "\x02")
    h = re.sub(r"<[^>]+>", "", h)
    return len(h.replace("\x01", "<!--").replace("\x02", "-->"))

FIND_VUE = r"""(function(){
  var all=document.querySelectorAll('body *');
  for(var i=0;i<all.length;i++){
    var vm=all[i].__vue__;
    if(vm && vm.pageData && typeof vm.pageData.content==='string'
       && typeof vm.pageData.digest==='string' && typeof vm.request==='function'){
      window.__mv = vm;
      return JSON.stringify({found:true, content_len:vm.pageData.content.length,
        digest_len:vm.pageData.digest.length,
        max:vm.maxModifyTextCount||vm.$data.maxModifyTextCount,
        title:vm.pageData.title});
    }
  }
  return JSON.stringify({found:false});
})()"""

SET_JS = r"""(function(c,d){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__orig_c=vm.pageData.content; window.__orig_d=vm.pageData.digest;
  vm.pageData.content=c; vm.pageData.digest=d;
  vm.content=c; vm.digest=d;
  return JSON.stringify({c:vm.pageData.content.length,d:vm.pageData.digest.length});
})(%s,%s)"""

PREVIEW_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__pv=null;
  try{ vm.request(true, function(r){window.__pv={ok:true,r:JSON.parse(JSON.stringify(r||{}))};},
       function(e){window.__pv={ok:false,e:String(e&&e.errmsg||e).slice(0,300)};});
       return 'CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

SUBMIT_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__sub=true;
  try{ vm.submit(); return 'SUBMIT_CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

RESTORE_JS = r"""(function(){
  var vm=window.__mv;
  if(!vm||typeof window.__orig_c==='undefined') return 'NOOP';
  vm.pageData.content=window.__orig_c; vm.pageData.digest=window.__orig_d;
  vm.content=window.__orig_c; vm.digest=window.__orig_d;
  return 'RESTORED';
})()"""

STATE_JS = r"""(function(){
  var bt=document.body.innerText||'';
  return JSON.stringify({qr:/扫码|二维码|管理员验证|安全验证/.test(bt),
    tail:bt.slice(-280), preview:window.__pv||null, submit:!!window.__sub});
})()"""


def jload(raw):
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--wait", type=int, default=300)
    a = ap.parse_args()
    if not (a.dry or a.go):
        raise SystemExit("需 --dry 或 --go")

    cdp = wp.CDP(9223)
    _, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("NO_TOKEN")
    url = WSD.modify_url(APPMSGID, tok)
    t = cdp.new_target(url)["id"]
    cdp.connect_target(t)
    time.sleep(9)
    info = jload(cdp.eval(FIND_VUE, refresh_context=True))
    print("[vm]", json.dumps(info, ensure_ascii=False)[:300], flush=True)
    if not info.get("found"):
        raise SystemExit("✗ 未找到修改页 Vue 实例（可能掉登录或空壳页）")

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()", refresh_context=True)
    dig = cdp.eval("(function(){return window.__mv.pageData.digest;})()", refresh_context=True)
    if not isinstance(raw, str) or not isinstance(dig, str):
        raise SystemExit("✗ 读不到正文/摘要")

    new_raw, n_para = PARA_RE.subn("", raw)
    new_dig, n_dig = dig.replace(NOTE_DIG, ""), dig.count(NOTE_DIG)
    print("[match] 正文注释段=%d 摘要注释=%d 原正文=%d→%d 摘要=%d→%d"
          % (n_para, n_dig, len(raw), len(new_raw), len(dig), len(new_dig)), flush=True)
    if n_para != 2 or n_dig != 1:
        raise SystemExit("✗ 匹配数不符（期望正文2/摘要1），停手不写")
    plain = html.unescape(new_raw)
    if NOTE in plain or NOTE in html.unescape(new_dig):
        raise SystemExit("✗ 替换后仍有注释残留")
    if len(plain) < 2000:
        raise SystemExit("✗ 删注释后正文过薄，停手")
    changed = (visible_len(raw) - visible_len(new_raw)) + (visible_len(dig) - visible_len(new_dig))
    print("[diff] 读者可见改动 %d 字（上限 %s）" % (changed, info.get("max")), flush=True)
    if info.get("max") and changed > int(info["max"]):
        raise SystemExit("✗ 超出正文修改字数上限，停手")
    print("[after] 首段=%r" % html.unescape(new_raw)[:100], flush=True)

    print("[set] 改前端编辑态", cdp.eval(SET_JS % (json.dumps(new_raw), json.dumps(new_dig)),
                                       refresh_context=True), flush=True)
    print("[preview]", cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    for _ in range(12):
        time.sleep(1)
        pv = jload(cdp.eval(STATE_JS, refresh_context=True)).get("preview")
        if pv:
            break
    print("[preview result]", json.dumps(pv, ensure_ascii=False)[:1200], flush=True)

    if a.dry:
        print("[dry] 恢复原值、不提交", cdp.eval(RESTORE_JS, refresh_context=True), flush=True)
        return 0 if isinstance(pv, dict) and pv.get("ok") else 2

    if not (isinstance(pv, dict) and pv.get("ok")):
        print("✗ preview 未过，不提交（整体替换被服务端拒时只能删了重建，需用户裁定）", flush=True)
        cdp.eval(RESTORE_JS, refresh_context=True)
        return 2
    print("[submit]", cdp.eval(SUBMIT_JS, refresh_context=True), flush=True)
    print("[wait] 请在浏览器用管理员微信扫码并在手机上点确认；按后台 remain_modify_count 递减判成功…",
          flush=True)
    deadline = time.time() + a.wait
    last_tip = 0
    while time.time() < deadline:
        time.sleep(5)
        st = jload(cdp.eval(STATE_JS, refresh_context=True))
        if st.get("qr") and time.time() - last_tip > 30:
            print("[wait] 扫码验证仍在，等待管理员确认…", flush=True)
            last_tip = time.time()
        # ⚠ 不能用 window.__sub（自己设的恒 true）；只认后台修改次数递减
        row = WSD.remote_row(cdp, tok, APPMSGID)
        remain = row.get("remain_modify_count") if row else None
        if remain is not None and str(remain) != "3":
            print("[OK] remain_modify_count=3→%s appmsg_modified=%s digest=%r"
                  % (remain, row.get("appmsg_modified"), (row.get("digest") or "")[:100]), flush=True)
            print("[done] 请独立回读公开页确认正文注释消失", flush=True)
            return 0
    print("[timeout] %ds 内后台修改次数未变，未落库；先独立回读确认，别重发" % a.wait, flush=True)
    return 3


if __name__ == "__main__":
    sys.exit(main())
