#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""入库链路护栏：确定性黄金对拍（collect_pages 选页 / 起草守卫）+ 相关单测 + 棘轮上限。

用法：
  python -X utf8 perf/ingest/guard_ingest.py            # 全部
  python -X utf8 perf/ingest/guard_ingest.py --golden   # 只验黄金哈希
  python -X utf8 perf/ingest/guard_ingest.py --tests    # 只跑单测
  python -X utf8 perf/ingest/guard_ingest.py --ratchet  # 只验棘轮
  python -X utf8 perf/ingest/guard_ingest.py --write-golden  # 基线版本落黄金（仅初始化时用）
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

GOLDEN = os.path.join(HERE, "golden_ingest.json")
CEIL = os.path.join(HERE, "ceilings.json")

TESTS = [
    "scripts.test_ai_verify",
    "scripts.test_draft_case_text",
    "scripts.test_verify_rules",
    "scripts.test_fetch_tm_md",
    "scripts.test_ingest_fast",
]
# 已知与本轮无关的存量红（真实数据口径漂移，非本轮引入）：
#   test_triage.RealData.test_判归档的都没数字 —— 现实数据 autoreels 被判归档且带数字
KNOWN_RED = ["test_判归档的都没数字"]


def _sha(obj):
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _collect_scenarios():
    """用假网络跑 collect_pages 的两个确定性场景：返回 {name: {sha, used, pages}}。

    假网络：fetch/search/render 固定返回，不联网；只验「选哪些页、什么顺序」。
    """
    import ai_verify as A

    orig = (A.fetch_text, A.search, A.render_page, A.build_queries,
            A.trustmrr_discovery)
    out = {}
    try:
        A.trustmrr_discovery = lambda force=False: {}
        A.build_queries = lambda c: ["q1", "q2"]

        # 场景 A：已知地址 1 页成功 + 1 页常规抓取失败走渲染兜底；搜索补 3 页（含垃圾域名与失败页）
        cand = {"id": "demo1", "name": "Demo One",
                "source_url": "https://trustmrr.com/startup/demo1",
                "website": "https://demo1.example/",
                "metrics": {"headline": "MRR $1,000"}}
        fetch_map = {
            "https://trustmrr.com/startup/demo1.md": "# Demo\n" + "x" * 400,
            "https://demo1.example/": None,
            "https://good.example/a": "a" * 400,
            "https://good.example/b": None,
            "https://good.example/c": "c" * 400,
            "https://good.example/d": "d" * 400,
        }
        render_map = {"https://demo1.example/": "rendered " + "r" * 400}
        search_map = {
            "q1": ["https://junk.zhihu.com/q", "https://good.example/a",
                   "https://good.example/b"],
            "q2": ["https://good.example/c", "https://good.example/d"],
        }
        A.fetch_text = lambda u, cap=6000: fetch_map.get(u)
        A.render_page = lambda u, timeout=40, budget_ms=8000: render_map.get(u)
        A.search = lambda q, per_query=6: list(search_map.get(q, []))
        pages, used = A.collect_pages(cand, max_pages=5)
        out["mixed"] = {"sha": _sha([pages, used]), "used": used,
                        "pages": len(pages)}

        # 场景 B：已知地址 2 页都成功、max_pages=2 → 不该再搜索
        cand2 = {"id": "demo2", "name": "Demo Two",
                 "source_url": "https://trustmrr.com/startup/demo2",
                 "website": "https://demo2.example/",
                 "metrics": {"headline": "x"}}
        fetch_map2 = {
            "https://trustmrr.com/startup/demo2.md": "# Demo2\n" + "y" * 400,
            "https://demo2.example/": "z" * 400,
        }
        searched = []
        A.fetch_text = lambda u, cap=6000: fetch_map2.get(u)
        A.render_page = lambda u, timeout=40, budget_ms=8000: None
        A.search = lambda q, per_query=6: (searched.append(q), [])[1]
        pages2, used2 = A.collect_pages(cand2, max_pages=2)
        out["known_enough"] = {"sha": _sha([pages2, used2, searched]),
                               "used": used2, "pages": len(pages2),
                               "searched": list(searched)}
    finally:
        (A.fetch_text, A.search, A.render_page, A.build_queries,
         A.trustmrr_discovery) = orig
    return out


