#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 B：published_at 存量时点修正（动作级收敛，2026-12-16）。

只收敛一个动作：把**被陈旧建稿 at 打回的真实发表时点**按调用方核验过的
证据时点向前恢复（db 单条 UPDATE + manifest 单条 patch）。混合 oneoff 里的
state/note/remote_id 修复不归本工具；公开页真时点**早于**台账的回拨修正属
人工数字裁定，本工具整批拒绝，不擅自回拨（见 docs/FIX_PUBLISHED_AT_PLAN.md）。

用法
----
    python -X utf8 scripts/fix_published_at.py --in <清单.json>           # 默认干跑：只读校验+打印写入计划
    python -X utf8 scripts/fix_published_at.py --in <清单.json> --apply    # 才写盘（先备份）

清单格式（JSON 数组，真值由调用方从公开页回读/审计核验，工具不猜、不联网）
----------------------------------------------------------------------------
    [{"case_id":"verse","platform":"toutiao","published_at":"2026-12-15 09:17",
      "evidence":"公开页回读：2026-12-15 09:17"}]

前置校验（干跑也做，任一命中即整批拒绝，不部分写）
----------------------------------------------------
  1. db 行存在且 state=published（草稿/deleted 不写 pt，红线 #19）；
  2. 时点须是合法 `YYYY-MM-DD HH:MM[:SS]`（真日历日）；
  3. **只前进不回退**：输入早于 db 现值 ⇒ 冲突，交人工裁定；
  4. manifest 必须有对应条目（缺条目是 `manifest_audit.py` 管的另一类债）；
  5. 清单内同一 (case_id, platform) 不重复。

写入（仅 --apply，参照 backfill_remote_id / repair_manifest_at_regression 骨架）
--------------------------------------------------------------------------------
  备份(db sqlite backup + manifest 副本) → db 单条 UPDATE 只 SET published_at
  → manifest patch_manifest_one 单条（at 走 state._later_at，只前进不丢备注）
  → rowcount==1 → 零漂移回读。

时点比较按分钟口径（`YYYY-MM-DD HH:MM`，与 db._later_ts / state._later_at 同口径），
秒级输入只作合法性校验，不额外制造 minute 内的漂移。

退出码：0 全绿 / 1 校验失败或漂移 / 2 环境问题（备份失败等）。
红线：manifest 单条 patch 不整本重洗(#22/#24)；published_at 只属 published 行(#19)；
      不碰平台写端点；数字裁定不归工具。
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sqlite3
import sys
import time

from _bootstrap import ROOT, DATA, SCRIPTS   # noqa: E402,F401

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import db as DB           # noqa: E402
from multiplatform import state as S   # noqa: E402

DEFAULT_DB = os.path.join(DATA, "ledger.db")
DEFAULT_MANIFEST = os.path.join(DATA, "publish_manifest.json")
REQUIRED_STATE = "published"
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?$")


def _valid_ts(value):
    """合法 `YYYY-MM-DD HH:MM[:SS]`（真日历日）；返回规范化字符串或 None。"""
    s = str(value or "").strip()
    if not TS_RE.match(s):
        return None
    fmt = "%Y-%m-%d %H:%M:%S" if len(s) == 19 else "%Y-%m-%d %H:%M"
    try:
        datetime.datetime.strptime(s, fmt)
    except ValueError:
        return None
    return s


def load_plan(path):
    """读清单并做结构校验；返回 list[dict]。结构错误直接抛 ValueError。"""
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if not isinstance(plan, list) or not plan:
        raise ValueError("清单须是非空 JSON 数组")
    for i, item in enumerate(plan):
        if not isinstance(item, dict):
            raise ValueError("清单第 %d 项不是对象" % i)
        for k in ("case_id", "platform", "published_at"):
            if not item.get(k):
                raise ValueError("清单第 %d 项缺 %s" % (i, k))
    return plan


def _fetch_rows(conn):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute("SELECT * FROM platform_posts")]


