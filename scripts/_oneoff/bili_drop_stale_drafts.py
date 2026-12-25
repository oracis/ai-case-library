#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站草稿箱清理残留/重复草稿（稳定名复用，禁带日期）。

场景：FIFO 最久草稿是「已发表文章的残留旧稿」或「同稿重复草稿」，
直接发会重复投稿。按红线 #21：删前只读清单、删后接口+UI 双回读。

用法：
    python -X utf8 scripts/_oneoff/bili_drop_stale_drafts.py --aids 345679,345680
    python -X utf8 scripts/_oneoff/bili_drop_stale_drafts.py --aids 345679,345680 --yes
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import bilibili_publish as BP      # noqa: E402
import bili_draft_api as api       # noqa: E402
import wechat_publish as wp        # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aids", required=True, help="逗号分隔的 article_id")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    aids = [x.strip() for x in a.aids.split(",") if x.strip()]
    cdp = wp.CDP(BP.PUB_PORT)
    try:
        BP._api_tab(cdp)
        drafts = api.list_drafts(cdp) or []
        by_id = {str(d.get("article_id")): d for d in drafts}
        print("草稿箱共 %d 条" % len(drafts))
        targets = []
        for aid in aids:
            d = by_id.get(aid)
            if not d:
                print("  · aid=%s 不在草稿箱（跳过）" % aid)
                continue
            v = api.view_draft(cdp, aid) or {}
            c = v.get("content") or ""
            print("  → aid=%s《%s》mtime=%s 正文 %d 字"
                  % (aid, (d.get("title") or "")[:50], d.get("mtime"), len(c)))
            targets.append(aid)
        if not targets:
            print("没有要删的草稿")
            return 0
        if not a.yes:
            print("（干跑）加 --yes 才真删")
            return 0
        for aid in targets:
            r = api.delete_draft(cdp, aid)
            print("  删除 aid=%s → %s" % (aid, str(r)[:120]))
            time.sleep(0.6)
        drafts2 = api.list_drafts(cdp) or []
        left = {str(d.get("article_id")) for d in drafts2}
        bad = [x for x in targets if x in left]
        print("删后草稿箱 %d 条；残留=%s" % (len(drafts2), bad or "无"))
        if bad:
            return 1
        # UI 双回读：打开草稿箱页，确认标题不在列表里
        titles = [(by_id[x].get("title") or "")[:14] for x in targets]
        tid = cdp.new_target(BP.BILI_DRAFT_LIST_PAGE)["id"]
        try:
            cdp.connect_target(tid)
            time.sleep(6)
            txt = cdp.eval("(document.body.innerText||'')") or ""
            hit = [t for t in titles if t and t in txt]
            print("UI 回读：页面 %d 字；命中残留标题=%s" % (len(txt), hit or "无"))
            if hit:
                return 1
        finally:
            try:
                cdp.close_target(tid)
            except Exception:
                pass
        return 0
    finally:
        try:
            cdp.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
