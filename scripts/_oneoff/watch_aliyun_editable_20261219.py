# -*- coding: utf-8 -*-
"""只读巡检：阿里云 1802095 是否已过审核、可编辑（发布按钮可用）。

背景：改封面提交后文章重新进审核，编辑页提示「内容审核中，暂不支持编辑。」
+ 「发布文章」按钮 disabled。审核期间不可改正文；本脚本只刷新已打开的
`?publish=1802095` 编辑页并读状态，不点任何按钮、不写内容。

用法：python -X utf8 scripts/_oneoff/watch_aliyun_editable_20261219.py --max-min 45 --interval 60
退出码：0=已可编辑；1=超时仍审核中；2=异常（页面丢失等）
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import yun_finalize as F          # noqa: E402
import juejin_publish as J        # noqa: E402

AID = "1802095"
EDIT_URL = "https://developer.aliyun.com/article/new/cloudnative?publish=%s" % AID

STATE_JS = r"""(function(){
  var ta = document.querySelector('.mditor textarea.textarea');
  var t = document.querySelector('#title');
  var b = null;
  [].slice.call(document.querySelectorAll('button')).forEach(function(x){
    if ((x.textContent || '').trim() === '发布文章') b = x;
  });
  var cap = document.querySelector('.aliyunCaptcha-top'); var cr = '';
  if (cap) { var r = cap.getBoundingClientRect(); cr = Math.round(r.width)+'x'+Math.round(r.height); }
  var txt = document.body.innerText || '';
  return JSON.stringify({
    href: location.href,
    len: ta ? ta.value.length : -1,
    bad: ta ? (ta.value.indexOf('notfound.png') >= 0) : null,
    title: t ? t.value : '',
    btn: b ? {disabled: !!b.disabled, cls: String(b.className).slice(0, 90)} : null,
    auditing: txt.indexOf('内容审核中') >= 0,
    cap: cr
  });
})()"""


def read(cdp):
    r = cdp.eval(STATE_JS)
    try:
        return json.loads(r or "{}")
    except Exception:      # noqa: BLE001
        return {"_raw": str(r)[:200]}


def attach(cdp):
    for t in cdp._http("/json"):
        if t.get("type") == "page" and ("publish=%s" % AID) in (t.get("url") or ""):
            cdp.ws = J._WS(t["webSocketDebuggerUrl"])
            return t["id"]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--max-min", type=int, default=45)
    a = ap.parse_args()

    proc, cdp = F._connect(headed=True)
    try:
        cdp.bws.sock.settimeout(90)
        tid = attach(cdp)
        if not tid:
            print("没找到 ?publish= 编辑页标签，新开一个", flush=True)
            tid = cdp.open(EDIT_URL)
            time.sleep(10)
        cdp.ws.sock.settimeout(60)
        deadline = time.time() + a.max_min * 60
        n = 0
        while time.time() < deadline:
            n += 1
            cdp.send("Page.reload", {"ignoreCache": True})
            time.sleep(10)
            st = read(cdp)
            cap = st.get("cap") or ""
            # 万一重载被滑块挡住 → 等一会儿再看（不点任何东西）
            if cap and cap != "0x0":
                time.sleep(8)
                st = read(cdp)
            ts = time.strftime("%H:%M:%S")
            btn_ok = bool(st.get("btn")) and not st["btn"].get("disabled")
            print("%s #%d len=%s bad=%s auditing=%s btnDisabled=%s cap=%s"
                  % (ts, n, st.get("len"), st.get("bad"), st.get("auditing"),
                     (st.get("btn") or {}).get("disabled"), cap), flush=True)
            if st.get("len", -1) > 0 and st.get("auditing") is False and btn_ok:
                print("%s ✅ 已出审核：正文已带出且「发布文章」按钮可用（bad=%s）"
                      % (ts, st.get("bad")), flush=True)
                return 0
            time.sleep(max(5, a.interval - 10))
        print("超时：%d 分钟仍在审核中" % a.max_min, flush=True)
        return 1
    finally:
        try:
            cdp.close()
        except Exception:      # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
