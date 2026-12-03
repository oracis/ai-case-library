#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读复核小红书已发表列表：标题命中 + 草稿箱已移出。

判据（references/verification.md）：
  ① 创作中心 note-manager「已发布」列表里按标题片段命中
  ② xhs_published.json 有该 case 且 at 是今天
  ③ 草稿箱里不再有这条（send-draft 会移出）

只读：只开浏览器读页面，不点任何按钮、不写任何台账。
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import wechat_publish as wp              # noqa: E402  CDP re-export
import chrome_cdp_launch as L            # noqa: E402  profile 常量
import xhs_publish as X                  # noqa: E402  NOTE_MANAGER_URL / norm_title

TITLE_KEY = "fastwrite.io"
CASE = "fastwrite-io"
TODAY = "2026-12-03"


def main():
    # 起浏览器 + 读列表在同一前台命令树内完成
    try:
        wp._autostart_chrome_if_needed(X.PUB_PORT, profile=L.PLAT_PROFILE)
    except SystemExit as e:
        raise SystemExit("[err] 起 9223 失败：%s" % e)
    if not X._port_up(X.PUB_PORT):
        raise SystemExit("[err] 9223 未在线")

    cdp = wp.CDP(X.PUB_PORT)
    tid = cdp.new_target(X.NOTE_MANAGER_URL)["id"]
    sub = wp.CDP(X.PUB_PORT)
    if not sub.connect_target(tid):
        raise SystemExit("[err] 连不上 note-manager 页")

    hit = False
    sample = ""
    for _ in range(25):                       # 最多 50 秒
        time.sleep(2)
        try:
            txt = sub.eval("document.body.innerText", refresh_context=True) or ""
        except Exception:
            continue
        sample = txt[:400].replace("\n", " | ")
        if X.norm_title(TITLE_KEY) in X.norm_title(txt):
            hit = True
            break
    # ③ 平台真实草稿箱：fetch_drafts() 内部自己 _draft_cdp() 新标签页，
    #    不能复用已导航到 note-manager 的 sub（抽屉入口找不到）。
    try:
        drafts_remote = X.fetch_drafts()
        draft_hit = [d for d in drafts_remote
                     if X.norm_title(TITLE_KEY) in X.norm_title(d.get("title", ""))]
        draft_count = len(drafts_remote)
    except Exception as e:
        draft_hit, draft_count = None, -1
        print("DRAFTBOX_READ_ERR=%s" % e)
    try:
        op = __import__("urllib.request", fromlist=["urlopen"])
        op.urlopen("http://127.0.0.1:%d/json/close/%s" % (X.PUB_PORT, tid), timeout=2)
    except Exception:
        pass

    # 台账（只读文件）
    pub = json.load(open(os.path.join(ROOT, "data/xhs_published.json"), encoding="utf-8"))
    pub_hit = [x for x in pub if str(x.get("id", "")).lower() == CASE]
    pub_today = bool(pub_hit and str(pub_hit[0].get("at", "")).startswith(TODAY))
    # ⚠ data/xhs_drafts.json 的 at 是草稿同步时间、发后不会自动清，不可当判据

    print("CREATOR_LIST_HIT=%s" % hit)
    print("SAMPLE=%s" % sample[:200])
    print("PUBLISHED_LEDGER=%s" % json.dumps(pub_hit, ensure_ascii=False))
    print("PUBLISHED_TODAY=%s" % pub_today)
    print("REMOTE_DRAFTBOX_COUNT=%s" % draft_count)
    print("REMOTE_DRAFTBOX_RESIDUE=%s" % (len(draft_hit) if draft_hit is not None else "READ_ERR"))
    ok = hit and pub_today and draft_hit == []
    print("VERDICT=%s" % ("PASS" if ok else "FAIL"))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
