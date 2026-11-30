#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清掉腾讯云 sleek-design 台账里串号的 draft_id。

问题
----
`sleek-design`（腾讯云，state=draft）记着 `draft_id=338084`，但用 CDP 打开
`/developer/article/write/338084` 读到的是「用 C# 重写红警：读 OpenRA 的 Mod 机制」，
即这条草稿实际属于 `ext-ep-012-openra`（该文已发 remote_id=2785068）。
`rewrite_yun_draft.py` 因此报「目标草稿不在列表里，拒绝改稿」——这层保护是对的。

处置
----
单行 UPDATE 清空 `draft_id`（`db.upsert_post` 清不空字段，必须直接 UPDATE），
note 追加留痕。不动 state / title / published_at。

用法：
    python -X utf8 scripts/_oneoff/fix_tc_sleek_draft_20261130.py          # 干跑
    python -X utf8 scripts/_oneoff/fix_tc_sleek_draft_20261130.py --yes
"""
import argparse
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.path.join(ROOT, "data", "ledger.db")
TMP = os.path.join(ROOT, "tmp")
TS = time.strftime("%Y%m%d-%H%M%S")

CID, PLAT = "sleek-design", "tencentcloud"
TIP = "｜[11-30 对账] draft_id 338084 实为 openra 草稿（打开是《用 C# 重写红警》），已清空待重建"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "select case_id,state,remote_id,draft_id,note from platform_posts "
            "where case_id=? and platform=?", (CID, PLAT)).fetchone()
        if not row:
            raise SystemExit("找不到 %s/%s" % (CID, PLAT))
        print("[db] 现状 %s" % dict(row))
        if not a.yes:
            print("[dry] 将清空 draft_id 并追加 note")
            return 0
        shutil.copy2(DB, os.path.join(TMP, "ledger_backup_tc_sleek_%s.db" % TS))
        note = (row["note"] or "") + ("" if TIP in (row["note"] or "") else TIP)
        cur = conn.execute(
            "update platform_posts set draft_id='', note=? where case_id=? and platform=?",
            (note, CID, PLAT))
        if cur.rowcount != 1:
            raise SystemExit("rowcount=%d" % cur.rowcount)
        conn.commit()
        back = conn.execute(
            "select case_id,state,remote_id,draft_id,note from platform_posts "
            "where case_id=? and platform=?", (CID, PLAT)).fetchone()
        print("[db] 回读 %s" % dict(back))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
