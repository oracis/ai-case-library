#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站 Lancer.app 假失败真发后的补账（2026-12-01）。

背景：`publish_one --platform bilibili --yes` 点发布后 toast「提交成功」，
但脚本 40s 回读窗口内空间列表接口还没刷新 ⇒ 报 failed 且不记账。
独立复核（约 3 分钟后）确认：
  · 空间已发表列表第一条 = id 54164473《Lancer.app：AI 替自由职业者干完接单最烦的那段》
  · 文章详情 API /x/article/view?id=54164473 正文含 Lancer/Upwork（11KB）
  · 草稿 aid=342408 draft/view 返回 code=47030「该草稿已失效」
  · 草稿箱 40→39、无 Lancer 残留
⇒ 真发成功，**绝不重发**，只补三本账 + 档期日志。

只写 4 处：
  ① SQLite platform_posts(lancer-app, bilibili) 单行 UPDATE
  ② data/publish_manifest.json 单条 patch（patch_manifest_one，dirty-only）
  ③ data/bili_published.json 追加一条（atomicio，indent2+尾换行）
  ④ data/publish_kind_log.json 的 records.bilibili 追加一条

用法：脚本（干跑） | --apply | --verify-only <备份目录>
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import db  # noqa: E402
from multiplatform.state import patch_manifest_one  # noqa: E402

CID = "lancer-app"
PLAT = "bilibili"
OLD_AID = "342408"
NEW_ID = "54164473"
TITLE = "Lancer.app：AI 替自由职业者干完接单最烦的那段"
PUB_AT = "2026-12-01 07:44"          # 文章详情 ctime=1796082291 → UTC+8
NOTE = ("｜12-01 假失败真发补账：toast 提交成功但脚本 40s 回读窗口内列表未刷新，"
        "独立复核空间列表 id=54164473 + 详情 API 正文命中 + 草稿 aid=342408 已失效(47030) ⇒ "
        "不重发，补 published")

DB = os.path.join(ROOT, "data", "ledger.db")
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")
BILI = os.path.join(ROOT, "data", "bili_published.json")
KINDLOG = os.path.join(ROOT, "data", "publish_kind_log.json")
BAK_FILES = [DB, MANIFEST, BILI, KINDLOG]


def backup(d):
    os.makedirs(d, exist_ok=True)
    for p in BAK_FILES:
        shutil.copy2(p, os.path.join(d, os.path.basename(p)))
    print("备份 4 本 →", d)


def _manifest_node():
    m = json.load(open(MANIFEST, encoding="utf-8"))
    return dict((m.get(CID) or {}).get(PLAT) or {})


def diff_report(bak):
    print("=== 差异预览 ===")
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    con.row_factory = sqlite3.Row
    r = con.execute("select state,remote_id,draft_id,title,published_at,updated_at,note "
                    "from platform_posts where case_id=? and platform=?", (CID, PLAT)).fetchone()
    con.close()
    print("db before:", dict(r) if r else None)
    print("db after : state=published remote_id=%s draft_id=%s(保留) published_at=%s updated_at=%s"
          % (NEW_ID, OLD_AID, PUB_AT, PUB_AT))

    mn = _manifest_node()
    print("manifest before:", json.dumps(mn, ensure_ascii=False))
    mn2 = dict(mn)
    mn2.update({"state": "published", "remote_id": NEW_ID, "draft_id": OLD_AID,
                "title": TITLE, "published_at": PUB_AT,
                "at": PUB_AT + " 草稿箱→发布（send-draft）"})
    print("manifest after :", json.dumps(mn2, ensure_ascii=False))

    bp = json.load(open(BILI, encoding="utf-8"))
    print("bili_published: %d → %d (+1, id=%s article_id=%s)"
          % (len(bp), len(bp) + 1, CID, NEW_ID))
    kl = json.load(open(KINDLOG, encoding="utf-8"))
    print("kindlog.bilibili: %d → %d (+1, case=%s)"
          % (len(kl["records"][PLAT]), len(kl["records"][PLAT]) + 1, CID))


