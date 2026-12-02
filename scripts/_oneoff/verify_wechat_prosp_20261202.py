# -*- coding: utf-8 -*-
"""独立只读双回读：公众号 PROSP 已发表列表命中 + 公开页正文回读。"""
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import wechat_publish as wp          # noqa: E402
import wechat_sync as ws             # noqa: E402

TITLE = "PROSP：把 B2B 销售的一整天，压成一个按钮"
EXPECT = ["PROSP", "B2B", "销售"]     # 公开页正文关键词


def main():
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
              "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=wp.CDP_PORT)
    cdp = wp.CDP(wp.CDP_PORT)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        print("✗ 拿不到 token")
        return 1
    pubs, ok = ws.fetch_published_remote(cdp, tok)
    print("已发表列表读取：%s，共 %d 条" % (ok, len(pubs)))
    rows = pubs.values() if isinstance(pubs, dict) else pubs
    hit = [v for v in rows if TITLE in (v.get("title") or "")]
    if not hit:
        print("✗ 已发表列表按标题未命中")
        return 2
    url = hit[0].get("content_url") or ""
    print("✓ 已发表列表命中：appmsg_id=%s ｜ %s"
          % (hit[0].get("appmsg_id"), url[:70]))
    if not url:
        print("✗ 无 content_url，无法做公开页回读")
        return 3
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8", "ignore")
            print("公开页 HTTP %d，%d 字节" % (r.status, len(html)))
    except Exception as e:                                  # noqa: BLE001
        print("✗ 公开页抓取失败：%s" % e)
        return 4
    miss = [w for w in EXPECT if w not in html]
    if miss:
        print("✗ 公开页关键词未命中：%s" % miss)
        return 5
    print("✓ 公开页正文关键词全命中：%s" % EXPECT)
    print("✓ 双回读通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
