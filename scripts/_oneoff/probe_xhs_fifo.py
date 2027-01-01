# -*- coding: utf-8 -*-
"""只读探针：小红书 send-draft 实际会挑哪篇（fetch_drafts + pick_draft），不打开编辑器、不发布、不刷 saved。"""
import os
import sys
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import xhs_publish as xp
import wechat_publish as wp
import chrome_cdp_launch as cl

def main():
    for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"):
        os.environ.pop(k, None)
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(xp.PUB_PORT, profile=cl.PLAT_PROFILE)
    sub = xp._draft_cdp()
    drafts = xp.fetch_drafts(sub)
    print("草稿箱图文草稿 %d 条" % len(drafts))
    d, why = xp.pick_draft(drafts)
    if not d:
        print("挑稿：无（%s）" % why)
        return 1
    print("PICK=%s | saved=%s | %s" % (why, d.get("saved"), d.get("title")))
    return 0

if __name__ == "__main__":
    sys.exit(main())