def apply():
    # ① db 单行 UPDATE：显式列字段，不用 upsert_post（清空字段会被旧值救回）
    con = db.get_conn()
    try:
        cur = con.execute(
            "UPDATE platform_posts SET state='published', remote_id=?, draft_id=?, "
            "title=?, published_at=?, updated_at=?, note=note||? "
            "WHERE case_id=? AND platform=?",
            (NEW_ID, OLD_AID, TITLE, PUB_AT, PUB_AT, NOTE, CID, PLAT))
        if cur.rowcount != 1:
            raise SystemExit("db UPDATE 影响 %d 行（期望 1），中止" % cur.rowcount)
        con.commit()
        r = con.execute("select state,remote_id,draft_id,published_at from platform_posts "
                        "where case_id=? and platform=?", (CID, PLAT)).fetchone()
        print("db after:", dict(r))
    finally:
        db.close_conn()

    # ② manifest 单条 patch
    node = patch_manifest_one(CID, PLAT, {
        "state": "published", "remote_id": NEW_ID, "draft_id": OLD_AID,
        "title": TITLE, "published_at": PUB_AT,
        "at": PUB_AT + " 草稿箱→发布（send-draft）"}, MANIFEST)
    print("manifest patched:", json.dumps(node, ensure_ascii=False))

    # ③ bili_published.json 追加（atomicio，保 indent2+尾换行）
    with atomicio.file_lock(BILI + ".lock", timeout=30.0):
        bp = atomicio.read_json(BILI, default=[])
        if any(x.get("id") == CID for x in bp):
            raise SystemExit("bili_published 已有 %s，中止（防重复补账）" % CID)
        bp.append({"id": CID, "at": PUB_AT, "article_id": NEW_ID, "title": TITLE,
                   "verified_at": PUB_AT, "evidence": "published_reconcile",
                   "note": NOTE})
        atomicio.write_json(BILI, bp, indent=2, trailing_newline=True)
    print("bili_published +1 →", len(bp))

    # ④ 档期日志追加
    with atomicio.file_lock(KINDLOG + ".lock", timeout=30.0):
        kl = atomicio.read_json(KINDLOG, default={})
        rows = kl.setdefault("records", {}).setdefault(PLAT, [])
        if any(r.get("case_id") == CID and str(r.get("at", ""))[:10] == PUB_AT[:10]
               for r in rows):
            raise SystemExit("kindlog 今日已有 %s，中止" % CID)
        rows.append({"at": PUB_AT, "case_id": CID, "kind": "ai",
                     "note": "send-draft FIFO 最久草稿（假失败真发补账）"})
        atomicio.write_json(KINDLOG, kl, indent=1)
    print("kindlog.bilibili +1 →", len(rows))


def verify(bak):
    print("=== 独立回读 ===")
    # db
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    con.row_factory = sqlite3.Row
    r = dict(con.execute("select state,remote_id,draft_id,title,published_at,updated_at "
                         "from platform_posts where case_id=? and platform=?",
                         (CID, PLAT)).fetchone())
    con.close()
    print("db:", json.dumps(r, ensure_ascii=False))
    assert r["state"] == "published" and r["remote_id"] == NEW_ID \
        and r["published_at"] == PUB_AT and r["draft_id"] == OLD_AID

    # manifest
    mn = _manifest_node()
    print("manifest:", json.dumps(mn, ensure_ascii=False))
    assert mn["state"] == "published" and mn["remote_id"] == NEW_ID \
        and mn["draft_id"] == OLD_AID and mn["published_at"] == PUB_AT

    # bili_published：与备份比，只多一条，其余全等
    old = json.load(open(os.path.join(bak, "bili_published.json"), encoding="utf-8"))
    new = json.load(open(BILI, encoding="utf-8"))
    assert len(new) == len(old) + 1 and new[:-1] == old
    hit = [x for x in new if x["id"] == CID]
    assert len(hit) == 1 and hit[0]["article_id"] == NEW_ID
    print("bili_published: %d → %d, 尾条 %s" % (len(old), len(new), json.dumps(hit[0], ensure_ascii=False)[:180]))

    # kindlog：与备份比，只多一条，其余 platform 全等
    oldk = json.load(open(os.path.join(bak, "publish_kind_log.json"), encoding="utf-8"))
    newk = json.load(open(KINDLOG, encoding="utf-8"))
    assert len(newk["records"][PLAT]) == len(oldk["records"][PLAT]) + 1
    assert newk["records"][PLAT][:-1] == oldk["records"][PLAT]
    # 基线取自 git HEAD：xhs 的 demopolish(12-01) 是本次会话**小红书正式发布**
    # 写的，不是本补账脚本动的 ⇒ 单独排除并断言其差异恰好那一条。
    xh_diff = [r for r in newk["records"].get("xhs", [])
               if r not in oldk["records"].get("xhs", [])]
    assert len(xh_diff) == 1 and xh_diff[0].get("case_id") == "demopolish" \
        and str(xh_diff[0].get("at", "")).startswith("2026-12-01"), xh_diff
    for p in oldk["records"]:
        if p not in (PLAT, "xhs"):
            assert newk["records"][p] == oldk["records"][p], p
    print("kindlog: bilibili %d → %d；xhs 另有本次正式发布的 demopolish 1 条（非本脚本）；"
          "其余 platform 全等"
          % (len(oldk["records"][PLAT]), len(newk["records"][PLAT])))

    # 格式
    raw = open(BILI, "rb").read()
    assert raw.count(b"\r\n") == 0 and raw.endswith(b"\n")
    print("bili_published 格式: LF + 尾换行, %d B" % len(raw))
    print("VERIFY=PASS")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify-only")
    ap.add_argument("--backup", default=os.path.join(ROOT, "tmp", "bili_lancer_backfill_20261201"))
    args = ap.parse_args()
    if args.verify_only:
        verify(args.verify_only)
        return
    if args.apply:
        backup(args.backup)
        diff_report(None)
        apply()
        return
    diff_report(None)
    print("（干跑，未写盘；--apply 真写）")


if __name__ == "__main__":
    main()
