# -*- coding: utf-8 -*-
"""独立只读双回读：B站 StartClaw 已发表列表按标题命中 + 登录态 article/view 正文回读。
2026-12-03 send-draft 点发布后命令在回读阶段被 SIGTERM，台账未落，故独立复核。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import bilibili_publish as bp          # noqa: E402
import bili_draft_api as ba            # noqa: E402
import wechat_publish as wp            # noqa: E402

TITLE = "StartClaw：零配置跑起自己的 AI 助手"
KEYWORDS = ["$1,619 MRR", "21 个活跃订阅"]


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
        print("✗ 已发表列表按标题未命中 StartClaw")
        print("  最新 5 条：")
        for a in arts[:5]:
            print("   ", a.get("id"), a.get("title"))
        return 2
    rid = hit[0].get("id")
    print("✓ 已发表列表命中：id=%s ｜《%s》" % (rid, hit[0].get("title")))

    import bili_edit_published as bep
    view = bep.article_view(cdp, rid)
    content = view.get("content") or (view.get("opus") or {}).get("content") or {}
    paras = content.get("paragraphs") if isinstance(content, dict) else []
    text = " ".join(
        (p.get("text") or "")
        for node in paras
        for p in ([node] + (node.get("nodes") or []))
    ) if paras else str(content)
    print("article/view 正文 %d 字（editable=%s）" % (len(text), view.get("editable")))
    miss = [w for w in KEYWORDS if w not in text]
    if miss:
        print("✗ 正文关键词未命中：%s" % miss)
        print("   text[:300]=%s" % text[:300])
        return 5
    print("✓ 正文关键词命中：%s" % KEYWORDS)
    print("PUBLISHED_ID=%s" % rid)
    print("✓ 双回读通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
