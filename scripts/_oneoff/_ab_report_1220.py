# -*- coding: utf-8 -*-
"""汇总 A/B 结果表（读 tmp/_ab_results_1220.json，不写项目数据）。"""
import json, os, statistics as st

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
d = json.load(open(os.path.join(ROOT, "tmp", "_ab_results_1220.json"), encoding="utf-8"))
res = d["results"]


def vals(rows, key, default=0):
    return [r.get(key, default) for r in rows]


def avg(a):
    return round(st.mean(a), 2) if a else 0


def pct(a):
    return "%d%%" % (100 * sum(1 for x in a if x) / len(a)) if a else "-"


print("运行：", d["at"], "耗时", d["elapsed_s"], "s\n")
print("== ① 按节扩写（6 任务/模型，生产同款提示词） ==")
print("模型                         成功   JSON  字数均  字数min ≥520  幽灵数  套话  红线  耗时均  截断")
for m, meta in [(x[0], x) for x in d["models"]]:
    rows = list(res[m]["section"].values())
    if not rows:
        continue
    dts = [r.get("dt", 0) for r in rows]
    print("%-27s %5s %5s %6s %7s %5s %6s %5s %5s %7s %5s" % (
        m, pct([r.get("ok") for r in rows]), pct([r.get("json_ok") for r in rows]),
        avg(vals(rows, "chars")), min(vals(rows, "chars")),
        pct([c >= 520 for c in vals(rows, "chars")]),
        pct([bool(r.get("ghosts")) for r in rows]),
        pct([bool(r.get("deai_words")) for r in rows]),
        pct([bool(r.get("red")) for r in rows]),
        avg(dts), pct([r.get("truncated") for r in rows])))

print("\n== ② 去 AI 味（同一份固定输入，4 节） ==")
print("模型                         成功  套话前→后   幽灵数  数字保留 字数  新增调性问题  红线  耗时")
for m, meta in [(x[0], x) for x in d["models"]]:
    rows = list(res[m]["deai"].values())
    if not rows:
        continue
    r = rows[0]
    if not r.get("ok"):
        print("%-27s ERR %s" % (m, str(r.get("error"))[:80]))
        continue
    print("%-27s %5s   %s→%s   %5s %8s %5s %12s %5s %6s" % (
        m, pct([r.get("parse_ok")]),
        len(r.get("smell_before", [])), len(r.get("smell_after", [])),
        pct([bool(r.get("ghosts"))]), r.get("retain_ratio", 0),
        r.get("chars", 0), len(r.get("tone_new", [])),
        pct([bool(r.get("red"))]), r.get("dt", 0)))

print("\n== ③ 核验（2 条真实候选，同网页原文） ==")
print("模型                         成功  JSON  缺字段  草稿缺必填  编造URL  口径        等级        置信  耗时")
for m, meta in [(x[0], x) for x in d["models"]]:
    rows = list(res[m]["verify"].values())
    if not rows:
        continue
    print("%-27s %5s %5s %7s %11s %8s %-11s %-11s %5s %6s" % (
        m, pct([r.get("ok") for r in rows]), pct([r.get("json_ok") for r in rows]),
        avg([len(r.get("missing_fields", [])) for r in rows]),
        avg([len(r.get("draft_missing", [])) for r in rows]),
        pct([bool(r.get("fabricated_urls")) for r in rows]),
        ",".join(str(r.get("caliber")) for r in rows)[:11],
        ",".join(str(r.get("verification")) for r in rows)[:11],
        avg([r.get("confidence") or 0 for r in rows]),
        avg([r.get("dt", 0) for r in rows])))

print("\n== 逐条异常 ==")
for m in res:
    for kind, rows in res[m].items():
        for tid, r in rows.items():
            notes = []
            if not r.get("ok"):
                notes.append("ERR " + str(r.get("error", ""))[:100])
            if r.get("ghosts"):
                notes.append("幽灵数字 " + str(r["ghosts"][:4]))
            if r.get("red"):
                notes.append("红线 " + str(r["red"][:2]))
            if r.get("truncated"):
                notes.append("截断")
            if r.get("fabricated_urls"):
                notes.append("编造URL " + str(r["fabricated_urls"][:2]))
            if r.get("tone_new"):
                notes.append("调性新增 " + str(r["tone_new"][:2]))
            if notes:
                print("%-27s %-8s %-20s %s" % (m, kind, tid, " | ".join(notes)))
