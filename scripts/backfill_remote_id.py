#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 A：remote_id 回填（动作级收敛，2026-12-16）。

把「从证据文件回读到的线上真 ID 补进 db 空值 + manifest 单条」这一段动作，
从散落的 oneoff 脚本里抽成参数化正式工具。只做这一个动作——混合脚本里
改 state/note/title/published_at 的部分不归本工具（见 docs/BACKFILL_RID_PLAN.md）。

用法
----
    python -X utf8 scripts/backfill_remote_id.py --in <清单.json>            # 默认干跑：只读校验+打印写入计划，不写盘
    python -X utf8 scripts/backfill_remote_id.py --in <清单.json> --apply     # 才写盘（先备份）

清单格式（JSON 数组，真值由调用方从线上回读核验，工具不猜、不联网）
------------------------------------------------------------------------
    [{"case_id":"viktor","platform":"xhs","remote_id":"6b1a2a3f...",
      "draft_id":"","url":"","evidence":"live:...：唯一命中"}]

前置校验（干跑也做，任一命中即整批拒绝，不部分写）
----------------------------------------------------
  1. db 行存在且 state=published；
  2. remote_id 为空/缺失才补——**不覆盖已有值**（已有值不同 ⇒ 冲突，交人工裁定）；
  3. 同一 remote_id 未被别的 (case_id, platform) 占用（串号检测）。

写入（仅 --apply，参照 fix_xhs_backfill_11_20261216.py 骨架）
-------------------------------------------------------------
  备份(db sqlite backup + manifest 副本) → 单条 UPDATE(只 SET remote_id)
  → manifest patch_manifest_one 单条 → rowcount==1 校验 → 零漂移回读。

退出码：0 全绿 / 1 校验失败或漂移 / 2 环境问题（备份失败等）。
红线：只补空不覆盖(#10)；manifest 单条 patch 不整本重洗(#22/#24)；不碰平台写端点。
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

from _bootstrap import ROOT, DATA, SCRIPTS   # noqa: E402

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import atomicio           # noqa: E402
import db as DB           # noqa: E402
from multiplatform import state as S   # noqa: E402

DEFAULT_DB = os.path.join(DATA, "ledger.db")
DEFAULT_MANIFEST = os.path.join(DATA, "publish_manifest.json")
REQUIRED_STATE = "published"


def load_plan(path):
    """读清单并做结构校验；返回 list[dict]。结构错误直接抛 ValueError。"""
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if not isinstance(plan, list) or not plan:
        raise ValueError("清单须是非空 JSON 数组")
    keys = ("case_id", "platform", "remote_id")
    for i, item in enumerate(plan):
        if not isinstance(item, dict):
            raise ValueError("清单第 %d 项不是对象" % i)
        for k in keys:
            if not item.get(k):
                raise ValueError("清单第 %d 项缺 %s" % (i, k))
    return plan


def _fetch_rows(conn):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute("SELECT * FROM platform_posts")]


def validate(plan, rows):
    """前置校验，返回 (fills, errors)。纯函数不写盘。

    fills 是待写项：{case_id, platform, remote_id, draft_id, url, evidence, row_id}
    """
    by_pair = {}
    for r in rows:
        by_pair[(r.get("case_id"), r.get("platform"))] = r
    # 线上 ID 占用表：非空的 remote_id → 它归属的 (case_id, platform)
    occupied = {}
    for r in rows:
        rid = (r.get("remote_id") or "").strip()
        if rid:
            occupied.setdefault(rid, (r.get("case_id"), r.get("platform")))

    fills, errors = [], []
    seen_rid = {}
    for it in plan:
        cid, plat, rid = it["case_id"], it["platform"], str(it["remote_id"]).strip()
        tag = "%s/%s" % (cid, plat)
        row = by_pair.get((cid, plat))
        if row is None:
            errors.append("%s: db 行不存在" % tag)
            continue
        if row.get("state") != REQUIRED_STATE:
            errors.append("%s: state=%r 非 published" % (tag, row.get("state")))
            continue
        cur = (row.get("remote_id") or "").strip()
        if cur and cur != rid:
            errors.append("%s: 已有 remote_id=%r，拒绝覆盖为 %r" % (tag, cur, rid))
            continue
        owner = occupied.get(rid)
        if owner and owner != (cid, plat):
            errors.append("%s: remote_id=%s 已被 %s/%s 占用" % (tag, rid, owner[0], owner[1]))
            continue
        prev = seen_rid.get(rid)
        if prev and prev != tag:
            errors.append("%s: 清单内 remote_id=%s 与 %s 重复" % (tag, rid, prev))
            continue
        seen_rid[rid] = tag
        fills.append({"case_id": cid, "platform": plat, "remote_id": rid,
                      "draft_id": it.get("draft_id") or "", "url": it.get("url") or "",
                      "evidence": it.get("evidence") or "", "row_id": row.get("id"),
                      # db 已有同值：只补 manifest，不再写 db（否则 WHERE 空值条件 rowcount=0）
                      "need_db": not cur})
    return fills, errors


def apply_db(conn, fills):
    """单条 UPDATE 只 SET remote_id（仅 need_db 项）；返回写入条数。失败抛异常由调用方回滚。"""
    n = 0
    cur = conn.cursor()
    for f in fills:
        if not f.get("need_db", True):
            continue
        cur.execute(
            "UPDATE platform_posts SET remote_id=? WHERE case_id=? AND platform=? "
            "AND state=? AND (remote_id IS NULL OR remote_id='')",
            (f["remote_id"], f["case_id"], f["platform"], REQUIRED_STATE))
        if cur.rowcount != 1:
            raise RuntimeError("%s/%s UPDATE rowcount=%d" %
                               (f["case_id"], f["platform"], cur.rowcount))
        n += 1
    conn.commit()
    return n


