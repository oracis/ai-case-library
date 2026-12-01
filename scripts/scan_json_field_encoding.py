#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全库只读扫描：JSON 字段有没有被双重/多重编码（2026-11-30 固化为常驻工具）。

背景（CHANGELOG #264/#265）：`db.upsert_case()` / `upsert_verification()` 会对
JSON 字段自己 json.dumps 一次。若调用方先把 `SELECT *` 的原始行（字段已是
JSON 字符串）原样回传，或手动 dumps 后再传，就会存成「JSON 字符串套 JSON
字符串」。2026-11-30 campfire 整行 24 字段踩过，靠备份原位修复。

两层判据（互为反向，已负例注入验证，不误判空串 / 普通文本）：

  库层 SQLite —— 查「能不能剥第二层」：
    raw 是库里单元格字符串，once = db.json_field(raw)
    ├─ once 是 str 且 db.json_field(once) != once ⇒ DOUBLE（真嵌套，问题）
    ├─ once 是 str 且再解不变                    ⇒ STR（合法字符串，如 human_read_at=''）
    ├─ once is None                              ⇒ NULL
    └─ 其他（dict/list/bool/num）                ⇒ OBJ（正常）
    只有 DOUBLE 算问题。

  镜像层 cases.json —— 查「该不该是零层」：
    value 是 json.load 后的字段值（本该已是对象/标量）
    ├─ value 是 str 且 db.json_field(value) 得到 dict/list/bool/num ⇒ 污染（问题）
    └─ 其余（value 本身是对象/标量，或解一次仍是 str）⇒ 正常
    镜像里 human_read_at='' 这类字符串字段合法，解一次仍是 str，不算污染。

  同一次错误写法会在两层留下不同症状：库里多包一层（DOUBLE），
  镜像里类型错成字符串（污染）。故扫描必须两层都查，判据不能互用。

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
    python scripts/scan_json_field_encoding.py --self-test        # 两层判据负例自测（不扫库）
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
    """库层四分类：返回 ('DOUBLE'|'STR'|'NULL'|'OBJ', 解一次, 解两次)。"""
    if raw is None:
        return "NULL", None, None
    once = db.json_field(raw)
    if isinstance(once, str):
        twice = db.json_field(once)
        return ("DOUBLE" if twice != once else "STR"), once, twice
    return "OBJ", once, None


def is_double(raw):
    """库层判据：解一次仍是 str 且还能再解出不同值（= classify 为 DOUBLE）。"""
    return classify(raw)[0] == "DOUBLE"


def is_mirror_polluted(value):
    """镜像层判据：值是 str 但解一次得到 dict/list/bool/num ⇒ 镜像污染。

    与 is_double() 互为反向：库查「能不能剥第二层」，镜像查「该不该是零层」。
    镜像里合法的字符串字段（human_read_at=''、普通文本）解一次仍是 str，不算污染。
    """
    if not isinstance(value, str):
        return False
    once = db.json_field(value)
    return once is not None and not isinstance(once, str)


def self_test():
    """两层判据的负例注入——任何一条不符就 rc=1。"""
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
    mirror_cases = [
        # (名称, 镜像里 json.load 后的值, 期望 is_mirror_polluted)
        ("干净 dict（本就是对象）", {"a": 1}, False),
        ("干净 list", [1, 2], False),
        ("干净 bool", True, False),
        ("干净 num", 5, False),
        ("干净字符串字段", "2026-11-30 21:00", False),
        ("干净空串（human_read_at）", "", False),
        ("空串字面量解一次仍是 str", json.dumps(""), False),
        ("污染：dict 存成 str", json.dumps({"a": 1}), True),
        ("污染：list 存成 str", json.dumps([1, 2]), True),
        ("污染：bool 存成 str", json.dumps(True), True),
        ("污染：num 存成 str", json.dumps(5), True),
    ]
    bad = []
    for layer, rows, fn in (("库层", cases, is_double),
                            ("镜像层", mirror_cases, is_mirror_polluted)):
        for name, raw, want in rows:
            got = fn(raw)
            ok = got == want
            print("  %s %s %-26s 期望=%-5s 实测=%s" %
                  ("[OK]" if ok else "[FAIL]", layer, name, want, got))
            if not ok:
                bad.append(layer + "/" + name)
    print("自测：库层 %d/%d、镜像层 %d/%d 通过" %
          (len(cases) - sum(1 for b in bad if b.startswith("库层")), len(cases),
           len(mirror_cases) - sum(1 for b in bad if b.startswith("镜像层")),
           len(mirror_cases)))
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
                    if is_mirror_polluted(v):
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
