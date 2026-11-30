#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清掉 `platform_posts(platform='wechat')` 里 `note='file='` 的垃圾值。

背景（2026-11-30 排查「manifest 整本重刷」时连带发现）
------------------------------------------------------
`wechat_publish.save_published()` 借 `note` 存产物路径：
    "note": "file=" + (rec.get("file") or "")
`rec["file"]` 为空时拼出**字面量 `"file="`**，实测 74 条记录中招。
而 `Manifest.load()` 把 `db.note` 当 `rec["error"]` 投影、`save()` 整本写回
⇒ manifest JSON 里凭空多出 `"error": "file="`（947 行 diff 里最脏的那一类）。

本脚本只做一件事：把 `note='file='` 清成空串。
  · 不动 `note='file=xxx'`（真的有路径，是信息不是垃圾）；
  · 不动 state / remote_id / published_at；
  · 改前备份 `data/ledger.db` 到 `tmp/`，改后回读计数。

用法：
    python -X utf8 scripts/_oneoff/clean_wechat_file_notes_20261130.py        # 干跑
    python -X utf8 scripts/_oneoff/clean_wechat_file_notes_20261130.py --yes  # 写盘
"""
import argparse
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db  # noqa: E402

DB_PATH = os.path.join(ROOT, "data", "ledger.db")
BAD = "file="


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="真写（默认干跑）")
    a = ap.parse_args()

    conn = db.get_conn()
    try:
        rows = conn.execute(
            "SELECT case_id, state FROM platform_posts "
            "WHERE platform='wechat' AND note=?", (BAD,)).fetchall()
        print("命中 note='file=' 的记录：%d 条" % len(rows))
        for r in rows[:8]:
            print("   %-40s %s" % (r["case_id"], r["state"]))
        if len(rows) > 8:
            print("   … 其余 %d 条" % (len(rows) - 8))

        # 对照：真的有路径的必须在，且一条都不能被误伤
        keep = conn.execute(
            "SELECT COUNT(*) FROM platform_posts "
            "WHERE platform='wechat' AND note LIKE 'file=%' AND note<>?",
            (BAD,)).fetchone()[0]
        print("对照 note='file=<路径>'：%d 条（必须保持不变）" % keep)

        if not rows:
            print("无需清理。")
            return 0

        if not a.yes:
            print("\n（干跑）加 --yes 写盘")
            return 0

        bak_dir = os.path.join(ROOT, "tmp")
        os.makedirs(bak_dir, exist_ok=True)
        bak = os.path.join(bak_dir, "ledger_pre_clean_file_notes_%s.db"
                           % time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(DB_PATH, bak)
        print("备份：%s" % bak)

        cur = conn.execute(
            "UPDATE platform_posts SET note='' "
            "WHERE platform='wechat' AND note=?", (BAD,))
        conn.commit()
        print("UPDATE 影响行数：%d" % cur.rowcount)

        left = conn.execute(
            "SELECT COUNT(*) FROM platform_posts "
            "WHERE platform='wechat' AND note=?", (BAD,)).fetchone()[0]
        keep2 = conn.execute(
            "SELECT COUNT(*) FROM platform_posts "
            "WHERE platform='wechat' AND note LIKE 'file=%' AND note<>?",
            (BAD,)).fetchone()[0]
        print("回读：残留 %d 条（应为 0）；file=<路径> 仍有 %d 条（应为 %d）"
              % (left, keep2, keep))
        return 0 if left == 0 and keep2 == keep else 1
    finally:
        db.close_conn()


if __name__ == "__main__":
    sys.exit(main())
