# -*- coding: utf-8 -*-
"""只读探测：公众号已发表列表里 Divine Widgets 的 more 菜单有哪些入口。

不点删除、不点修改，只 dump 菜单文本 + 截图。同进程起有头 Chrome，退出时回收。
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
          "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"

import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402

LIST_URL = ("https://mp.weixin.qq.com/cgi-bin/appmsgpublish"
            "?sub=list&begin=0&count=10&token=%s&lang=zh_CN")
KW = "Divine Widgets"

JS_FIND = r"""
(function (kw) {
  var area = document.querySelector('.weui-desktop-layout__main__area');
  if (!area) return JSON.stringify({err: 'no-area'});
  var blocks = [].slice.call(area.querySelectorAll('.weui-desktop-block'));
  var out = [], pos = null;
  blocks.forEach(function (b, i) {
    var t = (b.innerText || '').replace(/\s+/g, ' ');
    if (t.indexOf(kw) < 0) return;
    var more = b.querySelector('.more_icon button') || b.querySelector('.more_icon');
    out.push({idx: i, text: t.slice(0, 260), hasMore: !!more});
    if (more && !pos) {
      more.scrollIntoView({block: 'center'});
      var r = more.getBoundingClientRect();
      pos = {x: Math.round(r.left + r.width / 2),
             y: Math.round(r.top + r.height / 2)};
    }
  });
  return JSON.stringify({n: blocks.length, hits: out, pos: pos});
})(%s)
"""

JS_MENU = r"""
(function () {
  var out = [];
  document.querySelectorAll('li,span,a,button').forEach(function (x) {
    var s = (x.innerText || '').trim();
    if (!s || s.length > 12) return;
    var r = x.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    if (/删除|修改|编辑|撤回|投诉|申诉|转载|预览|数据/.test(s)) {
      out.push({txt: s, x: Math.round(r.left + r.width / 2),
                y: Math.round(r.top + r.height / 2),
                cls: (x.className || '').toString().slice(0, 50)});
    }
  });
  return JSON.stringify(out);
})()
"""

JS_ANCHOR = r"""
(function () {
  var out = [];
  document.querySelectorAll('a').forEach(function (a) {
    var s = (a.innerText || '').trim();
    var r = a.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    if (s.indexOf('Divine') >= 0 || (a.href || '').indexOf('appmsg') >= 0) {
      out.push({txt: s.slice(0, 60), href: (a.href || '').slice(0, 180)});
    }
  });
  return JSON.stringify(out.slice(0, 12));
})()
"""


def click_at(cdp, x, y):
    cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    time.sleep(0.3)
    for t in ("mousePressed", "mouseReleased"):
        cdp.send("Input.dispatchMouseEvent",
                 {"type": t, "x": x, "y": y, "button": "left",
                  "clickCount": 1, "modifiers": 0})
        time.sleep(0.2)


def main():
    wp._autostart_chrome_if_needed(port=9222)
    cdp = wp.CDP(9222)
    tid, tok = wp._connect_mp(cdp)
    print("token=%s tid=%s" % (tok, tid[:12]))
    cdp.send("Page.navigate", {"url": LIST_URL % tok})
    time.sleep(9)

    found = json.loads(cdp.eval(JS_FIND % json.dumps(KW),
                                refresh_context=True) or "{}")
    print("列表块=%s 命中=%d" % (found.get("n"), len(found.get("hits") or [])))
    for h in found.get("hits") or []:
        print("  · %s" % h["text"][:220])
    anchors = json.loads(cdp.eval(JS_ANCHOR, refresh_context=True) or "[]")
    print("相关链接：")
    for a in anchors:
        print("  · %s | %s" % (a["txt"], a["href"]))

    drafts, dok = ws.fetch_draft_remote(cdp, tok)
    print("\n草稿箱 fetch_ok=%s total=%d" % (dok, len(drafts)))
    rows = sorted(drafts.items(), key=lambda kv: (kv[1].get("update_time") or 0))
    for aid, d in rows:
        print("  · %s | %s | %s" % (
            time.strftime("%m-%d %H:%M", time.localtime(d.get("update_time") or 0)),
            aid, (d.get("title") or "")[:60]))

    pos = found.get("pos")
    if not pos:
        print("✗ 没找到 more 入口（发表失败行没有操作菜单），跳过菜单探测")
    else:
        print("点 more @(%s,%s)" % (pos["x"], pos["y"]))
        click_at(cdp, pos["x"], pos["y"])
        time.sleep(2)
        menu = json.loads(cdp.eval(JS_MENU, refresh_context=True) or "[]")
        print("菜单项：")
        seen = set()
        for m in menu:
            k = (m["txt"], m["x"], m["y"])
            if k in seen:
                continue
            seen.add(k)
            print("  · %-8s @(%s,%s) cls=%s" % (m["txt"], m["x"], m["y"], m["cls"]))
    r = cdp.send("Page.captureScreenshot", {"format": "png"})
    import base64
    p = os.path.join(ROOT, "tmp", "wx_divine_menu_1203.png")
    with open(p, "wb") as f:
        f.write(base64.b64decode(r["result"]["data"]))
    print("截图 %s" % os.path.relpath(p, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
