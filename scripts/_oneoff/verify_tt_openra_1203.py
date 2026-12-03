# -*- coding: utf-8 -*-
"""独立只读核验：头条已发表列表按标题命中 openra（发布脚本自报 RATE_LIMIT 不可信）。"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"

import wechat_publish as wp
import chrome_cdp_launch as cl
import toutiao_publish as tt

TITLE = "OpenRA：C# 重写的红警"


def main():
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=tt.CDP_PORT, profile=cl.PLAT_PROFILE)
    cdp = wp.CDP(tt.CDP_PORT)
    arts = tt.fetch_published_articles(cdp, max_page=2) or []
    print("已发表列表 %d 条" % len(arts), flush=True)
    hit = [a for a in arts if TITLE in (a.get("title") or "")]
    if hit:
        print("✓ 已发表列表命中：《%s》 gid=%s" % (hit[0].get("title"), hit[0].get("gid")), flush=True)
        print("HIT=1", flush=True)
    else:
        print("✗ 已发表列表未命中 openra", flush=True)
        for a in arts[:5]:
            print("  ", a.get("title"), flush=True)
        print("HIT=0", flush=True)
    # 草稿箱状态
    try:
        cdp2, t = tt._open(tt.TT_DRAFT, wait=8)
        tt._load_all_drafts(cdp2)
        cards = json.loads(cdp2.eval(tt._DRAFT_ALL_TEXT_JS) or "[]")
        in_draft = any(TITLE in (c if isinstance(c, str) else json.dumps(c, ensure_ascii=False))
                       for c in cards)
        print("草稿箱命中 openra=%s（卡片 %d）" % (in_draft, len(cards)), flush=True)
    except Exception as e:
        print("[warn] 草稿箱核验异常：%s" % str(e)[:80], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
