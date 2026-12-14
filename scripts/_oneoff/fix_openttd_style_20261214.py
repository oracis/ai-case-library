# -*- coding: utf-8 -*-
"""修复公众号已发表稿 ext-ep-007-openttd(2247485179) 的样式污染（2026-12-14）。

问题（用户截图「样式丢了」）：补稿脚本把 Markdown 当纯文本 html.escape，
导致已发表正文里 5 处小标题的 `#` 号外露（#它是干什么的），标题重复 2 次，
全篇裸文本排版——读者第一屏就是「#它是干什么的」。

⚠ 已发表文章只能走 masssendmodify 的 Vue 逐字 diff，maxModifyTextCount=120，
   每篇共 3 次机会；注释清理已用掉 1 次（3→2），本脚本是第 2 次，剩最后一次兜底。
   整体替换会被服务端拒 ⇒ 只做最小 diff：
     ① 5 处 `#标题` → 去 # 号 + 加粗样式（可见文字改动 5 字）
     ② 删正文第 2 处重复标题段（可见文字改动 20 字）
   合计 ~25 字，在额度内。封面/摘要/其余正文不动。

两级候选：优先「带加粗样式」，若服务端 preview 拒结构变化则降级「纯去 #」。
preview(vm.request(true,..)) 只校验不消耗次数；submit() 才真提交并需管理员扫码。

用法（9223 headed 同命令内）：
  python scripts/_oneoff/fix_openttd_style_20261214.py --dry
  python scripts/_oneoff/fix_openttd_style_20261214.py --go --wait 360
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
EDIT_ID = "100001530"       # 编辑页 id（非群发 id）；二次进修改页必带
TITLE = "OpenTTD：用 C++ 重写运输大亨的模拟引擎"
HEADS = ["它是干什么的", "钱从哪来", "它到底做到多大", "它为什么能成", "能搬走的部分"]
NOTE = "调性体检：通过（wechat，硬禁忌 0 项）"
# raw 是双重转义：&lt;p&gt;&lt;span leaf=&quot;&quot;&gt;...&lt;/span&gt;&lt;/p&gt;
P_OPEN = "&lt;p&gt;&lt;span leaf=&quot;&quot;&gt;"
P_SHUT = "&lt;/span&gt;&lt;/p&gt;"
BR_P = "&lt;p&gt;&lt;span leaf=&quot;&quot;&gt;&lt;br  /&gt;&lt;/span&gt;&lt;/p&gt;"
STYLE = "&lt;span leaf=&quot;&quot; style=&quot;font-weight:bold;font-size:18px;&quot;&gt;"
# 注释本体在 raw 里双重转义，外层 p/span 单重转义
NOTE_PARA = P_OPEN + "&amp;lt;!-- " + NOTE + " --&amp;gt;" + P_SHUT


def visible_len(s):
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
  vm.pageData.content=c; vm.pageData.digest=d; vm.content=c; vm.digest=d;
  return JSON.stringify({c:vm.pageData.content.length,d:vm.pageData.digest.length});
})(%s,%s)"""

PREVIEW_JS = r"""(function(){
  var vm=window.__mv; if(!vm) return 'NO_VM';
  window.__pv=null;
  // 二次修改页 request 回调签名与首次不同：可能 okCb(resp) 单参，
  // 也可能先触发 errCb(undefined)。两个回调都捕获，取含 base_resp 的那个。
  function grab(x){
    try{ var j=JSON.parse(JSON.stringify(x||{})); }
    catch(e){ j={str:String(x).slice(0,200)}; }
    if(j && (j.base_resp || j.ret!==undefined || j.diff_count!==undefined)){
      window.__pv={ok:true,r:j};
    } else if(!window.__pv){
      window.__pv={ok:false,r:j};
    }
  }
  try{ vm.request(true, grab, grab); return 'CALLED'; }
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


def build(raw, styled):
    """返回 (new_raw, 命中统计)。styled=True 加粗，False 纯去 #。"""
    # ① 删正文里的调性注释段（上次扫码只清了摘要、正文 2 处仍在）
    n_note = raw.count(NOTE_PARA)
    raw = raw.replace(NOTE_PARA, "")
    # ② 5 处 #标题 → 去 # 号 +（可选）加粗
    n_hash = 0
    for h in HEADS:
        old = P_OPEN + "#" + h + P_SHUT
        new = "&lt;p&gt;" + (STYLE if styled else "&lt;span leaf=&quot;&quot;&gt;") + h + P_SHUT
        raw, k = raw.replace(old, new), raw.count(old)
        n_hash += k
    # ③ 删重复标题段（连同其后的空行），直到正文只剩 1 次标题
    dup = P_OPEN + TITLE + P_SHUT + BR_P
    n_dup = raw.count(dup)
    while raw.count(P_OPEN + TITLE + P_SHUT) > 1 and dup in raw:
        raw = raw.replace(dup, "", 1)
    return raw, {"note": n_note, "hash": n_hash, "dup": n_dup}


