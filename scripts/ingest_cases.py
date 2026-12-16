#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 D：批量造新 case（动作级收敛，2026-12-16）。

收敛一个动作：把**一批调用方已回读核验的完整 case**造册入库——按 id 去重、
live 已存在跳过、软删 id 拒绝复活、db 真值表 + cases.json 镜像一起写。收敛自 4 个同构 oneoff：
`ingest_htm_official` / `ingest_htm_batch2` / `ingest_htm_batch3` /
`ingest_htm_trustmrr_gone`（它们都只写镜像、不写 db，见 docs/INGEST_PLAN.md）。

与工具 C（`fix_case_fields.py`）的区别：C 改**已有** case 的指定字段路径；
D 造**新** case、写整条，要求 case 在 db 与镜像里都不存在。

⛔ 不学 4 个 oneoff 的 `atomicio.write_json(cases.json)` 直接改镜像——那会让 db
真值落后于镜像（红线 #22）。唯一写出口是 `db.upsert_case` + `db.export_cases_to_json`。
不猜数字、不做除法、不联网、不写 out/、不碰平台端点（红线 #8/#30）。

用法
----
    python -X utf8 scripts/ingest_cases.py --in <清单.json>           # 默认干跑
    python -X utf8 scripts/ingest_cases.py --in <清单.json> --apply    # 才写盘（先备份）

清单格式（JSON 数组，元素是与 cases.json 同构的完整 case dict）
--------------------------------------------------------------
    [{"id":"new-case","name":"New Case","status":"curated",
      "verification":"partial","metrics":{"arr":100,"headline":"..."},
      "evidence":"howtomakemi 页 2026-10-26 回读"}]

- `evidence` 是工具元字段：只打印、从 case 里剥掉、不落库不进正文（红线 #30）；
- 回源/裁定（¥→$ 换算、verification 定级等）留在调用方，工具只接收已核验值。

前置校验（干跑也做，任一命中即整批拒绝）
----------------------------------------
  1. 清单非空、每项有合法 id；
  2. 清单内 id 不重复；
  3. case 不在 db 真值表（含软删行——软删 id 复用要人工显式处理）；
  4. case 不在当前镜像（两边若已脱节先重导，本工具不补）；
  5. 必填核心字段 name / metrics(非空 dict) / status / verification；
  6. name/name_en 过展示名金额硬闸（PRD #183）；
  7. 结构化字段类型对（metrics/replicability/sources 等须 dict/list）；
  8. 全部已存在 ⇒ 整批跳过。

写入（仅 --apply）
------------------
备份(db sqlite backup + 镜像副本落源文件同目录) → 逐条 `db.upsert_case`（剥 evidence，
结构化字段保留 dict 交给 upsert 自己 dump）→ `db.export_cases_to_json` 重导镜像 →
零漂移回读（新 case 逻辑 dict 等于输入、原 case 逐字段不变、镜像总数=原数+新增、
rowid 序追加末尾）。退出码 0/1/2。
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

import case_name          # noqa: E402
import case_store as CS   # noqa: E402
import db as DB           # noqa: E402

DEFAULT_DB = os.path.join(DATA, "ledger.db")
DEFAULT_MIRROR = os.path.join(DATA, "cases.json")
META_KEYS = ("evidence",)
REQUIRED = ("name", "metrics", "status", "verification")
STRUCT_DICT = tuple(k for k in DB.CASE_JSON_FIELDS)
# 结构化字段里这几个是 list 形态（其余 dict），类型校验时区别对待
LIST_FIELDS = ("models", "why_it_works", "playbook", "signals",
               "traffic_sources", "corrections", "sources", "tags")


def load_plan(path):
    """读清单并做结构校验；返回 [(case_dict, evidence)]。结构错误抛 ValueError。"""
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if not isinstance(plan, list) or not plan:
        raise ValueError("清单须是非空 JSON 数组")
    out = []
    seen = set()
    for i, item in enumerate(plan):
        if not isinstance(item, dict):
            raise ValueError("清单第 %d 项不是对象" % i)
        cid = item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise ValueError("清单第 %d 项 id 非法" % i)
        if cid in seen:
            raise ValueError("清单内 id 重复: %s" % cid)
        seen.add(cid)
        case = {k: v for k, v in item.items() if k not in META_KEYS}
        evidence = " ".join(str(item[k]) for k in META_KEYS if item.get(k))
        out.append((case, evidence))
    return out


