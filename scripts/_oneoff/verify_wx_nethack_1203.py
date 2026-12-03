# -*- coding: utf-8 -*-
"""独立双回读：公众号 NetHack（沿用草稿 100000255）是否真的发表成功。

三重判据（缺一不可）：
  1. 已发表列表按标题命中，且该行**不是「发表失败」**（12-03 divine-widgets
     就是列表命中但后台标「发表失败」，差点误判成功）；
  2. content_url 匿名 GET HTTP 200；
  3. 公开页正文关键词命中（不是「此内容因涉嫌违反…发送失败」）。
"""
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
          "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)

import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402

TITLE = "游戏厅：NetHack"
KW = ["NetHack", "Roguelike", "地牢", "Yendor"]
JS_ROW = r"""
(function (kw) {
  var area = document.querySelector('.weui-desktop-layout__main__area');
  if (!area) return JSON.stringify({err:'no-area'});
  var hits = [];
  [].slice.call(area.querySelectorAll('.weui-desktop-block')).forEach(function (b) {
    var t = (b.innerText || '').replace(/\s+/g, ' ');
    if (t.indexOf(kw) >= 0) hits.push(t.slice(0, 260));
  });
  return JSON.stringify({hits: hits});
})(%s)
"""
LIST_URL = ("https://mp.weixin.qq.com/cgi-bin/appmsgpublish"
            "?sub=list&begin=0&count=10&token=%s&lang=zh_CN")


def main():
    wp._autostart_chrome_if_needed(port=9222)
    cdp = wp.CDP(9222)
    tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("✗ 拿不到 token")
    pubs, ok = ws.fetch_published_remote(cdp, tok)
    print("fetch_ok=%s total=%d" % (ok, len(pubs)))
    hits = [p for p in pubs if TITLE in (p.get("title") or "")]
    if not hits:
        raise SystemExit("✗ 已发表记录未命中标题")
    h = hits[0]
    rid = str(h.get("appmsg_id") or "")
    url = h.get("content_url") or ""
    print("HIT appmsgid=%s" % rid)
    print("URL=%s" % url[:160])

    # UI 状态文字：必须排除「发表失败」
    cdp.send("Page.navigate", {"url": LIST_URL % tok})
    import time
    time.sleep(8)
    rows = json.loads(cdp.eval(JS_ROW % json.dumps("NetHack"),
                               refresh_context=True) or "{}")
    print("UI 命中 %d 行：" % len(rows.get("hits") or []))
    for t in rows.get("hits") or []:
        print("  · %s" % t)
    if any("发表失败" in t for t in rows.get("hits") or []):
        raise SystemExit("✗ 后台标「发表失败」，不算成功")

    if not url:
        raise SystemExit("✗ 无 content_url，第二路无法回读")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    print("公开页 HTTP 200，%d 字节" % len(html))
    if "发送失败" in html or "违反相关法律法规" in html:
        raise SystemExit("✗ 公开页显示违规拦截，不算成功")
    miss = [k for k in KW if k not in html]
    if miss:
        raise SystemExit("✗ 公开页关键词未命中：%s" % miss)
    print("✓ 关键词命中：%s" % KW)
    print("✓ 三重回读通过，真发表成功")
    return 0


if __name__ == "__main__":
    sys.exit(main())
