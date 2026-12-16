#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回填 remote_id 请用 scripts/backfill_remote_id.py

回填 vectosolve 小红书远端 ID + 合并重复登记（2026-12-15，用户明确同意）。

背景
----
定时体检（tmp/health_20261215.json）报两项新增：
  · DUP   vectosolve 同一 case 同时挂在草稿账与已发布账
  · NO_ID 已发布却没存远端 ID
根因：`xhs_publish.mark_published()` 把 remote_id 写死成 ""，发布只记了 case id。

证据（线上只读回读，2026-12-15）
--------------------------------
  note_id = 6b2093b4000000000c00f93a
  标题「VectoSolve：位图转 SVG」线上已发布列表**唯一命中 1 条**
  线上 time = 镜像 at = SQLite published_at = 2026-12-15 09:11（三方逐字一致）
  note_id 未被 platform_posts 任何行占用。

改动范围（严格只碰 vectosolve，其余零漂移）
--------------------------------------------
  1) 草稿账 data/xhs_drafts.json：摘掉 vectosolve 那条 10-15 旧草稿（已发布优先）
  2) 已发布镜像 data/xhs_published.json：vectosolve 补 note_id / title / evidence / note
  3) SQLite platform_posts id=4890：单条 UPDATE **只写 remote_id**
     （红线 #26：审计说明不写 platform_posts.note —— note 原样保留）