def _guard_scenarios():
    """起草守卫纯函数：facts_card / extract_numbers / validate / scrub_wording 的确定性输出。"""
    import draft_case_text as DC

    summary = {
        "slug": "demo", "cur_mrr": 1200, "rev_30d": 950.0, "all_time": 24000.0,
        "rev_24h": 0.0, "rev_7d": 150.0, "mrr_growth": "+3.2%（近 30 天）",
        "active_subs": 0, "provider": "Stripe", "revenue_synced": "2026-11-05",
        "description": "Demo product does one thing.",
    }
    md = ("# Demo\n\n## Monthly revenue timeline\n\n"
          "| Month | Revenue |\n|---|---|\n| 2026-09 | $1,100 |\n| 2026-10 | $1,200 |\n\n"
          "## Related TrustMRR Pages\n- related\n")
    card = DC.facts_card("demo", summary, md)
    src = DC.extract_numbers(card)
    data = {
        "one_liner": "一个案例：MRR $1,200。",
        "what_it_does": "演示产品，当前 MRR $1,200。",
        "how_it_makes_money": "订阅收入。",
        "verdict": "它卖的是确定性。",
        "why_it_works": ["月收入 $1,100 到 $1,200，说明需求稳定"],
        "playbook": ["把定价写在官网页面上"],
        "signals": ["收入记录在档案里"],
        "uncertain": ["团队规模未公开"],
        "fabricated": 999,
    }
    data2, scrubbed = DC.scrub_wording(dict(data))
    problems = DC.validate(data2, src, summary)
    return {
        "card_sha": _sha(card),
        "src_numbers_sha": _sha(sorted(src)),
        "scrub_sha": _sha([data2, scrubbed]),
        "problems": problems,
    }


def build_golden():
    return {"collect": _collect_scenarios(), "draft_guard": _guard_scenarios()}


def check_golden():
    with open(GOLDEN, encoding="utf-8") as f:
        want = json.load(f)
    got = build_golden()
    bad = []
    for name, w in want["collect"].items():
        g = got["collect"].get(name) or {}
        if g.get("sha") != w.get("sha"):
            bad.append("collect/" + name)
    for k, v in want["draft_guard"].items():
        if got["draft_guard"].get(k) != v:
            bad.append("draft_guard/" + k)
    print("[golden] collect 场景 %d 个 + draft_guard %d 项：%s" % (
        len(want["collect"]), len(want["draft_guard"]),
        "全部一致" if not bad else "不一致：" + ",".join(bad)))
    return not bad


def check_tests():
    cmd = [sys.executable, "-X", "utf8", "-m", "unittest"] + TESTS
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = (r.stderr or r.stdout or "").strip().splitlines()[-6:]
    print("[tests] rc=%d" % r.returncode)
    for ln in tail:
        print("   " + ln)
    return r.returncode == 0


def check_ratchet():
    if not os.path.exists(CEIL):
        print("[ratchet] 无 ceilings.json，跳过")
        return True
    with open(CEIL, encoding="utf-8") as f:
        ceil = json.load(f)
    last = os.path.join(HERE, "last_bench.json")
    if not os.path.exists(last):
        print("[ratchet] 无 last_bench.json，跳过")
        return True
    with open(last, encoding="utf-8") as f:
        cur = json.load(f)
    bad = []
    for stage, lim in (ceil.get("total_s") or {}).items():
        got = ((cur.get("results") or {}).get(stage) or {}).get("total_s")
        if got is None:
            continue
        if got > float(lim):
            bad.append("%s %.2fs > %.2fs" % (stage, got, float(lim)))
        else:
            print("[ratchet] %s %.2fs <= %.2fs OK" % (stage, got, float(lim)))
    if bad:
        print("[ratchet] 超上限：" + "；".join(bad))
    return not bad


def main():
    ap = argparse.ArgumentParser(description="入库链路护栏")
    ap.add_argument("--golden", action="store_true")
    ap.add_argument("--tests", action="store_true")
    ap.add_argument("--ratchet", action="store_true")
    ap.add_argument("--write-golden", action="store_true")
    args = ap.parse_args()
    if args.write_golden:
        g = build_golden()
        with open(GOLDEN, "w", encoding="utf-8", newline="\n") as f:
            json.dump(g, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        print("golden written:", GOLDEN)
        return 0
    which = args.golden or args.tests or args.ratchet
    ok = True
    if not which or args.golden:
        ok = check_golden() and ok
    if not which or args.tests:
        ok = check_tests() and ok
    if not which or args.ratchet:
        ok = check_ratchet() and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