def _all_rows(conn):
    conn.row_factory = sqlite3.Row
    return {r["id"]: dict(r) for r in conn.execute(
        "SELECT * FROM %s WHERE deleted=0" % DB.CASE_TABLE)}


def _row_ids(conn):
    """全部 id（含软删）→ deleted 标记，用于「软删 id 不许复用」判据。"""
    conn.row_factory = sqlite3.Row
    return {r["id"]: r["deleted"] for r in conn.execute(
        "SELECT id, deleted FROM %s" % DB.CASE_TABLE)}


def _read_mirror(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["cases"] if isinstance(data, dict) and "cases" in data else data


def validate(plan, conn, mirror_before):
    """前置校验，返回 (items, skipped, errors)。纯只读。"""
    items, skipped, errors = [], [], []
    db_deleted = _row_ids(conn)
    db_live = _all_rows(conn)
    mirror_ids = {}
    for c in mirror_before:
        if isinstance(c, dict) and c.get("id"):
            mirror_ids[c["id"]] = mirror_ids.get(c["id"], 0) + 1

    for case, evidence in plan:
        cid = case["id"]
        # 3: 软删 id 不许复用（原 oneoff 会把它复活，工具收紧为拒绝）；
        #    live 已存在按幂等跳过（忠于原脚本「已存在跳过、新的照写」）；
        #    镜像不许已有（两边脱节先重导，本工具不补建）。
        if db_deleted.get(cid) == 1:
            errors.append("%s: db 有软删行，复用需人工显式处理（本工具拒绝复活）" % cid)
            continue
        if cid in db_live:
            skipped.append((cid, "db 已存在，幂等跳过"))
            continue
        if mirror_ids.get(cid):
            errors.append("%s: cases.json 已有此 case（先重导镜像，本工具不补建）" % cid)
            continue
        # 5: 必填核心字段
        missing = [k for k in REQUIRED
                   if k not in case or (k == "metrics" and not isinstance(case[k], dict))
                   or (k != "metrics" and not case[k])]
        if missing:
            errors.append("%s: 缺必填字段 %s" % (cid, ",".join(missing)))
            continue
        # 6: 金额闸
        name_errors = []
        for key in ("name", "name_en"):
            if case.get(key):
                try:
                    case_name.assert_clean_name(case[key], "case[%s].%s" % (cid, key))
                except Exception as e:                    # noqa: BLE001
                    name_errors.append("%s=%r: %s" % (key, case[key], e))
        if name_errors:
            errors.append("%s: 金额闸拒绝 %s" % (cid, "; ".join(name_errors)))
            continue
        # 7: 结构化字段类型对（防落库成字符串）
        type_errors = []
        for key, val in case.items():
            if key not in STRUCT_DICT or val is None:
                continue
            want_list = key in LIST_FIELDS
            if want_list and not isinstance(val, list):
                type_errors.append("%s 应为 list" % key)
            elif not want_list and not isinstance(val, dict):
                type_errors.append("%s 应为 dict" % key)
        if type_errors:
            errors.append("%s: 结构化字段类型错 %s" % (cid, ",".join(type_errors)))
            continue
        items.append({"case": case, "evidence": evidence, "id": cid})
    return items, skipped, errors


def _backup(db_path, mirror_path, stamp):
    """备份 db 与镜像；失败抛 OSError（退出码 2）。落源文件同目录。"""
    db_dir = os.path.dirname(db_path) or "."
    mf_dir = os.path.dirname(mirror_path) or "."
    db_bak = os.path.join(db_dir, "ledger_ingest_%s.db" % stamp)
    mf_bak = os.path.join(mf_dir, "cases_ingest_%s.json" % stamp)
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


def _index(cases):
    return {c.get("id"): c for c in cases if isinstance(c, dict) and c.get("id")}


def _expected_mirror(case):
    """case 在镜像里的预期形态：剥内部列 / None 不写 / 结构化字段 decode。
    与 export_cases_to_json 的 item 构造同规则。"""
    out = {}
    for k, v in case.items():
        if k in ("_rid", "type", "deleted", "created_at", "field_order"):
            continue
        if v is None:
            continue
        out[k] = copy.deepcopy(v)
    return out


def _normalize(case):
    """upsert 前剥掉工具元字段；结构化字段保留 dict/list 交给 upsert 自己 dump。"""
    return {k: v for k, v in case.items() if k not in META_KEYS}


def apply_writes(conn, items, mirror_path):
    for it in items:
        DB.upsert_case(conn, _normalize(it["case"]))
    conn.commit()
    n = DB.export_cases_to_json(conn, mirror_path)
    return len(items), n


def _matches_input(got, exp):
    """新 case 回读判据：输入的每个字段都对得上；只允许 db 自动补 `updated_at`。

    `db.upsert_case` 会给没有 updated_at 的新行补当前时间戳，镜像导出也会带出来
    （其余内部列 created_at/deleted/field_order/type 都被剥掉）。所以「逻辑 dict
    等于输入」要放宽为「输入字段全对 + 多出的键只有 updated_at」——既不放过数据
    丢失，也不把 db 的正常补列误判成漂移。
    """
    if not isinstance(got, dict):
        return False
    for k, v in exp.items():
        if k not in got or got[k] != v:
            return False
    extra = set(got) - set(exp)
    return extra <= {"updated_at"}


def verify(conn, items, rows_before, mirror_before, mirror_after):
    """零漂移回读：新 case 字段=输入（含 db 自动补 updated_at）；原行逐字段不变；
    镜像总数=原数+新增。"""
    problems = []
    new_ids = {it["id"] for it in items}
    rows_after = _all_rows(conn)
    # db：原有行一个字节不变；新增行存在且字段=输入（允许自动补 updated_at）
    for cid, old in rows_before.items():
        new = rows_after.get(cid)
        if new is None or new != old:
            problems.append("db 原有行 %s 漂移/消失" % cid)
    for it in items:
        cid = it["id"]
        row = rows_after.get(cid)
        if row is None:
            problems.append("db 新行 %s 未写入" % cid)
            continue
        if not _matches_input(CS._decode(row), _expected_mirror(it["case"])):
            problems.append("db 新行 %s 字段与输入不符" % cid)
    # 镜像：原有 case 逐字段不变；新增 case 字段=输入；总数=原数+新增
    before_idx, after_idx = _index(mirror_before), _index(mirror_after)
    if len(after_idx) != len(before_idx) + len(items):
        problems.append("cases.json 总数 %d→%d（期望 +%d）"
                        % (len(before_idx), len(after_idx), len(items)))
    for cid, old in before_idx.items():
        if after_idx.get(cid) != old:
            problems.append("镜像原有 case %s 漂移/消失" % cid)
    for it in items:
        cid = it["id"]
        if not _matches_input(after_idx.get(cid), _expected_mirror(it["case"])):
            problems.append("镜像新 case %s 字段与输入不符" % cid)
    # 追加序：新增 case 在镜像末尾且保持清单顺序
    tail = [c["id"] for c in mirror_after if isinstance(c, dict) and c.get("id") in new_ids]
    if tail != [it["id"] for it in items]:
        problems.append("新增 case 未按清单顺序追加到镜像末尾: %s" % tail)
    return problems


def run(plan_path, db_path=DEFAULT_DB, mirror_path=DEFAULT_MIRROR, apply=False):
    """返回退出码 0/1/2。所有写操作只在 apply=True 时发生。"""
    try:
        plan = load_plan(plan_path)
    except (OSError, ValueError) as e:
        print("清单错误:", e)
        return 1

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
        for cid, why in skipped:
            print("  [skip] %s %s" % (cid, why))
        print("[校验] %d 项待写，%d 项已存在跳过，%d 项拒绝%s" %
              (len(items), len(skipped), len(errors), "，整批中止" if errors else ""))
        if errors:
            return 1
        if not items:
            print("（全部已存在，无需写盘）")
            return 0

        if not apply:
            for it in items:
                m = it["case"].get("metrics") or {}
                print("  (干跑) + %-16s %-10s %s%s" %
                      (it["id"], it["case"].get("status", ""),
                       str(m.get("headline", ""))[:52],
                       "  [证据:%s]" % it["evidence"] if it["evidence"] else ""))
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
        except Exception as e:                     # noqa: BLE001 - 单条失败整批回滚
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
    ap = argparse.ArgumentParser(description="批量造新 case（默认干跑，--apply 才写）")
    ap.add_argument("--in", dest="inp", required=True, help="清单 JSON 路径")
    ap.add_argument("--apply", action="store_true", help="写盘（默认只干跑）")
    ap.add_argument("--db", default=DEFAULT_DB, help="ledger.db 路径（测试可注入）")
    ap.add_argument("--mirror", default=DEFAULT_MIRROR, help="cases.json 路径（测试可注入）")
    a = ap.parse_args(argv)
    return run(a.inp, db_path=a.db, mirror_path=a.mirror, apply=a.apply)


if __name__ == "__main__":
    sys.exit(main())