备份 → 写盘 → 逐字段零漂移回读 → 复跑只读体检。缺省干跑，--yes 才写。
"""
import io
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import db as DB  # noqa: E402

CASE = "vectosolve"
NID = "6b2093b4000000000c00f93a"
TITLE = "VectoSolve：位图转 SVG"
AT = "2026-12-15 09:11"
DB_ID = 4890
EVIDENCE = "online_readback_20261215"

PUB = os.path.join(ROOT, "data", "xhs_published.json")
DRAFT = os.path.join(ROOT, "data", "xhs_drafts.json")
DB_PATH = os.path.join(ROOT, "data", "ledger.db")

STAMP = time.strftime("%Y%m%d-%H%M%S")
BACKUP = os.path.join(ROOT, "tmp")
PUB_BAK = os.path.join(BACKUP, "xhs_published_vectosolve_bak_%s.json" % STAMP)
DRAFT_BAK = os.path.join(BACKUP, "xhs_drafts_vectosolve_bak_%s.json" % STAMP)
DB_BAK = os.path.join(BACKUP, "ledger_vectosolve_bak_%s.db" % STAMP)
EVID_BAK = os.path.join(BACKUP, "xhs_vectosolve_backfill_evidence_%s.json" % STAMP)


def jload(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def jdump_atomic(p, obj):
    """保持项目字节口径：LF、无尾换行、indent=2、写锁。"""
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    with atomicio.file_lock(p + ".lock"):
        atomicio.write_text(p, text)


def db_rows():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute(
            "select * from platform_posts order by id")]
    finally:
        c.close()


def main():
    apply = "--yes" in sys.argv

    pub = jload(PUB)
    drafts = jload(DRAFT)
    rows = db_rows()
    rows_before = {r["id"]: dict(r) for r in rows}

    # ---- 前置校验（任一不过直接停）----
    row = next((r for r in rows if r["id"] == DB_ID), None)
    assert row and row["case_id"] == CASE and row["platform"] == "xhs", "db 目标行不符"
    assert row["state"] == "published", "db 目标行非 published"
    assert not (row.get("remote_id") or "").strip(), "db 目标行已有 remote_id"
    assert row["published_at"] == AT, "db published_at 与线上时间不一致"
    assert row["title"] == TITLE, "db 标题与线上不一致"
    assert not any((r.get("remote_id") or "") == NID for r in rows), "note_id 已被占用"

    pub_hits = [r for r in pub if r.get("id") == CASE]
    assert len(pub_hits) == 1, "镜像 vectosolve 不唯一"
    assert pub_hits[0].get("at") == AT, "镜像 at 与线上不一致"
    assert not pub_hits[0].get("note_id"), "镜像已有 note_id"

    draft_hits = [r for r in drafts if r.get("id") == CASE]
    assert len(draft_hits) == 1, "草稿账 vectosolve 不唯一（预期 1 条待摘）"

    # ---- 构造新态 ----
    pub_new = []
    for r in pub:
        item = dict(r)
        if item.get("id") == CASE:
            item["note_id"] = NID
            item["title"] = TITLE
            item["evidence"] = EVIDENCE
            item["note"] = (
                "线上已发布列表唯一命中回填（noteId 与标题/时点三方一致；"
                "SQLite 只写 remote_id，published_at 快照 %s 不动）" % AT)
        pub_new.append(item)

    drafts_new = [r for r in drafts if r.get("id") != CASE]

    print("镜像 xhs_published.json : %d 条（vectosolve 补 note_id/title/evidence/note）" % len(pub_new))
    print("草稿 xhs_drafts.json    : %d → %d（摘掉 vectosolve）" % (len(drafts), len(drafts_new)))
    print("SQLite id=%d             : remote_id '' → %s（其余字段不动）" % (DB_ID, NID))

    # 镜像字段补齐前后，非目标条目必须逐字不变
    by_id_pub = {r.get("id"): r for r in pub}
    by_id_pub_new = {r.get("id"): r for r in pub_new}
    assert set(by_id_pub) == set(by_id_pub_new), "镜像 id 集合漂移"
    for cid, old in by_id_pub.items():
        if cid == CASE:
            continue
        assert old == by_id_pub_new[cid], "镜像非目标条目被改动：%s" % cid
    assert [r.get("id") for r in drafts if r.get("id") != CASE] == [
        r.get("id") for r in drafts_new], "草稿账顺序/内容漂移"

    if not apply:
        print("（干跑）确认无误后加 --yes 写盘")
        return 0

    # ---- 备份（db 走在线一致性备份）----
    for src, dst in ((PUB, PUB_BAK), (DRAFT, DRAFT_BAK)):
        shutil.copy2(src, dst)
    src_c = sqlite3.connect(DB_PATH)
    dst_c = sqlite3.connect(DB_BAK)
    try:
        src_c.backup(dst_c)
    finally:
        dst_c.close()
        src_c.close()
    with io.open(EVID_BAK, "w", encoding="utf-8", newline="") as f:
        json.dump({"case_id": CASE, "note_id": NID, "title": TITLE, "time": AT,
                   "source": "live:user/posted?tab=0 readback 2026-12-15 (unique hit=1)",
                   "at": time.strftime("%Y-%m-%d %H:%M")}, f,
                  ensure_ascii=False, indent=2)
    print("[备份] %s | %s | %s" % (
        os.path.relpath(PUB_BAK, ROOT), os.path.relpath(DRAFT_BAK, ROOT),
        os.path.relpath(DB_BAK, ROOT)))

    # ---- 写盘 ----
    jdump_atomic(PUB, pub_new)
    jdump_atomic(DRAFT, drafts_new)

    conn = DB.get_conn()
    cur = conn.cursor()
    cur.execute(
        "update platform_posts set remote_id=? where id=? and case_id=? "
        "and platform='xhs' and state='published' "
        "and (remote_id is null or remote_id='')",
        (NID, DB_ID, CASE))
    if cur.rowcount != 1:
        conn.rollback()
        raise RuntimeError("db 单条 UPDATE rowcount=%d（预期 1），已回滚" % cur.rowcount)
    conn.commit()

    # ---- 回读验证（零漂移）----
    back_pub = jload(PUB)
    back_draft = jload(DRAFT)
    back_rows = {r["id"]: r for r in db_rows()}

    bp = next(r for r in back_pub if r.get("id") == CASE)
    checks = {}
    checks["mirror_note_id"] = bp.get("note_id") == NID
    checks["mirror_title"] = bp.get("title") == TITLE
    checks["mirror_evidence"] = bp.get("evidence") == EVIDENCE
    checks["draft_vectosolve_removed"] = not any(
        r.get("id") == CASE for r in back_draft)
    bdb = back_rows[DB_ID]
    checks["db_remote_id"] = bdb.get("remote_id") == NID
    checks["db_note_untouched"] = bdb.get("note") == rows_before[DB_ID].get("note")
    # 其它行零漂移
    drift = []
    for rid, old in rows_before.items():
        new = back_rows.get(rid)
        if not new:
            drift.append("%d 消失" % rid)
            continue
        for k, v in old.items():
            if rid == DB_ID and k == "remote_id":
                continue
            if new.get(k) != v:
                drift.append("%d.%s" % (rid, k))
    checks["db_other_rows_untouched"] = not drift
    checks["pub_total_same"] = len(back_pub) == len(pub)
    checks["draft_total_minus_one"] = len(back_draft) == len(drafts) - 1
    # 字节口径
    for p in (PUB, DRAFT):
        b = io.open(p, "rb").read()
        checks["lf_%s" % os.path.basename(p)] = b"\r\n" not in b
        checks["no_trailing_nl_%s" % os.path.basename(p)] = not b.endswith(b"\n")

    for k, v in checks.items():
        print("  %-34s %s" % (k, "OK" if v else "FAIL"))
    if drift:
        print("  db drift:", drift)
    ok = all(checks.values())
    print("[结果] %s" % ("全部复核通过" if ok else "有 FAIL，需排查（备份可回滚）"))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
