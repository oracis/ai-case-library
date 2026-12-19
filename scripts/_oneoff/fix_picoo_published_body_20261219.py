# -*- coding: utf-8 -*-
"""⛔ 已作废的路线（2026-12-19 实测）：给公众号已发表稿 picoo（2247485167）补回后半句。

🚨🚨 **本脚本的「整篇替换 `vm.pageData.content`」路线被服务端拒，不要照抄**：
    `vm.request(true,…)` 的 preview 直接走 error 回调（POST 只带 `content`、
    无 `modify_detail`）—— 与 #126 / #135 记的「整体替换被拒」一致。
    **真正生效的通道是 `fix_picoo_char_body_20261219.py` 的逐字 diff 交互**
    （点 `span.character` → 菜单「修改」→ 填 `input.frm_input` → 「确定」）。
    本文件只作为「这条路走不通」的排障证据入库，别再重写一遍。

背景：本地 out/articles/picoo.html 与 md 同句不一致——html 版丢了
「能确认的只有公开产品描述和支付网关数字。」，只剩「本文都不知道；。」。
用户「补回 html 那半句」+「把线上那篇也一起改了吧」。

走**已发表文章修改页**（masssendmodify）的官方 Vue diff 通道：
  · `vm.pageData.content` / `vm.pageData.digest` 是 content_check 的参数来源；
  · `vm.request(true, cb, cb)` 只校验（preview），不消耗次数；`vm.submit()` 才真提交；
  · `maxModifyTextCount=120`，每篇共 3 次机会（当前 remain_modify_count=3）。

用法（起浏览器与本脚本须同一条命令内；9222 = 公众号 profile）：
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/fix_picoo_published_body_20261219.py --dry
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/fix_picoo_published_body_20261219.py --go --wait 300

判据（红线 #18/#20）：**独立回读** —— 提交后另开新 tab 重新加载修改页，
逐字断言新句命中、旧「；。」清零，且 appmsgpublish 的 remain_modify_count 递减。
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
OLD = "本文都不知道；。"
NEW = "本文都不知道；能确认的只有公开产品描述和支付网关数字。"

FIND_VUE = r"""(function(){
  var all=document.querySelectorAll('body *');
  for(var i=0;i<all.length;i++){
    var vm=all[i].__vue__;
    if(vm && vm.pageData && typeof vm.pageData.content==='string'
       && typeof vm.pageData.digest==='string' && typeof vm.request==='function'){
      window.__mv = vm;
      return JSON.stringify({found:true,
        content_len:vm.pageData.content.length,
        digest_len:vm.pageData.digest.length,
        title:vm.pageData.title,
        max_text:vm.maxModifyTextCount||(vm.$data&&vm.$data.maxModifyTextCount),
        url:location.href});
    }
  }
  return JSON.stringify({found:false, url:location.href,
    head:(document.body.innerText||'').slice(0,200)});
})()"""

SET_JS = r"""(function(c){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__orig_c=vm.pageData.content;
  vm.pageData.content=c; vm.content=c;
  return JSON.stringify({len:vm.pageData.content.length});
})(%s)"""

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
  try{ vm.submit(); return 'SUBMIT_CALLED'; }
  catch(e){ return 'THROW '+String(e.message).slice(0,200); }
})()"""

RESTORE_JS = r"""(function(){
  var vm=window.__mv;
  if(!vm||typeof window.__orig_c==='undefined') return 'NOOP';
  vm.pageData.content=window.__orig_c; vm.content=window.__orig_c;
  return 'RESTORED';
})()"""

STATE_JS = r"""(function(){
  var bt=document.body.innerText||'';
  return JSON.stringify({qr:/扫码|二维码|管理员验证|安全验证/.test(bt),
    tail:bt.slice(-280), preview:window.__pv||null, url:location.href});
})()"""


def jload(raw):
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}


def plain_text(raw):
    """pageData.content 是 HTML 实体转义态 → 读者可见纯文本。"""
    return re.sub(r"<[^>]+>", "", html.unescape(html.unescape(raw)))


