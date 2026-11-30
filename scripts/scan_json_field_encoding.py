#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全库只读扫描：JSON 字段有没有被双重/多重编码（2026-11-30 固化为常驻工具）。

背景（CHANGELOG #264/#265）：`db.upsert_case()` / `upsert_verification()` 会对
JSON 字段自己 json.dumps 一次。若调用方先把 `SELECT *` 的原始行（字段已是
JSON 字符串）原样回传，或手动 dumps 后再传，就会存成「JSON 字符串套 JSON
字符串」。2026-11-30 campfire 整行 24 字段踩过，靠备份原位修复。

判据（已用负例注入验证，不误判空串 / 普通文本）：
  对库里每个 JSON 字段 raw：
    解一次 v = db.json_field(raw)
    ├─ v 是 str 且再解一次 != v  ⇒ DOUBLE（真嵌套，目标）
    ├─ v 是 str 且再解 == v     ⇒ STR（合法字符串字段，如 human_read_at=''）
    ├─ v 是 None                ⇒ NULL
    └─ 其他                     ⇒ OBJ（dict/list/bool/num，正常）
  只有 DOUBLE 算问题；STR/OBJ/NULL 都是正常形态。

扫描范围：
  · db.case_library          × db.CASE_JSON_FIELDS（24）
  · db.verifications         × (source_kinds/gates/gates_denied/musts/bonus)
  · data/cases.json 镜像      × 同 24 字段（镜像里应已是对象/标量，不该是 str 字面量）

退出码：0 全库干净 / 1 发现双重编码 / 2 库或镜像不可用（证据不足）。
只读：不写库、不写镜像，尊重 LEDGER_DB 环境变量（可指向测试库）。
`--report` 例外：只读库/镜像，但会把报告写到指定文件（不给路径则打 stdout）。

用法::
    python scripts/scan_json_field_encoding.py                    # 全库扫（表格）
    python scripts/scan_json_field_encoding.py --json             # 机器可读
    python scripts/scan_json_field_encoding.py --report           # 完整清单打到 stdout
    python scripts/scan_json_field_encoding.py --report out.txt   # 完整清单写文件
    python scripts/scan_json_field_encoding.py --self-test        # 判据负例自测（不扫库）
