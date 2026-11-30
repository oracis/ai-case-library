#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复 2026-11-30 campfire 回源写盘中整行 JSON 字段被双重编码的回归。

根因：backfill_campfire_caliber_20261130.py 从 `SELECT *` 直接读原始行
（CASE_JSON_FIELDS 在库里本来就是 JSON **字符串**），又手动 json.dumps(metrics)，
整个 dict 原样回传 db.upsert_case() —— 而 upsert_case 对 CASE_JSON_FIELDS
自己还会 json.dumps 一次 ⇒ 14 个字段全变成「JSON 字符串套 JSON 字符串」
（db 里形如 '"\\"[\\\\\\"...\\"]\\""'，镜像 cases.json 解一层后变成字符串而非对象）。

按红线不回滚备份：对当前行逐字段 json.loads 两次还原成 Python 对象，
再传 dict 给 upsert_case（让它自己序列化恰好一次），重导镜像。
备份 db 只作**只读交叉验证**：除故意改的 caliber/metrics/updated_at 外，
所有字段必须与备份解出的对象逐字段相等，否则 refuse。

用法::
    python scripts/_oneoff/repair_campfire_metrics_doublejson_20261130.py          # 干跑
    python scripts/_oneoff/repair_campfire_metrics_doublejson_20261130.py --apply  # 真写
"""
import argparse
import datetime
import json
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db  # noqa: E402

DB_PATH = os.path.join(ROOT, "data", "ledger.db")
MIRROR = os.path.join(ROOT, "data", "cases.json")
BAK = os.path.join(ROOT, "tmp", "campfire_caliber_pre_20261130_210648", "ledger.db")
CID = "campfire"
INTENDED = {"caliber", "metrics", "updated_at"}


def decode_field(raw):
    """库字段 → Python 对象。JSON 字段解到不是 str 为止（最多 3 层，防无限）。"""
    v = raw
    for _ in range(3):
        if not isinstance(v, str):
            return v
        nxt = db.json_field(v)
        if nxt == v:
            return v
        v = nxt
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(BAK):
        raise SystemExit("⛔ 缺只读交叉验证备份：%s" % BAK)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    row = dict(con.execute("SELECT * FROM case_library WHERE id=?", (CID,)).fetchone())
    bak = sqlite3.connect("file:%s?mode=ro" % BAK.replace("\\", "/"), uri=True)
    bak.row_factory = sqlite3.Row
    base = dict(bak.execute("SELECT * FROM case_library WHERE id=?", (CID,)).fetchone())

    fixed = dict(row)
    for k in db.CASE_JSON_FIELDS:
        if k in fixed and fixed[k] is not None:
            fixed[k] = decode_field(fixed[k])
        if k in base and base[k] is not None:
            base[k] = decode_field(base[k])

    # 交叉验证：非预期字段必须与备份逐字段相等
    drift = []
    for k in sorted(set(fixed) | set(base)):
        if k in INTENDED or k in ("rowid",):
            continue
        if fixed.get(k) != base.get(k):
            drift.append("%s: bak=%r cur=%r" % (k, str(base.get(k))[:60], str(fixed.get(k))[:60]))
    if drift:
        print("⛔ 非目标字段相对备份有漂移，拒绝写盘：")
        for d in drift:
            print("   " + d)
        con.close(); bak.close()
        return 2

    m = fixed["metrics"]
    if not isinstance(m, dict) or m.get("arr") != 500000 or "mrr" in m \
            or not m.get("headline", "").startswith("ARR"):
        raise SystemExit("⛔ 还原的 metrics 不是预期 ARR 版：%r" % m)
    if fixed.get("caliber") != "arr" or fixed.get("updated_at") != "2026-11-30" \
            or fixed.get("verified_at") != "2026-10-26" or fixed.get("verification") != "partial":
        raise SystemExit("⛔ 非 JSON 字段状态不是预期已修状态")

    print("干跑：交叉验证通过，非目标字段 %d 个全等；待还原 %d 个 JSON 字段：" %
          (len(set(fixed) - INTENDED), len(set(db.CASE_JSON_FIELDS) & set(fixed))))
    for k in sorted(set(db.CASE_JSON_FIELDS) & set(fixed)):
        print("   %-24s %s" % (k, type(fixed[k]).__name__))
    if not args.apply:
        con.close(); bak.close()
        return 0

    d = os.path.join(ROOT, "tmp", "campfire_alljson_pre_%s" %
                     datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(d, exist_ok=True)
    shutil.copy2(MIRROR, os.path.join(d, "cases.json"))
    snap = sqlite3.connect(os.path.join(d, "ledger.db"))
    con.backup(snap); snap.close()

    db.upsert_case(con, fixed)               # 传 dict，让 upsert_case 各字段序列化恰好一次
    con.commit()
    n = db.export_cases_to_json(con, MIRROR)
    con.close(); bak.close()

    # 回读：库里每个 JSON 字段解一次就应是对象/标量，不应再是字符串
    cur = sqlite3.connect("file:%s?mode=ro" % DB_PATH.replace("\\", "/"), uri=True)
    cur.row_factory = sqlite3.Row
    nr = dict(cur.execute("SELECT * FROM case_library WHERE id=?", (CID,)).fetchone())
    bad = []
    for k in set(db.CASE_JSON_FIELDS) & set(nr):
        if nr[k] is None:
            continue
        v = db.json_field(nr[k])
        # 空字符串字段（human_read_at）解一次得到 '' 仍是 str，但已到终点：
        # 只有「解一次后还能再解出不同值」才算双重编码残留。
        double = (isinstance(v, str) and db.json_field(v) != v)
        if double:
            bad.append("%s 仍双重编码" % k)
        elif v != fixed[k]:
            bad.append("%s 内容变化" % k)
    mirror = json.load(open(MIRROR, encoding="utf-8"))
    mc = mirror["cases"] if isinstance(mirror, dict) and "cases" in mirror else mirror
    mm = [x for x in mc if x.get("id") == CID]
    if len(mm) != 1:
        bad.append("镜像 campfire %d 条" % len(mm))
    else:
        for k in set(db.CASE_JSON_FIELDS) & set(mm[0]):
            if mm[0][k] != fixed[k]:
                bad.append("镜像 %s 不同步" % k)
        if mm[0].get("caliber") != "arr":
            bad.append("镜像 caliber 未同步")
    cur.close()
    for b in bad:
        print("  [FAIL] " + b)
    print("重导 %d 条；回读 %d/%d 字段；备份 %s" %
          (n, len(set(db.CASE_JSON_FIELDS) & set(nr)) - len(bad),
           len(set(db.CASE_JSON_FIELDS) & set(nr)), d))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
