# -*- coding: utf-8 -*-
"""单条补账：公众号草稿 100000255 换稿 NetHack 后真发表成功。

只改 divine-widgets 这一行的 wechat 记录（编号不断档），不整本重建、不 upsert。
db 真值 + JSON 镜像 + manifest 单条 patch，三处字段一致。
"""
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from atomicio import write_json  # noqa: E402

DB = os.path.join(ROOT, "data", "ledger.db")
WJ = os.path.join(ROOT, "data", "wechat_published.json")
MJ = os.path.join(ROOT, "data", "publish_manifest.json")
NEW_ID = "2247485077"
TITLE = "游戏厅：NetHack"
NOW = time.strftime("%Y-%m-%d %H:%M:%S")


def main():
    bak = os.path.join(ROOT, "tmp", "ledger_backup_wx_nethack_1203.db")
    shutil.copyfile(DB, bak)
    print("备份", os.path.relpath(bak, ROOT))

    # 1) db：单行 UPDATE，写前状态断言
    con = sqlite3.connect(DB)
    try:
        cur = con.execute(
            "update platform_posts set state='published', remote_id=?, "
            "published_at=?, title=?, note=? "
            "where case_id='divine-widgets' and platform='wechat' "
            "and state='published' and remote_id='100000255'",
            (NEW_ID, NOW, TITLE,
             "｜12-03 换稿：原 divine-widgets 被微信判发表失败（后台标「发表失败」、"
             "公开页拦截），改灌 NetHack 正文/标题，沿用草稿 100000255 不断编号；"
             "新 appmsgid=2247485077，后台「已发表」+ 公开页正文双回读通过"))
        if cur.rowcount != 1:
            con.rollback()
            raise SystemExit("✗ db UPDATE rowcount=%s（期望 1），已回滚" % cur.rowcount)
        con.commit()
        row = con.execute(
            "select case_id,state,remote_id,published_at,title from platform_posts "
            "where case_id='divine-widgets' and platform='wechat'").fetchone()
        print("DB", row)
    finally:
        con.close()

    # 2) 微信镜像：只改这一条记录
    d = json.load(open(WJ, encoding="utf-8"))
    rec = d["divine-widgets"]
    rec.update({
        "title": TITLE,
        "published_at": NOW,
        "published_appmsgid": NEW_ID,
        "send_reason": "已发表列表出现新记录，标题一致（换稿 NetHack）",
        "note": (rec.get("note", "") +
                 "｜12-03 14:41 换稿重发：草稿 100000255 内容换为《%s》，"
                 "新 appmsgid=%s；后台「已发表」+ 带登录态公开页正文回读通过，"
                 "原 divine-widgets 的 2247485076 仍是发表失败记录" % (TITLE, NEW_ID)),
        "verified_at": NOW,
    })
    write_json(WJ, d)
    print("镜像已更新：%s" % json.dumps(rec, ensure_ascii=False)[:300])

    # 3) manifest 单条 patch
    m = json.load(open(MJ, encoding="utf-8"))
    w = m["divine-widgets"]["wechat"]
    w.update({"state": "published", "remote_id": NEW_ID, "title": TITLE,
              "published_at": NOW, "draft_id": "100000255",
              "note": "12-03 换稿 NetHack（沿用草稿 100000255）：双回读通过"})
    write_json(MJ, m)
    print("manifest 已更新：%s" % json.dumps(w, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
