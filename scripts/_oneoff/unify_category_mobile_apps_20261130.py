#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把全库 category='移动应用' 统一成英文 'Mobile Apps'（2026-11-30）。

用户裁定：「统一成英文的，两个都改成 Mobile Apps」。只读发现时全库共 28 条
中文标签（quran-unlock 只是用户看到的两条之一），另 1 条 boothie 已是英文不动。

写盘：case_store.save_cases(**全量 cases)，走官方真值→镜像链路；category 是
普通列（不在 db.CASE_JSON_FIELDS），且 load_cases()/_decode 会按 field_order
还原键序、save_cases 全量 round-trip 已在备份副本上验证镜像字节不变。

默认干跑；--apply 真写。写前 sqlite backup + 镜像副本到 tmp/，写后回读：
  · db 目标 28 条 category 全为 Mobile Apps；中文标签 0 条
  · 非目标 574 条与备份逐字段全等
  · 镜像与库一致、且镜像 diff 只含目标行的 category
  · 编码扫描器 0 双重编码 / 0 镜像污染
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import case_store as CS  # noqa: E402
import db as D  # noqa: E402

OLD = "移动应用"
NEW = "Mobile Apps"


def _read_backup(bak):
    return CS.load_cases(path=os.path.join(bak, "cases.json"))


def _compare(fresh, old_cases, ids, already_ids):
    """回读验收：目标全变、非目标逐字段全等、镜像 diff 只含目标行。"""
    bad = []
    if len(fresh) != len(old_cases):
        bad.append("回读条数 %d != 备份 %d" % (len(fresh), len(old_cases)))
    old_by_id = {c["id"]: c for c in old_cases}
    for c in fresh:
        o = old_by_id.get(c["id"])
        if not o:
            bad.append("%s 备份里没有" % c.get("id"))
            continue
        if c["id"] in ids and c.get("category") != NEW:
            bad.append("%s 回读 category=%r" % (c["id"], c.get("category")))
        # 非目标（含已是英文的 boothie）逐字段必须与备份全等
        for k in set(c) | set(o):
            if k == "category" and c["id"] in ids:
                continue
            if c.get(k) != o.get(k):
                bad.append("非目标漂移 %s.%s: %r -> %r" %
                           (c["id"], k, o.get(k), c.get(k)))
    if any(c.get("category") == OLD for c in fresh):
        bad.append("仍有中文 category 残留")
    return bad


def verify_only(bak):
    """只读复验：不写盘、不备份，对比指定备份目录。"""
    if not os.path.isdir(bak):
        print("FAIL 备份目录不存在：%s" % bak)
        return 2
    old_cases = _read_backup(bak)
    fresh = CS.load_cases()
    ids = {c["id"] for c in old_cases if c.get("category") == OLD}
    print("只读复验：备份 %s" % bak)
    print("备份目标 %d 条，当前中文残留 %d 条，当前英文 %d 条" %
          (len(ids),
           sum(1 for c in fresh if c.get("category") == OLD),
           sum(1 for c in fresh if c.get("category") == NEW)))
    bad = _compare(fresh, old_cases, ids, set())
    # 镜像非目标 diff
    cm = json.load(open(CS.mirror_path(), encoding="utf-8"))
    bm = json.load(open(os.path.join(bak, "cases.json"), encoding="utf-8"))
    cm = cm["cases"] if isinstance(cm, dict) else cm
    bm = bm["cases"] if isinstance(bm, dict) else bm
    mdiff = [(x.get("id"), k) for x, y in zip(bm, cm)
             for k in set(x) | set(y) if x.get(k) != y.get(k)
             and not (k == "category" and x.get("id") in ids)]
    if mdiff:
        bad.append("镜像非目标 diff %d 处：%s" % (len(mdiff), mdiff[:5]))
    if bad:
        print("FAIL " + " | ".join(bad[:10]))
        return 1
    print("PASS 目标 %d 条全变、非目标全等、镜像 diff 只含目标行" % len(ids))
    return 0