def validate(plan, rows, manifest):
    """前置校验，返回 (fills, skipped, errors)。纯函数不写盘。

    fills 是待写项：{case_id, platform, published_at, at, row_id, need_db, need_manifest, evidence}
    """
    by_pair = {}
    for r in rows:
        by_pair[(r.get("case_id"), r.get("platform"))] = r

    fills, skipped, errors = [], [], []
    seen = set()
    for it in plan:
        cid, plat = it["case_id"], it["platform"]
        tag = "%s/%s" % (cid, plat)
        if (cid, plat) in seen:
            errors.append("%s: 清单内重复定位" % tag)
            continue
        seen.add((cid, plat))

        new_pt = _valid_ts(it.get("published_at"))
        if not new_pt:
            errors.append("%s: published_at=%r 非法（须 YYYY-MM-DD HH:MM[:SS]）"
                          % (tag, it.get("published_at")))
            continue

        row = by_pair.get((cid, plat))
        if row is None:
            errors.append("%s: db 行不存在" % tag)
            continue
        if row.get("state") != REQUIRED_STATE:
            errors.append("%s: state=%r 非 published（红线 #19 不写 pt）"
                          % (tag, row.get("state")))
            continue
        cur_pt = (row.get("published_at") or "").strip()
        if cur_pt and cur_pt[:16] > new_pt[:16]:
            errors.append("%s: 回拨拒绝 db=%s > 输入=%s（数字裁定交人工）"
                          % (tag, cur_pt, new_pt))
            continue

        node = ((manifest.get(cid) or {}).get(plat) or {})
        if not isinstance(node, dict) or not node:
            errors.append("%s: manifest 无对应条目（先补镜像，本工具不新建）" % tag)
            continue

        # manifest 的 at 是状态时点、可能带备注；_later_at 只前进、相等保留原文。
        new_at = S._later_at((node.get("at") or "").strip(), new_pt)
        need_db = cur_pt[:16] != new_pt[:16]
        need_manifest = (
            (node.get("published_at") or "").strip()[:16] != new_pt[:16]
            or (node.get("at") or "").strip() != new_at
        )
        if not need_db and not need_manifest:
            skipped.append(tag)
            continue
        fills.append({
            "case_id": cid, "platform": plat, "published_at": new_pt, "at": new_at,
            "row_id": row.get("id"), "need_db": need_db,
            "need_manifest": need_manifest,
            "evidence": it.get("evidence") or "",
        })
    return fills, skipped, errors


def apply_db(conn, fills):
    """单条 UPDATE 只 SET published_at；失败抛异常由调用方回滚。返回写入条数。"""
    n = 0
    cur = conn.cursor()
    for f in fills:
        if not f.get("need_db", True):
            continue
        cur.execute(
            "UPDATE platform_posts SET published_at=? WHERE case_id=? AND platform=? "
            "AND state=? AND (published_at IS NULL OR published_at='' "
            "OR substr(published_at,1,16) < ?)",
            (f["published_at"], f["case_id"], f["platform"], REQUIRED_STATE,
             f["published_at"][:16]))
        if cur.rowcount != 1:
            raise RuntimeError("%s/%s UPDATE rowcount=%d" %
                               (f["case_id"], f["platform"], cur.rowcount))
        n += 1
    conn.commit()
    return n


def patch_manifest_for(fills, manifest_path):
    """每条只 patch published_at/at 两个字段，单条不整本重洗。"""
    changed = 0
    for f in fills:
        if not f.get("need_manifest", True):
            continue
        S.patch_manifest_one(
            f["case_id"], f["platform"],
            {"published_at": f["published_at"], "at": f["at"]},
            path=manifest_path)
        changed += 1
    return changed