def patch_manifest_for(fills, manifest_path):
    """每条只 patch remote_id/draft_id/url 三个非空字段，单条不整本重洗。"""
    changed = 0
    for f in fills:
        fields = {"remote_id": f["remote_id"]}
        if f["draft_id"]:
            fields["draft_id"] = f["draft_id"]
        if f["url"]:
            fields["url"] = f["url"]
        S.patch_manifest_one(f["case_id"], f["platform"], fields, path=manifest_path)
        changed += 1
    return changed


def verify(conn, fills, before, manifest_before, manifest_path):
    """零漂移回读：目标字段写入正确、非目标字段与 db 其它行未变、manifest 仅目标条变化。"""
    problems = []
    after = {r.get("id"): r for r in _fetch_rows(conn)}
    target_ids = {f["row_id"] for f in fills}
    for f in fills:
        row = after.get(f["row_id"])
        if row is None:
            problems.append("%s/%s: 写后行消失" % (f["case_id"], f["platform"]))
            continue
        if (row.get("remote_id") or "").strip() != f["remote_id"]:
            problems.append("%s/%s: remote_id 回读不符" % (f["case_id"], f["platform"]))
        old = before.get(f["row_id"]) or {}
        for k, v in old.items():
            if k == "remote_id":
                continue
            if row.get(k) != v:
                problems.append("%s/%s: db 非目标字段 %s 漂移" % (f["case_id"], f["platform"], k))
    for rid, old in before.items():
        if rid in target_ids:
            continue
        new = after.get(rid)
        if new is None:
            problems.append("db 行 %s 消失" % rid)
            continue
        for k, v in old.items():
            if new.get(k) != v:
                problems.append("db 其它行 %s.%s 漂移" % (rid, k))

    man_after = S.load_manifest_json(manifest_path)
    for cid, plats in manifest_before.items():
        for plat, node in plats.items():
            new_node = ((man_after.get(cid) or {}).get(plat) or {})
            is_target = any(f["case_id"] == cid and f["platform"] == plat for f in fills)
            for k, v in node.items():
                if is_target and k in ("remote_id", "draft_id", "url"):
                    continue
                if new_node.get(k) != v:
                    problems.append("manifest %s/%s.%s 漂移" % (cid, plat, k))
    return problems


def _backup(db_path, manifest_path, stamp):
    """备份 db 与 manifest；返回 (db_bak, man_bak)。失败抛 OSError（退出码 2）。

    备份落在各自源文件同目录（测试注入临时路径时备份也在临时目录，绝不写真 DATA）。
    """
    db_dir = os.path.dirname(db_path) or "."
    man_dir = os.path.dirname(manifest_path) or "."
    db_bak = os.path.join(db_dir, "ledger_backfill_rid_%s.db" % stamp)
    man_bak = os.path.join(man_dir, "publish_manifest_backfill_rid_%s.json" % stamp)
    os.makedirs(db_dir, exist_ok=True)
    os.makedirs(man_dir, exist_ok=True)
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(db_bak)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    shutil.copy2(manifest_path, man_bak)
    return db_bak, man_bak


def run(plan_path, db_path=DEFAULT_DB, manifest_path=DEFAULT_MANIFEST, apply=False):
    """返回退出码 0/1/2。所有写操作只在 apply=True 时发生。"""
    try:
        plan = load_plan(plan_path)
    except (OSError, ValueError) as e:
        print("清单错误:", e)
        return 1

    conn = sqlite3.connect(db_path)
    try:
        rows = _fetch_rows(conn)
        fills, errors = validate(plan, rows)
        for e in errors:
            print("  FAIL", e)
        print("[校验] %d 项待写，%d 项拒绝%s" %
              (len(fills), len(errors), "，整批中止" if errors else ""))
        if errors or not fills:
            return 1
        before = {r.get("id"): r for r in rows}
        manifest_before = S.load_manifest_json(manifest_path)

        if not apply:
            for f in fills:
                print("  (干跑) %s/%s remote_id=%s%s" %
                      (f["case_id"], f["platform"], f["remote_id"],
                       "  [db已有同值,只补manifest]" if not f.get("need_db", True) else ""))
            print("（干跑）确认无误后加 --apply 写盘")
            return 0

        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            db_bak, man_bak = _backup(db_path, manifest_path, stamp)
        except OSError as e:
            print("备份失败:", e)
            return 2
        print("[备份]", os.path.basename(db_bak), os.path.basename(man_bak))

        try:
            n = apply_db(conn, fills)
        except Exception as e:            # noqa: BLE001 - 单条失败整批回滚
            conn.rollback()
            print("db 写失败已回滚（备份可恢复）:", e)
            return 1
        patch_manifest_for(fills, manifest_path)

        problems = verify(conn, fills, before, manifest_before, manifest_path)
        for p in problems:
            print("  FAIL", p)
        print("[结果] 写 db %d 条 + manifest %d 条；%d 项漂移%s" %
              (n, len(fills), len(problems), "（备份可回滚）" if problems else "，全部通过"))
        return 1 if problems else 0
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="remote_id 回填（默认干跑，--apply 才写）")
    ap.add_argument("--in", dest="inp", required=True, help="清单 JSON 路径")
    ap.add_argument("--apply", action="store_true", help="写盘（默认只干跑）")
    ap.add_argument("--db", default=DEFAULT_DB, help="ledger.db 路径（测试可注入）")
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST, help="publish_manifest.json 路径（测试可注入）")
    a = ap.parse_args(argv)
    return run(a.inp, db_path=a.db, manifest_path=a.manifest, apply=a.apply)


if __name__ == "__main__":
    sys.exit(main())