def main():
    ap = argparse.ArgumentParser(description="统一 category 移动应用→Mobile Apps")
    ap.add_argument("--apply", action="store_true", help="真写（缺省干跑）")
    ap.add_argument("--verify-only", metavar="BACKUP_DIR",
                    help="只读验收已写数据：对比指定备份目录，不写盘")
    args = ap.parse_args()

    if args.verify_only:
        return verify_only(args.verify_only)

    cases = CS.load_cases()
    if len(cases) != 602:
        print("FAIL 案例数 %d != 602，库已变化，拒绝继续" % len(cases))
        return 2
    targets = [c for c in cases if c.get("category") == OLD]
    already = [c for c in cases if c.get("category") == NEW]
    print("库：%s" % D.current_path())
    print("镜像：%s" % CS.mirror_path())
    print("目标 %d 条（%s=%r → %r）" % (len(targets), "category", OLD, NEW))
    print("已是英文 %d 条（不动）" % len(already))
    for c in targets:
        print("  %s | %s" % (c["id"], c.get("name")))
    if len(targets) != 28:
        print("FAIL 目标数 %d != 28，库已变化，拒绝继续" % len(targets))
        return 2
    if not args.apply:
        print("\n[DRY] 未写盘。确认后加 --apply。")
        return 0

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(ROOT, "tmp", "unify_category_pre_%s" % stamp)
    os.makedirs(bak, exist_ok=True)
    dbp = os.path.abspath(D.current_path())
    mp = os.path.abspath(CS.mirror_path())
    con = D.get_conn()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    dst_db = os.path.join(bak, "ledger.db").replace("\\", "/")
    with sqlite3.connect(dst_db) as out:
        con.backup(out)
    shutil.copy(mp, os.path.join(bak, "cases.json"))
    print("\n备份：%s" % bak)

    for c in targets:
        c["category"] = NEW
    n = CS.save_cases(cases)
    print("写盘：save_cases(%d 条) 完成" % n)

    # ---- 回读验收 ----
    fresh = CS.load_cases()
    old_cases = _read_backup(bak)
    ids = {c["id"] for c in targets}
    bad = _compare(fresh, old_cases, ids, {c["id"] for c in already})

    # 镜像 diff 只含目标行 category
    cur_mirror = json.load(open(mp, encoding="utf-8"))
    bak_mirror = json.load(open(os.path.join(bak, "cases.json"), encoding="utf-8"))
    cm = cur_mirror["cases"] if isinstance(cur_mirror, dict) else cur_mirror
    bm = bak_mirror["cases"] if isinstance(bak_mirror, dict) else bak_mirror
    mdiff = [(x.get("id"), k) for x, y in zip(bm, cm)
             for k in set(x) | set(y) if x.get(k) != y.get(k)
             and not (k == "category" and x.get("id") in ids)]
    if mdiff:
        bad.append("镜像非目标 diff %d 处：%s" % (len(mdiff), mdiff[:5]))

    # 编码扫描器（子进程跑，避免模块状态污染）
    import subprocess
    sc = subprocess.run([sys.executable, os.path.join(ROOT, "scripts",
                         "scan_json_field_encoding.py"), "--json"],
                        capture_output=True, text=True)
    if sc.returncode not in (0, 1):
        bad.append("编码扫描器 rc=%d" % sc.returncode)
    else:
        scan = json.loads(sc.stdout)
        if scan["stats"]["DOUBLE"] or scan["mirror_polluted"]:
            bad.append("编码扫描发现 DOUBLE=%d / 污染=%d" %
                       (scan["stats"]["DOUBLE"], len(scan["mirror_polluted"])))

    print("验收：目标 %d 条、中文残留 0、非目标逐字段全等、镜像非目标 diff 0、编码干净" %
          len(ids))
    if bad:
        print("FAIL " + " | ".join(bad))
        return 1
    print("PASS 全部验收通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
