#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补 B站 lancer-app 公开页 URL 到 db + manifest（2026-12-01）。

背景：12-01 假失败真发补账时只写了 state=published / remote_id=54164473 / published_at，
但 url 两处都留空 ⇒ 台账看起来仍像「待公开」。平台侧已双路确认公开：
  ① 空间公开列表 /x/space/article?mid=...&pn=1&ps=1 首条 = id 54164473；
  ② 创作中心「已通过 51」卡片 is-success 时间戳 2026-12-01 07:44，「进行中」tab 空；
  ③ 公开页 https://www.bilibili.com/read/cv54164473/ HTTP 200 + 标题/正文命中 + 发布时间 07:41。

只改 2 个叶子字段：
  db.platform_posts (lancer-app, bilibili).url  '' → https://www.bilibili.com/read/cv54164473
  manifest[lancer-app][bilibili].url            '' → 同上
  manifest[lancer-app][bilibili].note           旧草稿 note → 追加公开页回读确认

⛔ db 用单行 UPDATE（不能走 upsert_post，否则空字段会被旧值救回）；
⛔ manifest 用 patch_manifest_one（dirty-only，不整本重刷）。

用法：
  python scripts/_oneoff/backfill_bili_lancer_public_url_20261201.py            # 干跑
  python scripts/_oneoff/backfill_bili_lancer_public_url_20261201.py --apply
  python scripts/_oneoff/backfill_bili_lancer_public_url_20261201.py --verify-only <backup_dir>
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
from multiplatform import state as S  # noqa: E402

DB = os.path.join(ROOT, "data", "ledger.db")
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")
CID, PLAT = "lancer-app", "bilibili"
URL = "https://www.bilibili.com/read/cv54164473"
OLD_NOTE = "｜草稿同步(2026-10-15 21:39): title 认领 aid=342408"
NEW_NOTE = (
    "｜草稿同步(2026-10-15 21:39): title 认领 aid=342408"
    "｜12-01 公开列表确认：空间公开列表 /x/space/article 首条 id=54164473 + "
    "创作中心「已通过」卡片 is-success 时点 07:44（进行中 tab 空）+ "
    "公开页 read/cv54164473 HTTP 200 标题/正文命中+发布时间 07:41，草稿 aid=342408 已失效(47030) ⇒ "
    "补公开页 url；非待公开"
)


def db_row(con):
    return con.execute(
        "select id,case_id,platform,state,remote_id,url,draft_id,published_at,note "
        "from platform_posts where case_id=? and platform=?", (CID, PLAT)
    ).fetchone()


def manifest_row():
    d = S.load_manifest_json(MANIFEST)
    return (d.get(CID) or {}).get(PLAT) or {}


def diff_report():
    con = sqlite3.connect("file:%s?mode=ro" % DB.replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    r = db_row(con)
    con.close()
    m = manifest_row()
    assert r and r["state"] == "published" and r["remote_id"] == "54164473", dict(r) if r else None
    assert m.get("state") == "published" and m.get("remote_id") == "54164473", m
    print("=== DRY RUN ===")
    print("db.url      %r -> %r" % (r["url"], URL))
    print("mf.url      %r -> %r" % (m.get("url", ""), URL))
    print("mf.note     %r -> %r" % (m.get("note", ""), NEW_NOTE[:80] + "..."))
    assert r["url"] in ("", None) and m.get("url", "") in ("", None), "url 非空，拒绝覆盖"
    assert m.get("note", "") == OLD_NOTE, "manifest note 非预期旧值，拒绝改"


def backup(dest):
    os.makedirs(dest, exist_ok=True)
    shutil.copy2(DB, os.path.join(dest, "ledger.db"))
    shutil.copy2(MANIFEST, os.path.join(dest, "publish_manifest.json"))
    print("backup ->", dest)


def apply():
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute(
        "update platform_posts set url=? where case_id=? and platform=? and state='published' and remote_id='54164473'",
        (URL, CID, PLAT),
    )
    assert cur.rowcount == 1, "db UPDATE 影响 %d 行，预期 1" % cur.rowcount
    con.commit()
    con.close()
    S.patch_manifest_one(CID, PLAT, {"url": URL, "note": NEW_NOTE}, path=MANIFEST)
    print("applied: db 1 行 + manifest 单条 patch")


def verify(dest):
    # db：与备份逐字段比，只允许 url 变
    bcon = sqlite3.connect("file:%s?mode=ro" % os.path.join(dest, "ledger.db").replace("\\", "/"), uri=True)
    bcon.row_factory = sqlite3.Row
    old = dict(db_row(bcon))
    bcon.close()
    con = sqlite3.connect("file:%s?mode=ro" % DB.replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    new = dict(db_row(con))
    con.close()
    changed = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
    assert changed == ["url"], "db changed=%s" % changed
    assert new["url"] == URL, new["url"]
    print("db: 仅 url 变化 ->", new["url"])

    # manifest：与备份逐字段比，只允许 url/note 变
    oldm = json.load(open(os.path.join(dest, "publish_manifest.json"), encoding="utf-8"))[CID][PLAT]
    newm = manifest_row()
    changedm = sorted(k for k in set(oldm) | set(newm) if oldm.get(k) != newm.get(k))
    assert changedm == ["note", "url"], "manifest changed=%s" % changedm
    assert newm["url"] == URL and newm["note"] == NEW_NOTE
    print("manifest: 仅 note/url 变化, state=%s remote_id=%s" % (newm["state"], newm["remote_id"]))

    # 格式保真
    fmt = S.load_manifest_json(MANIFEST)
    assert fmt[CID][PLAT]["url"] == URL
    raw = open(MANIFEST, "rb").read()
    assert b"\r\n" not in raw, "manifest 不该有 CRLF"
    print("manifest format: LF ok, bytes", len(raw))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify-only")
    args = ap.parse_args()
    if args.verify_only:
        verify(args.verify_only)
        return
    diff_report()
    if args.apply:
        backup(os.path.join(ROOT, "tmp", "bili_lancer_url_20261201"))
        apply()
    else:
        print("（干跑，未写盘；加 --apply 执行）")


if __name__ == "__main__":
    main()
