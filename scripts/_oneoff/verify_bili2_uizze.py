#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立回读 B站二号 uizze（2026-12-01）：同一条命令内起 9224 + 拉已发表列表。

判据：空间已发表列表按标题命中（aid 会重分配，不按 aid 判）；本仓 db 有
published 行。匿名 opus 页是 SPA 壳，不作回读源。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)

TITLE = "编码代理也需要看图：一个把设计参考做成工具调用的服务"
MID = 409825959
PORT = 9224


def main():
    os.environ["NO_PROXY"] = "*"
    import bili2_fifo_once as F
    from wechat_publish import CDP
    import bili_draft_api as BA

    ok, why = F.ensure_cdp()
    print("[cdp] %s" % why, flush=True)
    if not ok:
        return 1
    cdp = CDP(PORT)
    tid = cdp.new_target("https://www.bilibili.com/")
    assert cdp.connect_target(tid["id"]), "attach 页面失败"
    import time
    time.sleep(4)
    arts = BA.list_published_articles(cdp, mid=MID, max_page=2)
    print("[回读] 已发表列表 %d 条" % len(arts), flush=True)
    for a in arts[:5]:
        print("   %s %s" % (a.get("id"), (a.get("title") or "")[:48]), flush=True)
    hits = [a for a in arts if TITLE[:12] in (a.get("title") or "")]
    print("[判定] 标题命中 %d 条 %s" % (len(hits), hits[:1]), flush=True)

    import sqlite3
    c = sqlite3.connect(os.path.join(ROOT, "data", "ledger.db"))
    row = c.execute("SELECT state,remote_id,url,published_at FROM platform_posts "
                    "WHERE case_id='uizze' AND platform='bilibili2'").fetchone()
    print("[台账] %s" % (row,), flush=True)
    return 0 if hits and row and row[0] == "published" else 1


if __name__ == "__main__":
    sys.exit(main())
