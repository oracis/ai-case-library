#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""公众号 100001068 原位改稿：把 635 字模板薄稿换成本地 2752 字深度稿。

为什么原位覆盖而不另起新稿
--------------------------
用户 11-08 裁定：草稿箱有旧稿就在旧稿上改再发，不许另起新稿。
FIFO 最久一条就是这篇（2026-10-25 01:13），标题、封面、摘要都留在平台，
只换正文节点， safest 一条链路。

为什么不用「本地母版」当新正文
------------------------------
`out/articles/ai-math-solver.html` 是 10-25 的模板薄稿（561 中文字），
数字还是旧队列快照（MRR $365 / 累计 $27,568），又有「按 MRR 除以订阅数
折算客单价 $7.3」这种模型除法（违反「不让模型做除法」红线）。
新稿在 `drafts/deep/ai-math-solver.md`，数字全部回源 case_library 实测口径
（MRR $348 / 累计 $27,892 / 49 户，同步日 2026-10-14），去掉折算客单价。

栏目头尾
--------
md2wechat 产物带一个 h1（新标题）和栏目头尾（「拆解海外 · 第 70 篇」开头、
「— 万物解释者 · 拆解海外 —」结尾）。平台草稿的标题单独存在标题节点，
正文里再放一遍 h1 会重复 ⇒ 注入前剥掉 h1，保留栏目头尾。

验收（不认 code=0 / 按钮点到了）
--------------------------------
① 页内：注入后正文 innerText 字数 ≥2000，且 348 出现、旧值 27,568 不出现；
② 保存：点「保存为草稿」后 URL 带 appmsgid=100001068（没变成新草稿）；
③ 独立回读：另起 tab 用 `read_draft_body` 重开草稿页读落库正文，
   首段/末段/字数/口径四项全中 ⇒ PASS；
④ 草稿总数前后不变（box 里还是那些条，不许多出新稿）。

用法
----
    python -X utf8 scripts/_oneoff/rewrite_wx_ai_math_20261201.py          # 干跑
    python -X utf8 scripts/_oneoff/rewrite_wx_ai_math_20261201.py --go     # 真改
"""
import argparse
import html as H
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import wechat_publish as wp                                   # noqa: E402
import wechat_fifo as WF                                      # noqa: E402
import wechat_sync as WS                                      # noqa: E402

AID = "100001068"
NEW_HTML = os.path.join(ROOT, "out", "wechat", "ai-math-solver-deep.html")
BACKUP = os.path.join(ROOT, "tmp", "wx_ai_math_original_body.html")
EXPECT_TITLE = "AI Math Solver+：AI数学解题工具，为师生、家长和数学爱好者提供即时解决方案"

MUST_HAVE = ["拆解海外 · 第 70 篇", "MRR $348", "$27,892", "49 户", "2026-10-14",
             "我的判断", "— 万物解释者 · 拆解海外 —"]
MUST_GONE = ["27,568", "$7.3", "客单价为"]


def body_html():
    raw = open(NEW_HTML, encoding="utf-8").read()
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    raw = re.sub(r"<h1[^>]*>.*?</h1>", "", raw, flags=re.S)
    return raw.strip()


def cn(text):
    return len(re.findall(r"[\u4e00-\u9fff]", text or ""))


def norm(text):
    return re.sub(r"\s+", "", text or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()

    new_html = body_html()
    new_text = H.unescape(re.sub(r"<[^>]+>", " ", new_html))
    print("[new] 中文字=%d bytes=%d" % (cn(new_text), len(new_html)))
    miss = [w for w in MUST_HAVE if w not in new_text]
    bad = [w for w in MUST_GONE if w in new_text]
    if miss or bad:
        raise SystemExit("✗ 新稿自检失败：miss=%s bad=%s" % (miss, bad))
    print("[new] 口径自检 PASS（348/27,892/49 户/时点/栏目头尾齐全，旧值已清）")

    drafts, pubs, cdp, tok = WF.read_remote(9222)
    if AID not in drafts:
        raise SystemExit("✗ 草稿箱里没有 %s" % AID)
    title = drafts[AID].get("title") or EXPECT_TITLE
    n0 = len(drafts)
    print("[remote] 草稿数=%d title=%s" % (n0, title))

    old = wp.read_draft_body(cdp, tok, AID, expect_title=title)
    if not os.path.exists(BACKUP):
        open(BACKUP, "w", encoding="utf-8").write(old)
    print("[old] 中文字=%d HEAD=%s" % (cn(old), old[:40].replace("\n", " ")))

    if not a.go:
        print("(干跑) 真改命令：python -X utf8 scripts/_oneoff/rewrite_wx_ai_math_20261201.py --go")
        return 0

    # 开编辑页 → 注入正文 → 保存
    tid = wp._open_draft_editor(cdp, AID, tok, strict=True)
    try:
        r = wp._set_body(cdp, new_html, min_len=2000)
        print("[inject] %s" % r)
        if not str(r).startswith(("API_OK", "FALLBACK_OK")):
            raise RuntimeError("正文注入失败：%s" % r)
        time.sleep(1)
        page_len = wp._body_len(cdp)
        print("[page] 正文字数=%d" % page_len)
        if page_len < 2000:
            raise RuntimeError("页内字数不足 2000：%d" % page_len)
        click = wp._click_by_text(cdp, "保存为草稿")
        print("[save] %s" % click)
        if not str(click).startswith("CLICKED"):
            raise RuntimeError("保存按钮点击失败：%s" % click)
        time.sleep(5)
    finally:
        try:
            cdp.close_target(tid)
        except Exception:
            pass

    # 独立回读：另起 tab，只信服务端落库状态
    got = wp.read_draft_body(cdp, tok, AID, expect_title=title, settle=20)
    g = norm(got)
    checks = {
        "字数≥2000": cn(got) >= 2000,
        "栏目头": norm("拆解海外 · 第 70 篇") in g,
        "栏目尾": norm("— 万物解释者 · 拆解海外 —") in g,
        "新MRR": norm("MRR $348") in g,
        "新累计": norm("$27,892") in g,
        "49户": norm("49 户") in g,
        "时点": "2026-10-14" in g,
        "判断节": norm("我的判断") in g,
        "旧累计清": norm("27,568") not in g,
        "模型客单价清": norm("客单价为") not in g,
        "旧365不残留": norm("MRR $365") not in g,
    }
    print("[readback] 中文字=%d HEAD=%s TAIL=%s" % (cn(got), got[:50], got[-60:]))
    for k, v in checks.items():
        print("  %-14s %s" % (k, "PASS" if v else "FAIL"))

    # 草稿总数：保存不应多出一条
    drafts2, _ = WS.fetch_draft_remote(cdp, tok)
    n1 = len(drafts2)
    print("[remote] 草稿数 %d -> %d" % (n0, n1))
    checks["草稿数不变"] = (n0 == n1)
    ok = all(checks.values())
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
