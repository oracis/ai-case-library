#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数字裁定落地后的独立回读验证（只读，不写盘）。"""
import json
import os
import sqlite3
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(ROOT)

OLD = ["$365", "$361", "$27,568", "50 户", "-16.8%", "客单价为$7.3"]
NEW = ["$348", "$314", "$27,892", "49 户", "-4.7%"]
KEEP = "（当时 $365）"
FILES = [
    "out/articles/ai-math-solver.md",
    "out/articles/ai-math-solver.html",
    "out/toutiao/ai-math-solver/article.html",
    "out/toutiao/ai-math-solver/meta.json",
    "out/xhs/ai-math-solver/note.md",
    "out/xhs/ai-math-solver/note.json",
]

ok_all = True

print("=== 1. 产物：旧值清零 / 新值命中（裁定说明句里的 $365 保留）===")
for f in FILES:
    s = open(f, encoding="utf-8").read()
    probe = s.replace(KEEP, "@@KEEP@@")
    bad = [o for o in OLD if o in probe]
    keep = (KEEP in s) if "队列缓存值" in s else True
    hit = [n for n in NEW if n in s]
    ok = not bad and keep
    ok_all &= ok
    print("  %s %-24s old残留=%s 裁定说明句=%s 新值命中=%s" % (
        "PASS" if ok else "FAIL", os.path.basename(f), bad,
        "在" if keep else "丢", hit))

print("\n=== 2. 真值源与深度母版未动 ===")
cases = json.load(open("data/cases.json", encoding="utf-8"))
c = next(x for x in cases if x.get("id") == "ai-math-solver")
m = c["metrics"]
print("  cases.json: mrr=%s 30d=%s all=%s subs=%s growth=%s" % (
    m["mrr"], m["last_30d_revenue"], m["all_time"], m["subscriptions"], m["mrr_growth_30d"]))
print("  metric_note 含裁定说明:", "当时 $365" in m["metric_note"])
deep = open("drafts/deep/ai-math-solver.md", encoding="utf-8").read()
print("  深度母版 MRR $348:", "MRR $348" in deep)
print("  深度母版无 MRR $365 当前值:", "MRR $365" not in deep)

print("\n=== 3. 台账标题回读 ===")
d = json.load(open("data/publish_manifest.json", encoding="utf-8"))
t = d["ai-math-solver"]["toutiao"]["title"]
print("  manifest:", t)
c2 = sqlite3.connect("data/ledger.db")
r = c2.execute(
    "SELECT title,state,remote_id FROM platform_posts WHERE case_id='ai-math-solver' AND platform='toutiao'"
).fetchone()
print("  db:", r)
c2.close()
title_ok = "$365" not in t and "$365" not in r[0]
ok_all &= title_ok
print("  标题 $365 清零:", "PASS" if title_ok else "FAIL")

print("\n=== 4. manifest 格式契约（dirty-only，无整本重排）===")
res = subprocess.run(["git", "diff", "--", "data/publish_manifest.json"],
                     capture_output=True, text=True)
chg = [l for l in res.stdout.splitlines()
       if l.startswith(("+", "-")) and not l.startswith(("+++", "---"))]
print("  变更行数:", len(chg), "(期望 2：一删一增)")
for l in chg:
    print("   ", l[:120])
ok_all &= (len(chg) == 2)

print("\n=== 5. 已发布正文未受影响（公众号已发 $348 深度稿依然在产物里）===")
wx = open("out/wechat/ai-math-solver-deep.html", encoding="utf-8").read()
print("  wechat 深度稿 MRR $348:", "$348" in wx, " 无 $365:", "$365" not in wx)

print("\nRESULT:", "PASS" if ok_all else "FAIL")
sys.exit(0 if ok_all else 2)