def open_modify(cdp, url, wait=9):
    t = cdp.new_target(url)["id"]
    cdp.connect_target(t)
    time.sleep(wait)
    info = jload(cdp.eval(FIND_VUE, refresh_context=True))
    return t, info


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
    print("[基线] remain_modify_count=%s ｜ can_modify=%s ｜ title=%r"
          % (remain0, before.get("can_modify"), before.get("title")), flush=True)
    if str(before.get("can_modify")) not in ("1", "True"):
        raise SystemExit("✗ can_modify 非 1，平台不让改，停手")

    url = WSD.modify_url(APPMSGID, tok)
    tid, info = open_modify(cdp, url)
    print("[vm] %s" % json.dumps(info, ensure_ascii=False)[:400], flush=True)
    if not info.get("found"):
        raise SystemExit("✗ 未找到修改页 Vue 实例（掉登录或空壳页）")

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                   refresh_context=True)
    if not isinstance(raw, str):
        raise SystemExit("✗ 读不到 pageData.content")

    n_old = raw.count(OLD)
    print("[match] 旧句出现 %d 次 ｜ 原正文 %d 字" % (n_old, len(raw)), flush=True)
    if n_old != 1:
        raise SystemExit("✗ 旧句出现次数 != 1，停手不写（线上正文可能已变）")
    if NEW in raw:
        print("✓ 线上已是新句，幂等停住")
        return 0

    new_raw = raw.replace(OLD, NEW, 1)
    before_txt, after_txt = plain_text(raw), plain_text(new_raw)
    changed = abs(len(after_txt) - len(before_txt))
    print("[diff] 读者可见改动 %d 字（上限 %s）" % (changed, info.get("max_text")),
          flush=True)
    if info.get("max_text") and changed > int(info["max_text"]):
        raise SystemExit("✗ 超出正文修改字数上限，停手")
    i = after_txt.find("本文都不知道")
    print("[after] %r" % after_txt[max(0, i - 40):i + 60], flush=True)
    assert OLD not in after_txt and NEW in after_txt

    print("[set] %s" % cdp.eval(SET_JS % json.dumps(new_raw), refresh_context=True),
          flush=True)
    print("[preview] %s" % cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    pv = None
    for _ in range(15):
        time.sleep(1)
        pv = jload(cdp.eval(STATE_JS, refresh_context=True)).get("preview")
        if pv:
            break
    print("[preview 结果] %s" % json.dumps(pv, ensure_ascii=False)[:900], flush=True)

    if a.dry:
        print("[dry] 恢复原值、不提交：%s"
              % cdp.eval(RESTORE_JS, refresh_context=True), flush=True)
        try:
            cdp.close_target(tid)
        except Exception:
            pass
        return 0 if isinstance(pv, dict) and pv.get("ok") else 2

    if not (isinstance(pv, dict) and pv.get("ok")):
        print("✗ preview 未过，不提交（整体替换被服务端拒时只能删了重建，需用户裁定）",
              flush=True)
        cdp.eval(RESTORE_JS, refresh_context=True)
        return 2

    print("\n⚠ 正在提交修改。若窗口弹出管理员扫码，请立即用微信扫一次（最多等 %d 秒）。"
          % a.wait, flush=True)
    print("[submit] %s" % cdp.eval(SUBMIT_JS, refresh_context=True), flush=True)

    deadline = time.time() + a.wait
    last_tip = 0.0
    landed = False
    while time.time() < deadline:
        time.sleep(5)
        st = jload(cdp.eval(STATE_JS, refresh_context=True))
        if st.get("qr") and time.time() - last_tip > 30:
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

    # —— 独立回读：另开新 tab 重新加载修改页，逐字断言 ——
    try:
        cdp.close_target(tid)
    except Exception:
        pass
    time.sleep(2)
    tid2, info2 = open_modify(cdp, url, wait=10)
    print("[回读 vm] %s" % json.dumps(info2, ensure_ascii=False)[:300], flush=True)
    if not info2.get("found"):
        print("⚠ 回读页未找到 Vue（可能是「内容已修改」空壳页，需带 appmsgId+modify_version）。"
              "落库证据仅有 remain_modify_count 递减，正文逐字回读**未完成**。", flush=True)
        return 4
    raw2 = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                    refresh_context=True)
    if not isinstance(raw2, str):
        print("⚠ 回读页读不到 content，正文逐字回读**未完成**。", flush=True)
        return 4
    txt2 = plain_text(raw2)
    ok_new = NEW in txt2
    ok_old = OLD not in txt2
    print("[回读] 新句命中=%s ｜ 旧「；。」清零=%s ｜ 正文 %d 字"
          % (ok_new, ok_old, len(raw2)), flush=True)
    i = txt2.find("本文都不知道")
    print("[回读上下文] %r" % txt2[max(0, i - 40):i + 60], flush=True)
    try:
        cdp.close_target(tid2)
    except Exception:
        pass
    print("[结论] %s" % ("PASS" if (ok_new and ok_old) else "UNCONFIRMED"), flush=True)
    return 0 if (ok_new and ok_old) else 4


if __name__ == "__main__":
    sys.exit(main())
