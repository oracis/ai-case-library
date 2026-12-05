# -*- coding: utf-8 -*-
"""只读诊断：B站二号 cooldock 悬空稿（草稿 380886 → 47030 已失效、列表无命中）。

2026-12-02 mausbot 同型：草稿被发布消费后返回 47030「已失效」，已发表列表
有几分钟延迟，当时 40s 窗口查不到就误判「静默扣稿」，隔一会再看首条就命中、
aid 重分配（380628→54184033）。本脚本只读四路，不做任何写操作。

用法（浏览器须同一条命令内起，DETACHED 会随命令回收）::

    python scripts/_launch_cdp.py --port 9224 --name bili2 \
      && python -X utf8 scripts/_oneoff/diag_bili2_cooldock_20261204.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
          "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)

import wechat_publish as wp            # noqa: E402
import bili_draft_api as ba            # noqa: E402
import bili_edit_published as bep      # noqa: E402

AID = 380886                 # 12-04 早 publish-ai 建的那条草稿
KEY = "cooldock"             # 标题匹配用，大小写不敏感


def _hit(title):
    return KEY in (title or "").lower()


def main():
    profile = os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile")
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=9224, profile=profile)
    cdp = wp.CDP(9224)
    ba._bili_tab(cdp)

    print("=== 1. 草稿箱列表 ===", flush=True)
    drafts = ba.list_drafts(cdp) or []
    print("草稿 %d 条" % len(drafts), flush=True)
    print("  按关键词命中: %s" % [(d.get("article_id"), (d.get("title") or "")[:40])
                                  for d in drafts if _hit(d.get("title"))], flush=True)
    print("  前5条: %s" % [(d.get("article_id"), (d.get("title") or "")[:22])
                           for d in drafts[:5]], flush=True)

    print("=== 2. draft/view(aid=%s) ===" % AID, flush=True)
    try:
        dv = ba.view_draft(cdp, AID)
        print("  OK: %s" % json.dumps(dv, ensure_ascii=False)[:400], flush=True)
    except Exception as e:                                  # noqa: BLE001
        print("  失败: %s" % str(e)[:300], flush=True)

    print("=== 3. article/view(aid=%s) 已发布详情 ===" % AID, flush=True)
    try:
        av = bep.article_view(cdp, AID)
        print("  OK title=%s dyn_id=%s edit_times=%s"
              % (av.get("title"), av.get("dyn_id_str"), av.get("edit_times")), flush=True)
    except Exception as e:                                  # noqa: BLE001
        print("  失败: %s" % str(e)[:300], flush=True)

    print("=== 4. 空间已发表列表 ===", flush=True)
    arts = ba.list_published_articles(cdp) or []
    print("  共 %d 条" % len(arts), flush=True)
    hits = [(a.get("id"), a.get("title")) for a in arts if _hit(a.get("title"))]
    print("  按关键词命中 %d 条: %s" % (len(hits), hits), flush=True)
    print("  前3: %s" % [(a.get("id"), (a.get("title") or "")[:24]) for a in arts[:3]], flush=True)

    if hits:
        aid = hits[0][0]
        print("=== 5. 命中稿正文核验(aid=%s) ===" % aid, flush=True)
        try:
            av = bep.article_view(cdp, aid)
            body = av.get("content") or ""
            print("  标题: %s" % av.get("title"), flush=True)
            print("  正文长度: %d" % len(body), flush=True)
            for w in ("Cooldock", "程序坞", "数据时点"):
                print("  关键词 %-8s: %s" % (w, w in body), flush=True)
        except Exception as e:                              # noqa: BLE001
            print("  失败: %s" % str(e)[:300], flush=True)

    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
