# -*- coding: utf-8 -*-
"""只读诊断：B站二号 mausbot 悬空稿 aid=380628 到底在哪。"""
import os
import sys
import json

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
          "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
import wechat_publish as wp            # noqa: E402
import bili_draft_api as ba            # noqa: E402
import bili_edit_published as bep      # noqa: E402
import bilibili_publish as bp          # noqa: E402

AID = 380628
TITLE = "桌面代理把重复操作做成订阅生意的形态拆解"


def main():
    profile = os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile")
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=9224, profile=profile)
    cdp = wp.CDP(9224)
    ba._bili_tab(cdp)

    print("=== 1. 草稿箱列表 ===")
    drafts = ba.list_drafts(cdp) or []
    print("草稿 %d 条" % len(drafts))
    hit = [d for d in drafts if TITLE in (d.get("title") or "")]
    print("  按标题命中:", [(d.get("article_id"), d.get("title")) for d in hit])
    print("  前5条:", [(d.get("article_id"), (d.get("title") or "")[:20]) for d in drafts[:5]])

    print("=== 2. draft/view(aid=%s) ===" % AID)
    try:
        dv = ba.view_draft(cdp, AID)
        print("  OK:", json.dumps(dv, ensure_ascii=False)[:400])
    except Exception as e:                                  # noqa: BLE001
        print("  失败:", str(e)[:300])

    print("=== 3. article/view(aid=%s) 已发布详情 ===" % AID)
    try:
        av = bep.article_view(cdp, AID)
        print("  OK title=%s dyn_id=%s edit_times=%s" %
              (av.get("title"), av.get("dyn_id_str"), av.get("edit_times")))
    except Exception as e:                                  # noqa: BLE001
        print("  失败:", str(e)[:300])

    print("=== 4. 空间已发表列表按标题 ===")
    arts = ba.list_published_articles(cdp) or []
    print("  共 %d 条" % len(arts))
    hit2 = [a for a in arts if TITLE in (a.get("title") or "")]
    print("  命中:", [(a.get("id"), a.get("title")) for a in hit2])
    print("  前3:", [(a.get("id"), (a.get("title") or "")[:20]) for a in arts[:3]])
    return 0


if __name__ == "__main__":
    sys.exit(main())
