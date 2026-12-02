# -*- coding: utf-8 -*-
"""独立只读双回读：B站 Coral 已发表列表按标题命中 + 公开页正文回读。"""
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import bilibili_publish as bp          # noqa: E402
import bili_draft_api as ba            # noqa: E402
import wechat_publish as wp            # noqa: E402

TITLE = "Coral：帮你部署托管开源 AI agent"
AID = 54182564
EXPECT = ["开源 agent", "托管", "$3,150"]


def main():
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
              "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=bp.PUB_PORT)
    cdp = wp.CDP(bp.PUB_PORT)
    ba._bili_tab(cdp)
    arts = ba.list_published_articles(cdp) or []
    print("已发表列表共 %d 条" % len(arts))
    hit = [a for a in arts if TITLE in (a.get("title") or "")]
    if not hit:
        print("✗ 已发表列表按标题未命中")
        return 2
    print("✓ 已发表列表命中：id=%s ｜《%s》"
          % (hit[0].get("id"), hit[0].get("title")))
    # 匿名公开页是 B站反爬空壳（~1.3KB，无正文），正文走登录态 article/view。
    import bili_edit_published as bep
    view = bep.article_view(cdp, AID)
    content = view.get("content") or (view.get("opus") or {}).get("content") or {}
    text = str(content)
    paras = content.get("paragraphs") if isinstance(content, dict) else []
    if paras:
        text = " ".join(
            (p.get("text") or "")
            for node in paras
            for p in ([node] + (node.get("nodes") or []))
        )
    print("article/view 正文 %d 字（editable=%s）" % (len(text), view.get("editable")))
    if not any(w in text for w in EXPECT):
        print("[debug] view keys=%s title=%s" %
              (list(view.keys()), view.get("title")))
        print("[debug] text[:300]=%s" % text[:300])
    miss = [w for w in EXPECT if w not in text]
    if miss:
        print("✗ 公开页关键词未命中：%s" % miss)
        return 5
    print("✓ 公开页正文关键词命中：%s" % EXPECT)
    print("✓ 双回读通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
