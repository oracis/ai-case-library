#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 C：case 字段路径修正（动作级收敛，2026-12-16）。

收敛一个动作：按清单把**指定 case 的指定字段路径**修正为调用方已回读核验的真值，
db `case_library` 单条 UPDATE + `cases.json` 正式镜像重导一起走。混合 oneoff 里的
回源/裁定/写 out 产物逻辑不归本工具（见 docs/CASES_JSON_PLAN.md）。

⛔ 不写历史归档表 `cases`（那是外键锚点，不是真值）；不手写 `atomicio.write_json`
直接改镜像——两者都会让 db 真值与镜像脱节（见方案文档里的 picoo 活教材）。
`db.upsert_case` + `db.export_cases_to_json` 是唯一写出口，逐字节镜像不变量不变。

用法
----
    python -X utf8 scripts/fix_case_fields.py --in <清单.json>           # 默认干跑
    python -X utf8 scripts/fix_case_fields.py --in <清单.json> --apply    # 才写盘（先备份）

清单格式（JSON 数组，真值由调用方回读核验，工具不猜、不联网、不做除法）
--------------------------------------------------------------------------
    [{"case_id":"picoo",
      "fields":{"metrics.mrr":111,"verified_at":"2026-12-07","metrics.old":null},
      "evidence":"TrustMRR 公开页 2026-12-07 回读"}]

- `fields` 键是点号路径（`metrics.mrr`），支持嵌套 dict；值为 `null` 表示**删键**；
- `evidence` 只记来源，不进正文（红线 #30）。

前置校验（干跑也做，任一命中即整批拒绝）
------------------------------------------
  1. `case_library` 有该 case 且 `deleted=0`；
  2. 路径中间段必须是已存在的 dict（不许凭空建整块），末段可新增；
  3. 删键时键必须存在；
  4. 清单内 `case_id` 不重复；
  5. 改 `name`/`name_en` 过展示名金额硬闸（PRD #183）；
  6. 当前值已等于目标 ⇒ 幂等跳过。

