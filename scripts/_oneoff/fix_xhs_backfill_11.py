#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回填 remote_id 请用 scripts/backfill_remote_id.py

小红书 11 条 BACKFILL 回填（2026-12-16，用户明确同意）。

判据（每条必须全过，否则整批 abort）
--------------------------------------
线上只读列表 tmp/xhs_live_20261216.json（69 条）逐条比对，11 条全部满足：
  · 产品名锚点：线上标题以锚点开头（大小写不敏感），或台账 title 与线上标题逐字全等；
  · 时间吻合：线上 time 与台账 at 相差 <= 10 分钟（platform time vs 快照时间）；
  · 线上唯一：该 note_id 在 69 条里唯一，且锚点/全等标题只命中 1 条；
  · 无串号：11 个 note_id 互不重复；未被 platform_posts 任何其它行占用；
  · db 已有值必须与线上 note_id 逐字相等（vid-ai / 1lookup）—— 这类只补镜像，db 不动。

改动范围（严格）
----------------
  · SQLite：只 UPDATE 9 条 db.remote_id 为空的行，SET remote_id 一个字段；
            vid-ai / 1lookup 的 db 已有正确值，完全不动。
  · 镜像 data/xhs_published.json：11 条补 note_id / title / evidence / note / url；
            其余条目逐字不变，总数不变。
  · 红线：db 的 title / published_at / note / state / verified_at 一律不动（#26/#10/#25）；
            url 用线上公开页链接（小红书 note 页），但若证据文件无 url 则留空不编。