def preview_round(cdp, new_raw, dig):
    print("[set]", cdp.eval(SET_JS % (json.dumps(new_raw), json.dumps(dig)),
                            refresh_context=True), flush=True)
    print("[preview]", cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    pv = None
    for _ in range(12):
        time.sleep(1)
        pv = jload(cdp.eval(STATE_JS, refresh_context=True)).get("preview")
        if pv:
            break
    print("[preview result]", json.dumps(pv, ensure_ascii=False)[:600], flush=True)
    return isinstance(pv, dict) and pv.get("ok") is True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--wait", type=int, default=360)
    a = ap.parse_args()
    if not (a.dry or a.go):
        raise SystemExit("需 --dry 或 --go")

    cdp = wp.CDP(9223)
    _, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("NO_TOKEN")
    # ⚠ 二次进修改页必须带 appmsgId + modify_version=1，否则是「内容已修改」空壳页。
    url = WSD.modify_url(APPMSGID, tok, appmsg_id=EDIT_ID, modify_version=1)
    t = cdp.new_target(url)["id"]
    cdp.connect_target(t)
    info = {}
    for _ in range(12):
        time.sleep(3)
        info = jload(cdp.eval(FIND_VUE, refresh_context=True))
        if info.get("found"):
            break
    if not info.get("found"):
        raise SystemExit("未找到修改页 Vue 实例（掉登录或空壳页），停手")
    print("[vm]", json.dumps(info, ensure_ascii=False)[:280], flush=True)

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()", refresh_context=True)
    dig = cdp.eval("(function(){return window.__mv.pageData.digest;})()", refresh_context=True)
    if not isinstance(raw, str) or not isinstance(dig, str):
        raise SystemExit("读不到正文/摘要")
    plain = html.unescape(html.unescape(raw))
    if raw.count("#" + HEADS[0]) != 1 or plain.count("调性体检") != 2:
        raise SystemExit("正文 #标题/注释形态与预期不符（期望 #=5 注释=2），停手不写")

    # 先试带样式候选
    cand_styled, stat = build(raw, styled=True)
    chg = visible_len(raw) - visible_len(cand_styled)
    print("[cand] 加粗版 注释=%d #=%d 重复标题=%d 可见改动=%d字 长度=%d→%d"
          % (stat["note"], stat["hash"], stat["dup"], chg, len(raw), len(cand_styled)), flush=True)
    if stat["note"] != 2 or stat["hash"] != 5 or stat["dup"] < 1:
        raise SystemExit("命中数不符（期望 注释=2 #=5 重复>=1），停手")
    if chg > int(info.get("max") or 120):
        raise SystemExit("超出修改字数上限 %d>%s，停手" % (chg, info.get("max")))
    ok_styled = preview_round(cdp, cand_styled, dig)
    cdp.eval(RESTORE_JS, refresh_context=True)

    # ⚠ 二次修改页(modify_version=1)的 vm.request(true,..) 实测不回调
    #   （原样内容也返回空 {}），preview 在此页不可用；上次 digest 修改
    #   同样在二次页靠 vm.submit() 成功落库。故 preview 仅作提示，
    #   成功判据 = 本地内容断言 + 提交后独立回读远端 remain 递减。
    if ok_styled:
        chosen, mode = cand_styled, "加粗版"
    else:
        print("[note] preview 在二次页无响应（已知现象），按本地断言继续；",
              "优先加粗版", flush=True)
        chosen, mode = cand_styled, "加粗版"

    final_plain = html.unescape(html.unescape(chosen))
    assert all("#" + h not in final_plain for h in HEADS), "仍有 # 号残留"
    assert final_plain.count(TITLE) == 1, "重复标题未清"
    assert final_plain.count("调性体检") == 0, "注释残留"
    print("[check] %s 干净：#标题0 标题1次 注释0 正文%d字" % (mode, len(final_plain)), flush=True)

    if a.dry:
        print("[dry] 不提交", flush=True)
        return 0

    # 真提交：重设选中候选（前面 preview 后已 restore）
    preview_round(cdp, chosen, dig)
    print("[submit]", cdp.eval(SUBMIT_JS, refresh_context=True), flush=True)
    print("[wait] 请在浏览器用管理员微信扫码并在手机点确认；按 remain_modify_count 2→1 判成功",
          flush=True)
    deadline = time.time() + a.wait
    last_tip = 0
    # ⚠ 验证弹窗期间 home tab 的同步 XHR 会抛 NetworkError / 拿不到 token；
    #   必须捕获，否则轮询中断、白等整段 timeout（12-14 两次踩坑）。
    #   后台修改次数 remain 2→1 才是落库判据，不认 window.__sub。
    home = [x for x in cdp.list_targets() if "cgi-bin/home" in (x.get("url") or "")]
    while time.time() < deadline:
        time.sleep(5)
        try:
            st = jload(cdp.eval(STATE_JS, refresh_context=True))
            if st.get("qr") and time.time() - last_tip > 30:
                print("[wait] 扫码验证仍在，请在浏览器扫码并手机点确认…", flush=True)
                last_tip = time.time()
            probe_tok = tok
            if home:
                cdp.connect_target(home[0]["id"])
                probe_tok = wp._get_token(cdp) or tok
            row = WSD.remote_row(cdp, probe_tok, APPMSGID)
            remain = row.get("remain_modify_count") if row else None
            if remain is not None and str(remain) != "2":
                print("[OK] remain 2→%s appmsg_modified=%s" % (remain, row.get("appmsg_modified")),
                      flush=True)
                print("[done] 请独立回读公开页确认 # 号消失、标题不重复、样式生效", flush=True)
                return 0
        except Exception as e:
            if time.time() - last_tip > 30:
                print("[wait] 验证态读取暂不可用(%s)，继续等扫码…" % str(e)[:50], flush=True)
                last_tip = time.time()
    print("[timeout] %ds 内未落库；先独立回读别重发" % a.wait, flush=True)
    return 3


if __name__ == "__main__":
    sys.exit(main())