写入（仅 --apply）
------------------
备份(db sqlite backup + 镜像副本落源文件同目录) → 单条 `db.upsert_case`（保留
updated_at/created_at/field_order/type/deleted 原样）→ `db.export_cases_to_json`
重导镜像 → 零漂移回读（目标 case 逻辑 dict 等于“改前 + fields”、其它行/其它 case
逐字段不变、总数不变）。退出码 0/1/2。
"""
import argparse
import copy
import json
import os
import shutil
import sqlite3
import sys
import time

from _bootstrap import ROOT, DATA, SCRIPTS   # noqa: E402,F401

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import atomicio           # noqa: E402
import case_name          # noqa: E402
import case_store as CS   # noqa: E402
import db as DB           # noqa: E402

DEFAULT_DB = os.path.join(DATA, "ledger.db")
DEFAULT_MIRROR = os.path.join(DATA, "cases.json")
NESTED = set(DB.CASE_JSON_FIELDS)


def load_plan(path):
    """读清单并做结构校验；返回 list[dict]。结构错误直接抛 ValueError。"""
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if not isinstance(plan, list) or not plan:
        raise ValueError("清单须是非空 JSON 数组")
    for i, item in enumerate(plan):
        if not isinstance(item, dict):
            raise ValueError("清单第 %d 项不是对象" % i)
        if not item.get("case_id"):
            raise ValueError("清单第 %d 项缺 case_id" % i)
        fields = item.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise ValueError("清单第 %d 项 fields 须是非空对象" % i)
        for k in fields:
            if not isinstance(k, str) or not k.strip():
                raise ValueError("清单第 %d 项字段路径非法: %r" % (i, k))
    return plan


def _row(conn, cid):
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT * FROM %s WHERE id=? AND deleted=0" % DB.CASE_TABLE,
                     (cid,)).fetchone()
    return dict(r) if r else None


def _all_rows(conn):
    conn.row_factory = sqlite3.Row
    return {r["id"]: dict(r) for r in conn.execute(
        "SELECT * FROM %s WHERE deleted=0" % DB.CASE_TABLE)}


def _get_path(obj, parts):
    cur = obj
    for p in parts:
        if not isinstance(cur, dict) or p not in cur:
            return False, None
        cur = cur[p]
    return True, cur


def _set_path(obj, parts, value, delete):
    """在逻辑 dict 上按路径改值。返回 (ok, err)。中间段须已存在且是 dict。"""
    cur = obj
    for p in parts[:-1]:
        if not isinstance(cur, dict) or not isinstance(cur.get(p), dict):
            return False, "中间路径 %s 不存在或不是对象" % ".".join(parts[:-1])
        cur = cur[p]
    last = parts[-1]
    if delete:
        if last not in cur:
            return False, "要删的键 %s 不存在" % ".".join(parts)
        del cur[last]
    else:
        cur[last] = value
    return True, ""


def _expected(logical, fields):
    """从改前逻辑 dict 深拷贝出预期结果（仅 fields 变化），不碰入参。"""
    out = copy.deepcopy(logical)
    for path, value in fields.items():
        ok, err = _set_path(out, path.split("."), value, value is None)
        if not ok:
            raise ValueError(err)
    return out


def validate(plan, conn, mirror_before):
    """前置校验，返回 (items, skipped, errors)。纯只读。"""
    items, skipped, errors = [], [], []
    seen = set()
    for it in plan:
        cid = it["case_id"]
        if cid in seen:
            errors.append("%s: 清单内 case_id 重复" % cid)
            continue
        seen.add(cid)
        row = _row(conn, cid)
        if row is None:
            errors.append("%s: case_library 无此 case（或已软删）" % cid)
            continue
        logical = CS._decode(row)
        # 先整体试算：路径合法性 / 幂等 / 金额闸一起判
        try:
            expect = _expected(logical, it["fields"])
        except ValueError as e:
            errors.append("%s: %s" % (cid, e))
            continue
        if expect == logical:
            skipped.append(cid)
            continue
        # 展示名金额闸（PRD #183）：只对真正改动的 name/name_en 判，避免存量误伤。
        for key in ("name", "name_en"):
            for path, val in it["fields"].items():
                if path == key and val is not None:
                    try:
                        case_name.assert_clean_name(val, "case[%s].%s" % (cid, key))
                    except Exception as e:                 # noqa: BLE001
                        errors.append("%s: %s 金额闸拒绝: %s" % (cid, key, e))
        # 镜像必须有该 case（镜像是 db 的逐字节导出，缺条目说明两边已脱节）。
        cases = mirror_before if isinstance(mirror_before, list) else []
        if sum(1 for c in cases if isinstance(c, dict) and c.get("id") == cid) != 1:
            errors.append("%s: cases.json 未唯一命中（先重导镜像，本工具不补建 case）" % cid)
        items.append({"case_id": cid, "fields": it["fields"],
                      "evidence": it.get("evidence") or "", "row": row,
                      "logical": logical, "expect": expect})
    return items, skipped, errors


def _row_from_logical(row, logical):
    """把逻辑 dict 写回行：结构化字段保留 dict（db.upsert_case 自己会 json.dumps），
    其余原样；保留所有内部列。⛔ 在这里再 dump 一次会双重编码（实测踩过）。"""
    out = dict(row)
    for k, v in logical.items():
        out[k] = v
    return out


def apply_writes(conn, items, mirror_path):
    """单条 upsert 真值表 + 正式重导镜像。失败由调用方回滚。"""
    for it in items:
        newrow = _row_from_logical(it["row"], it["expect"])
        DB.upsert_case(conn, newrow)
    conn.commit()
    n = DB.export_cases_to_json(conn, mirror_path)
    return len(items), n


def verify(conn, items, rows_before, mirror_before, mirror_after):
    """零漂移回读：目标 case 逻辑 dict 等于预期；其它行/其它 case 逐字段不变。"""
    problems = []
    rows_after = _all_rows(conn)
    targets = {it["case_id"] for it in items}
    for cid, old in rows_before.items():
        new = rows_after.get(cid)
        if new is None:
            problems.append("db 行 %s 消失" % cid)
            continue
        if cid in targets:
            got = CS._decode(new)
            exp = next(it["expect"] for it in items if it["case_id"] == cid)
            if got != exp:
                problems.append("case %s 逻辑 dict 与预期不符" % cid)
        else:
            for k, v in old.items():
                if new.get(k) != v:
                    problems.append("db 其它行 %s.%s 漂移" % (cid, k))

    def index(cases):
        return {c.get("id"): c for c in cases if isinstance(c, dict) and c.get("id")}

    before_idx, after_idx = index(mirror_before), index(mirror_after)
    if len(before_idx) != len(after_idx):
        problems.append("cases.json 总数 %d→%d" % (len(before_idx), len(after_idx)))
    for cid, old in before_idx.items():
        new = after_idx.get(cid)
        if new is None:
            problems.append("镜像 case %s 消失" % cid)
            continue
        if cid in targets:
            exp = next(it["expect"] for it in items if it["case_id"] == cid)
            if new != exp:
                problems.append("镜像 case %s 与预期不符" % cid)
        elif new != old:
            problems.append("镜像其它 case %s 漂移" % cid)
    return problems


def _backup(db_path, mirror_path, stamp):
    """备份 db 与 cases.json；失败抛 OSError（退出码 2）。落源文件同目录。"""
    db_dir = os.path.dirname(db_path) or "."
    mf_dir = os.path.dirname(mirror_path) or "."
    db_bak = os.path.join(db_dir, "ledger_fix_case_%s.db" % stamp)
    mf_bak = os.path.join(mf_dir, "cases_fix_case_%s.json" % stamp)
    os.makedirs(db_dir, exist_ok=True)
    os.makedirs(mf_dir, exist_ok=True)
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(db_bak)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    shutil.copy2(mirror_path, mf_bak)
    return db_bak, mf_bak


def _read_mirror(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["cases"] if isinstance(data, dict) and "cases" in data else data


def run(plan_path, db_path=DEFAULT_DB, mirror_path=DEFAULT_MIRROR, apply=False):
    """返回退出码 0/1/2。所有写操作只在 apply=True 时发生。"""
    try:
        plan = load_plan(plan_path)
    except (OSError, ValueError) as e:
        print("清单错误:", e)
        return 1

    # 路径注入：尊重调用方给的 db / 镜像路径（测试隔离）。
    # 用独立连接、绝不碰 DB 的线程共享连接——否则会把调用方（如测试）手里的
    # 连接一起关掉（实测踩过）。DB.CASE_TABLE / CASE_JSON_FIELDS 是常量，
    # db.upsert_case / export_cases_to_json 都接受显式 conn，不需要共享连接。
    CS.MIRROR = mirror_path

    try:
        mirror_before = _read_mirror(mirror_path)
    except (OSError, ValueError) as e:
        print("镜像读取失败:", e)
        return 1

    conn = sqlite3.connect(db_path)
    try:
        rows_before = _all_rows(conn)
        items, skipped, errors = validate(plan, conn, mirror_before)
        for e in errors:
            print("  FAIL", e)
        for cid in skipped:
            print("  [skip] %s 已一致，无需写" % cid)
        print("[校验] %d 项待写，%d 项已一致，%d 项拒绝%s" %
              (len(items), len(skipped), len(errors), "，整批中止" if errors else ""))
        if errors:
            return 1
        if not items:
            print("（全部已一致，无需写盘）")
            return 0

        if not apply:
            for it in items:
                print("  (干跑) %s 改 %d 个字段路径%s" %
                      (it["case_id"], len(it["fields"]),
                       "  [证据:%s]" % it["evidence"] if it["evidence"] else ""))
                for k, v in it["fields"].items():
                    ok, old = _get_path(it["logical"], k.split("."))
                    print("      %s: %r → %s" %
                          (k, old, "(删除)" if v is None else repr(v)))
            print("（干跑）确认无误后加 --apply 写盘")
            return 0

        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            db_bak, mf_bak = _backup(db_path, mirror_path, stamp)
        except OSError as e:
            print("备份失败:", e)
            return 2
        print("[备份]", os.path.basename(db_bak), os.path.basename(mf_bak))

        try:
            n, m = apply_writes(conn, items, mirror_path)
        except Exception as e:            # noqa: BLE001 - 单条失败整批回滚
            conn.rollback()
            print("写盘失败已回滚（备份可恢复）:", e)
            return 1

        problems = verify(conn, items, rows_before, mirror_before,
                          _read_mirror(mirror_path))
        for p in problems:
            print("  FAIL", p)
        print("[结果] 写 db %d 条 + 镜像重导 %d 条；%d 项漂移%s" %
              (n, m, len(problems), "（备份可回滚）" if problems else "，全部通过"))
        return 1 if problems else 0
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="case 字段路径修正（默认干跑，--apply 才写）")
    ap.add_argument("--in", dest="inp", required=True, help="清单 JSON 路径")
    ap.add_argument("--apply", action="store_true", help="写盘（默认只干跑）")
    ap.add_argument("--db", default=DEFAULT_DB, help="ledger.db 路径（测试可注入）")
    ap.add_argument("--mirror", default=DEFAULT_MIRROR, help="cases.json 路径（测试可注入）")
    a = ap.parse_args(argv)
    return run(a.inp, db_path=a.db, mirror_path=a.mirror, apply=a.apply)


if __name__ == "__main__":
    sys.exit(main())
