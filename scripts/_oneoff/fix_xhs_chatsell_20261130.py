#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补账：小红书 2026-11-30 FIFO 发出 chatsell-co（脚本未对上 case id）。

背景
----
`publish_one --platform xhs --yes` 走 FIFO send-draft，发出「Chatsell：网店 AI 导购」
并回读命中已发布列表，但 `detect_case_id()` 没把草稿标题对回 case_id ⇒ 未记账。
平台侧证据（`tmp/xhs_remote_backfill_evidence.json`，source=live:user/posted?tab=0）：
note_id=6b0cd7b6000000001802af6b，time=2026-11-30 09:56，title=Chatsell：网店 AI 导购。

做法（与 11-29 roster-for-slack 同口径）
--------------------------------------
* SQLite `platform_posts` 单行 UPDATE（rowcount 必须 1），⛔ 不走 Manifest.save()；
* 镜像 `data/xhs_published.json` 追加一条（indent=2、LF、保持原尾换行状态）；
* 先备份 db 与镜像到 tmp/，回读校验条数与条目。

用法：
    python -X utf8 scripts/_oneoff/fix_xhs_chatsell_20261130.py          # 干跑
    python -X utf8 scripts/_oneoff/fix_xhs_chatsell_20261130.py --yes    # 真写
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DB = os.path.join(ROOT, "data", "ledger.db")
MIRROR = os.path.join(ROOT, "data", "xhs_published.json")
TMP = os.path.join(ROOT, "tmp")
TS = time.strftime("%Y%m%d-%H%M%S")

CID = "chatsell-co"
PLAT = "xhs"
NOTE_ID = "6b0cd7b6000000001802af6b"
PLAT_TIME = "2026-11-30 09:56"
PLAT_TITLE = "Chatsell：网店 AI 导购"
NOTE = ("2026-11-30 09:56 publish_one FIFO 发出；回读命中已发布列表首条，"
        "note_id 来自 user/posted 接口回读（脚本未对上 case id，手工补账）")

NEW_ENTRY = {
    "id": CID,
    "at": PLAT_TIME,
    "note_id": NOTE_ID,
    "title": PLAT_TITLE,
    "note": NOTE,
}


def insert_mirror(dry=True):
    raw = open(MIRROR, "rb").read()
    trailing_nl = raw.endswith(b"\n")
    data = json.loads(raw.decode("utf-8"))
    if any(e.get("id") == CID for e in data):
        print("[mirror] 已存在 %s，跳过" % CID)
        return len(data), False
    data.append(NEW_ENTRY)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if trailing_nl:
        text += "\n"
    if dry:
        print("[mirror][dry] %d -> %d 条；尾换行=%s" % (len(data) - 1, len(data), trailing_nl))
        return len(data), True
    shutil.copy2(MIRROR, os.path.join(TMP, "xhs_published_backup_%s.json" % TS))
    with open(MIRROR, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print("[mirror] 写入 %d 条（尾换行=%s）" % (len(data), trailing_nl))
    return len(data), True


def update_db(dry=True):
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "select case_id,state,remote_id,published_at,title from platform_posts "
            "where case_id=? and platform=?", (CID, PLAT)).fetchone()
        if not row:
            raise SystemExit("找不到 %s/%s 行" % (CID, PLAT))
        print("[db] 现状 %s" % dict(row))
        if dry:
            print("[db][dry] 将置 state=published remote_id=%s published_at=%s" % (NOTE_ID, PLAT_TIME))
            return
        shutil.copy2(DB, os.path.join(TMP, "ledger_backup_xhsfix_%s.db" % TS))
        cur = conn.execute(
            "update platform_posts set state='published', remote_id=?, published_at=?, "
            "title=?, note=? where case_id=? and platform=? and state!='published'",
            (NOTE_ID, PLAT_TIME, PLAT_TITLE, NOTE, CID, PLAT))
        if cur.rowcount != 1:
            raise SystemExit("rowcount=%d，拒绝继续（先人工核账）" % cur.rowcount)
        conn.commit()
        back = conn.execute(
            "select case_id,state,remote_id,published_at,title,note from platform_posts "
            "where case_id=? and platform=?", (CID, PLAT)).fetchone()
        print("[db] 回读 %s" % dict(back))
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args()
    dry = not args.yes
    print("=== 补账 chatsell-co / xhs  dry=%s ===" % dry)
    update_db(dry)
    n, changed = insert_mirror(dry)
    if not dry and changed:
        data = json.load(open(MIRROR, encoding="utf-8"))
        print("[verify] 镜像 %d 条；末条=%s" % (len(data), json.dumps(data[-1], ensure_ascii=False)[:160]))
        raw = open(MIRROR, "rb").read()
        print("[verify] CRLF=%s 尾换行=%s" % (b"\r\n" in raw, raw.endswith(b"\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
