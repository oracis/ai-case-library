#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数字裁定落地：把 ai-math-solver 遗留薄稿产物里的旧队列快照数字，
按 data/cases.json 的实测真值统一刷新（$365→$348 等），并清掉模型除法客单价。

裁定依据（不在本脚本内重新裁定，只落地已定结论）
------------------------------------------------
cases.json metrics.metric_note 原文：
  「实测口径：MRR $348（TrustMRR 从支付网关 API 直读，2026-10-14 同步，
    RevenueCat (API key)）。近 30 天收入 $314、累计 $27,892、付费订阅 49 户。
    ⚠ 队列缓存值是 2026-10-15 采集时的快照（当时 $365），与上述实测不同；
    本条以实测为准。」
$348 = 支付网关 API 直读实测；$365 = 旧缓存快照。12-01 公众号深度稿已按 $348
发表并双回读通过（CHANGELOG #283）。本脚本不动 cases.json / 深度母版 / 已发布正文。

处理范围（6 个遗留薄稿产物，均未被发布路径当作已发稿）
------------------------------------------------------
  out/articles/ai-math-solver.md / .html
  out/toutiao/ai-math-solver/article.html / meta.json
  out/xhs/ai-math-solver/note.md / note.json

替换规则（旧→新，新值一律从 cases.json 真值派生，不让模型做除法）
------------------------------------------------------------
  $365（当前 MRR）   → metrics.mrr                 $348
  $361（近30天收入） → metrics.last_30d_revenue    $314
  $27,568（累计）    → metrics.all_time            $27,892
  50 户（订阅）      → metrics.subscriptions       49 户
  -16.8%（MRR增速）  → metrics.mrr_growth_30d      -4.7%
  客单价 $7.3 整句   → 删除（MRR÷订阅数=模型除法，红线禁写）

保留项（裁定证据，不可删）
------------------------
  「⚠ 队列缓存值是 2026-10-15 采集时的快照（当时 $365），与上述实测不同；
    本条以实测为准。」—— 这里的 $365 是「旧快照是什么」的说明，保留。

用法：
    python -X utf8 scripts/_oneoff/resolve_number_adjudication_20261207.py         # 干跑，只打印 diff
    python -X utf8 scripts/_oneoff/resolve_number_adjudication_20261207.py --go    # 真写盘 + 自检
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

CASE = "ai-math-solver"
KEEP = "（当时 $365）"          # 裁定说明句里的旧值 —— 保护
KEEP_TOKEN = "@@KEEP_OLDSNAP@@"  # 保护期占位符

TARGETS = [
    "out/articles/ai-math-solver.md",
    "out/articles/ai-math-solver.html",
    "out/toutiao/ai-math-solver/article.html",
    "out/toutiao/ai-math-solver/meta.json",
    "out/xhs/ai-math-solver/note.md",
    "out/xhs/ai-math-solver/note.json",
]


def truth():
    cases = json.load(open(os.path.join(ROOT, "data", "cases.json"), encoding="utf-8"))
    c = next((x for x in cases if x.get("id") == CASE), None) if isinstance(cases, list) else cases.get(CASE)
    if not c:
        raise SystemExit(f"✗ cases.json 里找不到 {CASE}")
    m = c["metrics"]
    return {
        "$365": "${:,.0f}".format(m["mrr"]),
        "$361": "${:,.0f}".format(m["last_30d_revenue"]),
        "$27,568": "${:,.0f}".format(m["all_time"]),
        "50 户": "{} 户".format(m["subscriptions"]),
        "-16.8%": "{:+}%".format(m["mrr_growth_30d"]).replace("+", ""),
    }


def unit_price_sentence():
    # 模型除法句：整句删除，保留其后语义通顺
    return "根据MRR和活跃订阅数，客单价为$7.3。"


def convert(text, rep):
    stat = {}
    text = text.replace(KEEP, KEEP_TOKEN)
    up = unit_price_sentence()
    stat["删模型除法客单价句"] = text.count(up)
    text = text.replace(up, "")
    for old, new in rep.items():
        stat[f"{old}→{new}"] = text.count(old)
        text = text.replace(old, new)
    text = text.replace(KEEP_TOKEN, KEEP)
    return text, stat


def verify(text, rep, orig=None):
    """写盘后自检：新值命中、旧值清零（保护句除外）、客单价句清零。

    orig 给定时，只校验原文里出现过的旧值/说明句（小红书稿本就没有完整备注表，
    不要求它凭空多出 $314/$27,892 等新值）。
    """
    probe = text.replace(KEEP, KEEP_TOKEN)
    orig_probe = (orig or text).replace(KEEP, KEEP_TOKEN)
    errs = []
    for old, new in rep.items():
        if old in probe:
            errs.append(f"旧值仍残留: {old}")
        if (orig is None or old in orig_probe) and new not in probe:
            errs.append(f"新值未命中: {new}")
    if unit_price_sentence() in probe:
        errs.append("模型除法客单价句未清除")
    if KEEP in orig_probe and KEEP not in text:
        errs.append("裁定说明句（当时 $365）被误删")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()

    rep = truth()
    print("=== 真值映射（从 cases.json 派生）===")
    for k, v in rep.items():
        print(f"  {k:<10} → {v}")
    print()

    plan = []
    for rel in TARGETS:
        p = os.path.join(ROOT, rel)
        raw = open(p, encoding="utf-8").read()
        new, stat = convert(raw, rep)
        changed = new != raw
        print(f"=== {rel}  {'CHANGED' if changed else 'NO-CHANGE'} ===")
        for k, v in stat.items():
            if v:
                print(f"    {k}: {v}")
        errs = verify(new, rep, orig=raw) if changed else []
        print(f"    自检: {'PASS' if not errs else 'FAIL ' + '; '.join(errs)}")
        if errs:
            raise SystemExit(f"✗ {rel} 自检失败，中止：{errs}")
        plan.append((p, new, changed, raw))

    if not a.go:
        print("\n(干跑) 以上为将发生的替换。真写盘命令：")
        print("  python -X utf8 scripts/_oneoff/resolve_number_adjudication_20261207.py --go")
        return 0

    print("\n=== 写盘 ===")
    for p, new, changed, _ in plan:
        if changed:
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(new)
            print(f"  WROTE {os.path.relpath(p, ROOT)}")

    # 写盘后独立回读（重新从磁盘读，不复用内存 new）
    print("\n=== 写盘后独立回读 ===")
    all_ok = True
    for p, _, changed, orig in plan:
        disk = open(p, encoding="utf-8").read()
        errs = verify(disk, rep, orig=orig)
        ok = not errs
        all_ok &= ok
        print(f"  {'PASS' if ok else 'FAIL'}  {os.path.relpath(p, ROOT)}" + ("" if ok else " :: " + "; ".join(errs)))
    print("\nRESULT:", "PASS" if all_ok else "FAIL")
    return 0 if all_ok else 2


if __name__ == "__main__":
    sys.exit(main())