备份 → 干跑 → --yes 落盘 → 逐字段零漂移复核。缺省干跑。
"""
import io
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import db as DB  # noqa: E402

EVIDENCE = os.path.join(ROOT, "tmp", "xhs_live_20261216.json")
PUB = os.path.join(ROOT, "data", "xhs_published.json")
DB_PATH = os.path.join(ROOT, "data", "ledger.db")
STAMP = time.strftime("%Y%m%d-%H%M%S")
PUB_BAK = os.path.join(ROOT, "tmp", "xhs_published_backfill11_bak_%s.json" % STAMP)
DB_BAK = os.path.join(ROOT, "tmp", "ledger_backfill11_bak_%s.db" % STAMP)
EVID = "online_readback_20261216"

# cid -> (db_row_id, note_id, 锚点或None, 台账title期望或None, 线上time期望, 线上标题期望)
# 锚点：线上标题须以此开头（lower）；title 期望：台账 title 与线上标题逐字全等时用
PLAN = {
    "viktor":            (4902, "6b1a2a3f000000002501d816", "viktor",      None,                          "2026-12-10 12:27", "Viktor：住在群聊里的 AI"),
    "vid-ai":            (4898, "6b16c5ac000000002903fd12", "vid.ai",      None,                          "2026-12-07 22:41", "Vid.AI：AI短视频一键制作"),
    "genius-ai":         (4703, "6b17f50c000000002901161c", "genius ai",   None,                          "2026-12-08 20:16", "Genius AI：美发店预约收银后台"),
    "1lookup":           (4567, "6b120c4d000000001203db81", "1lookup",     None,                          "2026-12-04 08:41", "1Lookup：一个 API 查电话邮箱"),
    "stan":              (4851, "6b18dd90000000000202ce6f", "stan",        None,                          "2026-12-09 12:48", "Stan：帮创作者靠粉丝赚钱"),
    "magicslides-app":   (4749, "6b14c7f9000000000f02b053", "magicslides", None,                          "2026-12-06 10:27", "MagicSlides：主题自动做PPT"),
    "le19emetrou":       (4741, "6b138868000000001b02acc7", "le19emetrou", None,                          "2026-12-05 11:43", "le19emetrou：高尔夫开瓶器"),
    "demopolish":        (4667, "6b0e0746000000002100c838", "demopolish",  None,                          "2026-12-01 07:31", "DemoPolish：60秒生成演示视频"),
    "ext-ep-005-supertux": (8281, "6b1f498c000000001203906c", "supertux",  "SuperTux：开源跳跃游戏的关卡设计", "2026-12-14 09:42", "SuperTux：开源跳跃游戏的关卡设计"),
    "ext-ep-004-quake":  (8261, "6b1b8bf5000000000202e7b9", "quake",       None,                          "2026-12-11 13:36", "Quake：1999 年开源的雷神之锤"),
    "medvi":             (8267, "6b1e3f2c000000002a00f42c", None,          "省掉的合规成本，最后都变成账单", "2026-12-13 14:46", "省掉的合规成本，最后都变成账单"),
}


def jload(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def jdump(p, obj):
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2))


def atomic_json(p, obj):
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    with atomicio.file_lock(p + ".lock"):
        atomicio.write_text(p, text)


def dt(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def db_rows():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute("select * from platform_posts order by id")]
    finally:
        c.close()


def main():
    apply = "--yes" in sys.argv
    ev = jload(EVIDENCE)
    assert ev.get("source") == "live:user/posted?tab=0", "证据来源不符"
    notes = ev["notes"]
    by_nid = {n["note_id"]: n for n in notes}
    assert len(by_nid) == len(notes), "证据有重复 note_id"

    pub = jload(PUB)
    mir_by_id = {r.get("id"): r for r in pub}
    rows = db_rows()
    rows_before = {r["id"]: dict(r) for r in rows}

    # ---- 逐条强校验 ----
    fills = []          # (cid, db_id, nid, online_title, online_time)
    mirror_only = []    # db 已有正确值，只补镜像
    seen_nid = set()
    for cid, (db_id, nid, anchor, title_expect, online_time, online_title) in PLAN.items():
        assert nid in by_nid, "%s 的 note_id 不在证据文件" % cid
        n = by_nid[nid]
        assert n["time"] == online_time, "%s 线上时间漂移：%s != %s" % (cid, n["time"], online_time)
        ot = n["title"] or ""
        assert ot == online_title, "%s 线上标题漂移：%r != %r" % (cid, ot, online_title)
        # 锚点/全等唯一性
        if title_expect is not None:
            cands = [x for x in notes if (x["title"] or "") == title_expect]
            assert len(cands) == 1 and cands[0]["note_id"] == nid, "%s 全等标题非唯一" % cid
        elif anchor is not None:
            cands = [x for x in notes if (x["title"] or "").lower().startswith(anchor)]
            assert len(cands) == 1 and cands[0]["note_id"] == nid, "%s 锚点非唯一：%s" % (
                cid, [x["note_id"] for x in cands])
        # 时间吻合（±10 分钟）
        m = mir_by_id.get(cid)
        assert m and m.get("at"), "%s 镜像缺 at" % cid
        delta = abs((dt(m["at"]) - dt(online_time)).total_seconds())
        assert delta <= 600, "%s 时间差 %ss > 10min" % (cid, delta)
        # 串号
        assert nid not in seen_nid, "%s note_id 与前面重复" % cid
        seen_nid.add(nid)
        occ = [(r["case_id"], r["platform"]) for r in rows
               if (r.get("remote_id") or "") == nid and r["case_id"] != cid]
        assert not occ, "%s note_id 已被别的 case 占用：%s" % (cid, occ)

        row = next((r for r in rows if r["id"] == db_id), None)
        assert row and row["case_id"] == cid and row["platform"] == "xhs", "%s db 行不符" % cid
        assert abs((dt(row["published_at"]) - dt(m["at"])).total_seconds()) <= 600, \
            "%s db/mirror 时间不一致：%s / %s" % (cid, row["published_at"], m["at"])
        cur_rid = (row.get("remote_id") or "").strip()
        if cur_rid:
            assert cur_rid == nid, "%s db 已有值 %s != 线上 %s" % (cid, cur_rid, nid)
            mirror_only.append((cid, db_id, nid, online_title, online_time))
        else:
            fills.append((cid, db_id, nid, online_title, online_time))

    assert len(fills) + len(mirror_only) == 11, "条目数不对"

    # ---- 构造新镜像 ----
    pub_new = []
    for r in pub:
        item = dict(r)
        cid = item.get("id")
        if cid in PLAN:
            _db_id, nid, _a, _t, online_time, online_title = PLAN[cid]
            item["note_id"] = nid
            item["title"] = online_title
            item["evidence"] = EVID
            item["url"] = "https://www.xiaohongshu.com/explore/%s" % nid
            item["note"] = (
                "线上已发布列表唯一命中回填（noteId 与标题/时点三方一致；"
                "线上 time=%s vs 台账 at=%s；db %s；published_at 快照不动）"
                % (online_time, r.get("at"),
                   "已有同值未改动" if any(x[0] == cid for x in mirror_only) else "只写 remote_id"))
        pub_new.append(item)
    # 非目标条目逐字不变
    for cid in set(mir_by_id) - set(PLAN):
        assert mir_by_id[cid] == next(r for r in pub_new if r.get("id") == cid), "镜像非目标条目漂移"
    assert len(pub_new) == len(pub), "镜像总数漂移"

    print("线上证据 %d 条；11 条全部唯一命中、时间吻合、无串号" % len(notes))
    print("db 需写 remote_id: %d 条（%s）" % (len(fills), ",".join(x[0] for x in fills)))
    print("db 已有同值不动  : %d 条（%s）" % (len(mirror_only), ",".join(x[0] for x in mirror_only)))
    print("镜像补 note_id/title/evidence/url/note: 11 条（总数 %d 不变）" % len(pub_new))
    if not apply:
        print("（干跑）确认无误后加 --yes 写盘")
        return 0

    # ---- 备份 ----
    shutil.copy2(PUB, PUB_BAK)
    sc = sqlite3.connect(DB_PATH); dc = sqlite3.connect(DB_BAK)
    try:
        sc.backup(dc)
    finally:
        dc.close(); sc.close()
    print("[备份] %s | %s" % (os.path.relpath(PUB_BAK, ROOT), os.path.relpath(DB_BAK, ROOT)))

    # ---- 写盘 ----
    atomic_json(PUB, pub_new)
    conn = DB.get_conn()
    cur = conn.cursor()
    for cid, db_id, nid, _o, _t in fills:
        cur.execute(
            "update platform_posts set remote_id=? where id=? and case_id=? "
            "and platform='xhs' and state='published' and (remote_id is null or remote_id='')",
            (nid, db_id, cid))
        if cur.rowcount != 1:
            conn.rollback()
            raise RuntimeError("%s db UPDATE rowcount=%d，已回滚" % (cid, cur.rowcount))
    conn.commit()

    # ---- 复核 ----
    back_pub = jload(PUB)
    back_mir = {r.get("id"): r for r in back_pub}
    back_rows = {r["id"]: r for r in db_rows()}
    checks = {}
    for cid, db_id, nid, otitle, otime in fills + mirror_only:
        m = back_mir.get(cid) or {}
        b = back_rows.get(db_id) or {}
        checks["mir_nid_" + cid] = m.get("note_id") == nid
        checks["mir_title_" + cid] = m.get("title") == otitle
        checks["db_rid_" + cid] = (b.get("remote_id") or "") == nid
        # db 非 remote_id 字段零漂移
        for k in ("title", "note", "published_at", "state", "draft_id", "attempt", "updated_at", "url"):
            if b.get(k) != rows_before[db_id].get(k):
                checks["DRIFT_db_%s_%s" % (cid, k)] = False
    # 其它 db 行零漂移（9 条只变 remote_id；2 条完全不变）
    changed_ids = {x[1] for x in fills}
    drift = []
    for rid, old in rows_before.items():
        new = back_rows.get(rid)
        if not new:
            drift.append("%d gone" % rid); continue
        for k, v in old.items():
            if rid in changed_ids and k == "remote_id":
                continue
            if new.get(k) != v:
                drift.append("%d.%s" % (rid, k))
    checks["db_other_rows_zero_drift"] = not drift
    checks["mirror_total_same"] = len(back_pub) == len(pub)
    bts = io.open(PUB, "rb").read()
    checks["mirror_lf"] = b"\r\n" not in bts
    checks["mirror_no_trailing_nl"] = not bts.endswith(b"\n")

    bad = [k for k, v in checks.items() if not v]
    for k in sorted(checks):
        if not checks[k]:
            print("  FAIL", k)
    print("[结果] %d 项复核，%d FAIL%s" % (
        len(checks), len(bad), "（备份可回滚）" if bad else "，全部通过"))
    if drift:
        print("  drift:", drift[:20])
    return 0 if not bad else 2


if __name__ == "__main__":
    sys.exit(main())