"""
import argparse
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db  # noqa: E402

VERIF_JSON_FIELDS = ("source_kinds", "gates", "gates_denied", "musts", "bonus")


def classify(raw):
    """返回 ('DOUBLE'|'STR'|'NULL'|'OBJ'|'ABSENT', 解一次的值, 解两次的值)。"""
    if raw is None:
        return "NULL", None, None
    v = db.json_field(raw)
    if isinstance(v, str):
        v2 = db.json_field(v)
        return ("DOUBLE" if v2 != v else "STR"), v, v2
    if isinstance(v, bool) or isinstance(v, (int, float)) or isinstance(v, (dict, list)):
        return "OBJ", v, None
    return "OBJ", v, None


def is_double(raw):
    """回读判据：解一次后仍是 str 且还能再解出不同值。负例自测覆盖。"""
    v = db.json_field(raw)
    return isinstance(v, str) and db.json_field(v) != v


def self_test():
    """判据本身的负例注入——任何一条不符就 rc=1。"""
    cases = [
        # (名称, raw, 期望 is_double)
        ("干净空串", json.dumps(""), False),
        ("三重编码空串", json.dumps(json.dumps("")), True),
        ("干净普通文本", json.dumps("2026-11-30 21:00"), False),
        ("双重编码文本", json.dumps(json.dumps("2026-11-30 21:00")), True),
        ("干净 dict", json.dumps({"a": 1}), False),
        ("双重编码 dict", json.dumps(json.dumps({"a": 1})), True),
        ("干净 list", json.dumps([1, 2]), False),
        ("双重编码 list", json.dumps(json.dumps([1, 2])), True),
        ("干净 bool", json.dumps(True), False),
        ("双重编码 bool", json.dumps(json.dumps(True)), True),
        ("裸空字符串（非 JSON 字面量）", "", False),
    ]
    bad = []
    for name, raw, want in cases:
        got = is_double(raw)
        ok = got == want
        print("  %s %-24s 期望=%-5s 实测=%s" %
              ("[OK]" if ok else "[FAIL]", name, want, got))
        if not ok:
            bad.append(name)
    print("自测：%d/%d 通过" % (len(cases) - len(bad), len(cases)))
    return 1 if bad else 0


def mirror_path():
    return os.environ.get("CASE_MIRROR") or os.path.join(ROOT, "data", "cases.json")


def main():
    ap = argparse.ArgumentParser(description="全库扫描 JSON 字段双重编码（只读）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 而非表格")
    ap.add_argument("--report", nargs="?", const="", metavar="PATH",
                    help="完整列出双重编码字段（值不截断、不限 30 条）；"
                         "给 PATH 则写文件，不给则打 stdout")
    ap.add_argument("--self-test", action="store_true", help="只跑判据负例自测")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    path = db.current_path()
    if not os.path.isfile(path):
        print("FAIL 库文件不存在：%s" % path)
        return 2
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)
        con.row_factory = sqlite3.Row
        cols_lib = set(r[1] for r in con.execute("pragma table_info(case_library)"))
        cols_ver = set(r[1] for r in con.execute("pragma table_info(verifications)"))
    except sqlite3.Error as exc:
        print("FAIL 读库失败：%s" % exc)
        return 2

    fields_lib = [f for f in db.CASE_JSON_FIELDS if f in cols_lib]
    fields_ver = [f for f in VERIF_JSON_FIELDS if f in cols_ver]
    hits = []
    stats = {"DOUBLE": 0, "STR": 0, "NULL": 0, "OBJ": 0}

    def scan(table, key, field, raw):
        kind, once, twice = classify(raw)
        if kind in stats:
            stats[kind] += 1
        if kind == "DOUBLE":
            hits.append({"table": table, "key": key, "field": field,
                         "raw": str(raw)[:120], "once": str(once)[:120],
                         "twice": str(twice)[:120],
                         "raw_full": raw, "once_full": once, "twice_full": twice})

    for row in con.execute("SELECT * FROM case_library"):
        r = dict(row)
        for f in fields_lib:
            scan("case_library", r.get("id"), f, r.get(f))
    for row in con.execute("SELECT * FROM verifications"):
        r = dict(row)
        for f in fields_ver:
            scan("verifications", r.get("case_id"), f, r.get(f))

    # 镜像：字段应已是 Python 对象；若仍是 JSON 字符串字面量（能解出结构化对象）即污染
    mp = mirror_path()
    mirror_hits = []
    mirror_fields_checked = 0
    if os.path.isfile(mp):
        try:
            data = json.load(open(mp, encoding="utf-8"))
            cases = data["cases"] if isinstance(data, dict) and "cases" in data else data
            for c in cases:
                for f in fields_lib:
                    if f not in c:
                        continue
                    mirror_fields_checked += 1
                    v = c[f]
                    if isinstance(v, str):
                        once = db.json_field(v)
                        # 解一次得到 dict/list/bool/num ⇒ 镜像里本该是对象，却存成字符串
                        if not isinstance(once, str) and once is not None:
                            mirror_hits.append({"case_id": c.get("id"), "field": f,
                                                "value": v[:120], "value_full": v})
        except (OSError, json.JSONDecodeError) as exc:
            print("FAIL 读镜像失败：%s" % exc)
            return 2
    else:
        print("FAIL 镜像不存在：%s" % mp)
        return 2
    con.close()

    total = sum(stats.values())

    if args.report is not None:
        lines = []
        lines.append("JSON 字段双重编码报告")
        lines.append("库：%s" % path)
        lines.append("镜像：%s" % mp)
        lines.append("分类：DOUBLE=%d  STR=%d  NULL=%d  OBJ=%d  合计=%d" %
                     (stats["DOUBLE"], stats["STR"], stats["NULL"], stats["OBJ"], total))
        lines.append("镜像已扫字段 %d 个，污染 %d 个" %
                     (mirror_fields_checked, len(mirror_hits)))
        lines.append("")
        lines.append("=== 双重编码字段（库，完整值）===")
        if hits:
            for n, h in enumerate(hits, 1):
                lines.append("%d. %s / %s / %s" %
                             (n, h["table"], h["key"], h["field"]))
                lines.append("   raw  = %r" % (h["raw_full"],))
                lines.append("   once = %r" % (h["once_full"],))
                lines.append("   twice= %r" % (h["twice_full"],))
        else:
            lines.append("（无）")
        lines.append("")
        lines.append("=== 镜像污染字段（完整值）===")
        if mirror_hits:
            for n, h in enumerate(mirror_hits, 1):
                lines.append("%d. %s / %s" % (n, h["case_id"], h["field"]))
                lines.append("   value = %r" % (h["value_full"],))
        else:
            lines.append("（无）")
        text = "\n".join(lines)
        if args.report:
            with open(args.report, "w", encoding="utf-8", newline="\n") as f:
                f.write(text + "\n")
            print("报告已写：%s（DOUBLE=%d，镜像污染=%d）" %
                  (args.report, len(hits), len(mirror_hits)))
        else:
            print(text)
        return 1 if (hits or mirror_hits) else 0

    if args.json:
        print(json.dumps({"db": path, "mirror": mp, "stats": stats,
                          "total_db_fields": total,
                          "mirror_fields_checked": mirror_fields_checked,
                          "double_encoded": hits, "mirror_polluted": mirror_hits},
                         ensure_ascii=False, indent=2))
    else:
        print("库：%s" % path)
        print("镜像：%s" % mp)
        print("分类：DOUBLE=%d  STR=%d  NULL=%d  OBJ=%d  合计=%d" %
              (stats["DOUBLE"], stats["STR"], stats["NULL"], stats["OBJ"], total))
        print("镜像已扫字段 %d 个，污染 %d 个" % (mirror_fields_checked, len(mirror_hits)))
        for h in hits[:30]:
            print("  [DOUBLE] %s/%s/%s  raw=%s  once=%s" %
                  (h["table"], h["key"], h["field"], h["raw"], h["once"]))
        if len(hits) > 30:
            print("  …另有 %d 条，用 --json 看全量" % (len(hits) - 30))
        for h in mirror_hits[:30]:
            print("  [MIRROR] %s/%s = %s" % (h["case_id"], h["field"], h["value"]))
    return 1 if (hits or mirror_hits) else 0


if __name__ == "__main__":
    sys.exit(main())