def verify(conn, fills, before, manifest_before, manifest_path):
    """零漂移回读：目标时点正确、非目标字段与全库其它行/其它条目未变。"""
    problems = []
    after = {r.get("id"): r for r in _fetch_rows(conn)}
    target_ids = {f["row_id"] for f in fills}
    for f in fills:
        row = after.get(f["row_id"])
        if row is None:
            problems.append("%s/%s: 写后 db 行消失" % (f["case_id"], f["platform"]))
            continue
        if (row.get("published_at") or "").strip()[:16] != f["published_at"][:16]:
            problems.append("%s/%s: db published_at 回读不符" % (f["case_id"], f["platform"]))
        old = before.get(f["row_id"]) or {}
        for k, v in old.items():
            if k == "published_at":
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
            target = next((f for f in fills
                           if f["case_id"] == cid and f["platform"] == plat), None)
            for k, v in node.items():
                if target and k in ("published_at", "at"):
                    continue
                if new_node.get(k) != v:
                    problems.append("manifest %s/%s.%s 漂移" % (cid, plat, k))
            if target:
                if (new_node.get("published_at") or "").strip()[:16] != target["published_at"][:16]:
                    problems.append("manifest %s/%s.published_at 回读不符" % (cid, plat))
                if (new_node.get("at") or "").strip() != target["at"]:
                    problems.append("manifest %s/%s.at 回读不符" % (cid, plat))
    return problems


def _backup(db_path, manifest_path, stamp):
    """备份 db 与 manifest；返回 (db_bak, man_bak)。失败抛 OSError（退出码 2）。

    备份落在各自源文件同目录（测试注入临时路径时备份也在临时目录，绝不写真 DATA）。
    """
    db_dir = os.path.dirname(db_path) or "."
    man_dir = os.path.dirname(manifest_path) or "."
    db_bak = os.path.join(db_dir, "ledger_fix_pt_%s.db" % stamp)
    man_bak = os.path.join(man_dir, "publish_manifest_fix_pt_%s.json" % stamp)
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
        manifest = S.load_manifest_json(manifest_path)
        fills, skipped, errors = validate(plan, rows, manifest)
        for e in errors:
            print("  FAIL", e)
        for tag in skipped:
            print("  [skip] %s 已一致，无需写" % tag)
        print("[校验] %d 项待写，%d 项已一致，%d 项拒绝%s" %
              (len(fills), len(skipped), len(errors), "，整批中止" if errors else ""))
        if errors:
            return 1
        if not fills:
            print("（全部已一致，无需写盘）")
            return 0
        before = {r.get("id"): r for r in rows}
        manifest_before = json.loads(json.dumps(manifest))   # 深拷贝，避免引用漂移

        if not apply:
            for f in fills:
                print("  (干跑) %s/%s %s → %s%s%s" %
                      (f["case_id"], f["platform"],
                       (before.get(f["row_id"]) or {}).get("published_at") or "(空)",
                       f["published_at"],
                       "  [manifest.at=%s]" % f["at"] if f["need_manifest"] else "",
                       "  [证据:%s]" % f["evidence"] if f["evidence"] else ""))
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
        m = patch_manifest_for(fills, manifest_path)

        problems = verify(conn, fills, before, manifest_before, manifest_path)
        for p in problems:
            print("  FAIL", p)
        print("[结果] 写 db %d 条 + manifest %d 条；%d 项漂移%s" %
              (n, m, len(problems), "（备份可回滚）" if problems else "，全部通过"))
        return 1 if problems else 0
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="published_at 存量时点修正（默认干跑，--apply 才写）")
    ap.add_argument("--in", dest="inp", required=True, help="清单 JSON 路径")
    ap.add_argument("--apply", action="store_true", help="写盘（默认只干跑）")
    ap.add_argument("--db", default=DEFAULT_DB, help="ledger.db 路径（测试可注入）")
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST, help="publish_manifest.json 路径（测试可注入）")
    a = ap.parse_args(argv)
    return run(a.inp, db_path=a.db, manifest_path=a.manifest, apply=a.apply)


if __name__ == "__main__":
    sys.exit(main())
