#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集（获取源数据）护栏：确定性黄金对拍 + 相关单测 + 棘轮上限。

黄金对拍（不联网、假网络）：
  · hn        harvest_hn 多查询 → 串行(开关=1) vs 并发 输出逐字节一致
  · ih        harvest_indiehackers 列表+详情 → 串行 vs 并发 输出一致
  · trustmrr  harvest_trustmrr(/api/ai + discovery) → 串行 vs 并发 输出一致
  · enrich    enrich_added 滑动窗口 → 串行 vs 并发 选中集合/字段一致
  · main      main(--source all) 全流水线（五源假数据）→ inbox.json 字节一致
场景输出的 sha256 记进 perf/harvest/golden_harvest.json；任何漂移即 FAIL。

单测：test_harvest_sources.py（脚本式）、test_harvest_fast、test_fetch_tm_md、
      test_independent_source、test_daily_harvest。

棘轮：读 perf/harvest/last_bench.json（bench_harvest + bench_fetch_tm_md 的
      最近实测总耗时）对 ceilings.json 的 total_s 上限，只许更快。
      基线：harvest --source all 串行 160–162s；fetch_tm_md 40 条串行 40.1s。

用法：
  python -X utf8 perf/harvest/guard_harvest.py            # 对拍 + 单测 + 棘轮
  python -X utf8 perf/harvest/guard_harvest.py --golden   # 重新生成黄金快照
  python -X utf8 perf/harvest/guard_harvest.py --golden-only
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
HERE = os.path.join(ROOT, "perf", "harvest")
GOLDEN = os.path.join(HERE, "golden_harvest.json")
CEILINGS = os.path.join(HERE, "ceilings.json")
LAST_BENCH = os.path.join(HERE, "last_bench.json")
sys.path.insert(0, SCRIPTS)
import harvest as H  # noqa: E402


def _sha(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _serial_env(on):
    return {"CASE_LIB_HARVEST_SERIAL": "1" if on else "0",
            "CASE_LIB_HARVEST_WORKERS": "6", "CASE_LIB_TM_WORKERS": "4"}


def scen_hn(serial):
    def fake_http(url, **kw):
        if "numericFilters" in url:
            return {"hits": [{"title": "Hot AI – ship", "url": "https://h.example",
                              "points": 31, "objectID": "2", "created_at": "2026-12-18"}]}
        if "query=" in url:
            q = url.split("query=")[1].split("&")[0]
            return {"hits": [{"title": "%s Tool – make money" % q,
                              "story_text": "we hit mrr revenue",
                              "url": "https://q.example/%s" % q, "points": 5,
                              "objectID": "q-" + q[:4], "created_at": "2026-12-18"}]}
        return {"hits": [{"title": "New AI – launched", "url": "https://n.example",
                          "points": 3, "objectID": "1", "created_at": "2026-12-18"}]}

    with mock.patch.dict(os.environ, _serial_env(serial), clear=False), \
            mock.patch.object(H, "http_json", fake_http):
        items = H.harvest_hn(10, ["MRR", "ARR", "bootstrapped"])
    return items


def scen_ih(serial):
    listing = ('<a href="/product/alpha">a</a>'
               '<a href="/product/beta">b</a>'
               '<a href="/product/gamma">c</a>')
    pages = {
        "https://www.indiehackers.com/products?sorting=highest-revenue": listing,
        "https://www.indiehackers.com/products": listing,
    }

    def prod(name, slug):
        return ('<html><head><title>%s - Indie Hackers</title>'
                '<meta name="description" content="desc"></head><body>'
                '<a class="product-metrics__stat product-metrics__stat--revenue" href="/x">'
                '<span class="product-metrics__stat-number">$120</span>'
                '<span class="product-metrics__stat-unit">mo</span></a>'
                '<p>We reached $5,000 MRR in about five months.</p></body></html>' % name)

    def fake_fetch(url, timeout=30):
        if "/product/" in url:
            s = url.rsplit("/", 1)[-1]
            return prod("Name " + s, s)
        return pages[url]

    with mock.patch.dict(os.environ, _serial_env(serial), clear=False), \
            mock.patch.object(H, "_fetch_html", fake_fetch), \
            mock.patch.object(H.time, "sleep", lambda s: None):
        items = H.harvest_indiehackers(3, persist=False)
    return items


def scen_tm(serial):
    def rec(slug):
        return {"name": slug.upper(), "one_liner": "x", "url": "https://trustmrr.com/startup/" + slug,
                "website": "https://%s.example" % slug, "points": 0, "comments": 0,
                "created_at": "2026-12-18", "_blob": "verified revenue mrr",
                "_origin": "trustmrr", "_verified_rank": True,
                "_api": {"slug": slug, "mrr": 500, "revenue_last30d": 500,
                         "revenue_total": 5000}}

    api = [rec("one"), rec("two")]
    disc = [rec("two"), rec("three"), rec("four")]
    with mock.patch.dict(os.environ, _serial_env(serial), clear=False), \
            mock.patch.object(H, "harvest_trustmrr_api", lambda limit: list(api)), \
            mock.patch.object(H, "harvest_trustmrr_discovery", lambda limit: list(disc)):
        items = H.harvest_trustmrr(4)
    return [[x["name"], x["_api"]["slug"]] for x in items]


def scen_enrich(serial):
    pairs = [({"harvest_source": "hn", "hn_id": str(i), "metrics": {}}, 0)
             for i in range(1, 8)]
    pairs += [({"harvest_source": "trustmrr", "trustmrr_slug": "s%d" % i, "metrics": {}}, 0)
              for i in range(1, 8)]

    def f_hn(oid, top_n=5, max_chars=1000):
        return ("body " + oid) if int(oid) in {1, 3, 4, 7} else ""

    def f_tm(slug):
        return ({"freshness": "2026-12-25T00:00:00Z", "provenance": "p " + slug,
                 "x_followers": "9"} if slug in {"s1", "s3", "s4", "s6"} else {})

    with mock.patch.dict(os.environ, _serial_env(serial), clear=False), \
            mock.patch.object(H, "fetch_hn_comments", f_hn), \
            mock.patch.object(H, "fetch_trustmrr_md", f_tm), \
            mock.patch.object(H.time, "sleep", lambda s: None):
        H.enrich_added(pairs, hn_comments=2, trustmrr_md=3)
    return [dict(c) for c, _p in pairs]


def scen_main(serial):
    tmp = tempfile.mkdtemp(prefix="guard_harvest_main_")
    orig_dir = H.DATA_DIR
    orig_srcs = (H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt,
                 H.harvest_trustmrr, H.harvest_trustmrr_sitemap)
    try:
        H.DATA_DIR = tmp

        def f_hn(limit, keywords):
            return [{"name": "HN One", "one_liner": "we hit mrr", "url": "https://hn.example/1",
                     "points": 5, "comments": 1, "created_at": "2026-12-18",
                     "object_id": "11", "_blob": "HN One mrr revenue", "_origin": "hn"}]

        def f_ih(limit, delay=1.5, refresh_slugs=False, persist=True, breadth=False,
                 budget=None):
            return [{"name": "IH One", "one_liner": "自报 mrr", "url": "https://ih.example/1",
                     "website": "https://ih.example", "points": 0, "comments": 0,
                     "created_at": "2026-12-18", "_blob": "IH One mrr revenue",
                     "_origin": "indiehackers",
                     "_ih": {"slug": "ih-one", "revenue": 100, "revenue_raw": "$100 / mo",
                             "period": "mo", "posts": "2", "website": "https://ih.example",
                             "story": "we hit $100 MRR", "headline": "自报收入 $100 / mo",
                             "calib": "", "note": "自报，需交叉核对。"}}]

        def f_ph(limit, token):
            return []

        def f_tm(limit):
            return [{"name": "TM One", "one_liner": "api",
                     "url": "https://trustmrr.com/startup/tm1", "website": "https://tm1.example",
                     "points": 0, "comments": 0, "created_at": "2026-12-18",
                     "_blob": "TM One mrr verified revenue", "_origin": "trustmrr",
                     "_verified_rank": True,
                     "_api": {"slug": "tm1", "mrr": 900, "revenue_last30d": 900,
                              "revenue_total": 9000}}]

        def f_tms(limit, budget=100, dry_run=False, seeds_file=None):
            return [{"name": "TM Site One", "one_liner": "md",
                     "url": "https://trustmrr.com/startup/tms1",
                     "website": "https://tms1.example", "points": 0, "comments": 0,
                     "created_at": "2026-12-18", "_blob": "TM Site One mrr verified revenue",
                     "_origin": "trustmrr", "_verified_rank": False,
                     "_api": {"slug": "tms1", "mrr": 800, "revenue_last30d": 800,
                              "revenue_total": 8000}}]

        H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt = f_hn, f_ih, f_ph
        H.harvest_trustmrr, H.harvest_trustmrr_sitemap = f_tm, f_tms
        old_argv = sys.argv
        env = _serial_env(serial)
        try:
            sys.argv = ["harvest.py", "--source", "all", "--limit", "5",
                        "--hn-comments", "0", "--trustmrr-md", "0"]
            with mock.patch.dict(os.environ, env, clear=False), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = H.main()
        finally:
            sys.argv = old_argv
        with open(os.path.join(tmp, "inbox.json"), "rb") as f:
            inbox_raw = f.read()
        return {"rc": rc, "inbox_sha": hashlib.sha256(inbox_raw).hexdigest()[:16],
                "n": len(json.loads(inbox_raw))}
    finally:
        H.DATA_DIR = orig_dir
        (H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt,
         H.harvest_trustmrr, H.harvest_trustmrr_sitemap) = orig_srcs
        shutil.rmtree(tmp, ignore_errors=True)


def scen_main_enrich(serial):
    """main 全流水线 **带补富**（hn-comments/trustmrr-md > 0）的字节对拍。

    与 scen_main 的区别：预算 > 0 会走流式补富（HN 逐查询喂、TM 源返回即喂、
    主流程按 id/slug 回填）。串行走 enrich_added（counts 跳过 0 讨论）。
    假数据里特意埋了跨源同名冲突（HN 与 TM 各有一条 "Dup Product"）——
    流式补富的超取 BUFFER 必须把它吸收掉，选中集合才与串行逐字一致。
    """
    tmp = tempfile.mkdtemp(prefix="guard_harvest_main_enrich_")
    orig_dir = H.DATA_DIR
    orig_srcs = (H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt,
                 H.harvest_trustmrr, H.harvest_trustmrr_sitemap)
    try:
        H.DATA_DIR = tmp

        def hn_item(name, oid, comments):
            return {"name": name, "one_liner": "we hit mrr",
                    "url": "https://hn.example/%s" % oid,
                    "points": 5, "comments": comments,
                    "created_at": "2026-12-18",
                    "object_id": oid, "_blob": "%s mrr revenue" % name,
                    "_origin": "hn"}

        def tm_item(name, slug, rank=True):
            return {"name": name, "one_liner": "api",
                    "url": "https://trustmrr.com/startup/" + slug,
                    "website": "https://%s.example" % slug,
                    "points": 0, "comments": 0, "created_at": "2026-12-18",
                    "_blob": "%s mrr verified revenue" % name,
                    "_origin": "trustmrr", "_verified_rank": rank,
                    "_api": {"slug": slug, "mrr": 900, "revenue_last30d": 900,
                             "revenue_total": 9000}}

        def f_hn(limit, keywords):
            return [hn_item("HN Alpha", "11", 2),
                    hn_item("HN Zero", "12", 0),
                    hn_item("Dup Product", "13", 3)]

        def f_ih(limit, delay=1.5, refresh_slugs=False, persist=True,
                 breadth=False, budget=None):
            return [{"name": "IH One", "one_liner": "自报 mrr",
                     "url": "https://ih.example/1",
                     "website": "https://ih.example", "points": 0,
                     "comments": 0, "created_at": "2026-12-18",
                     "_blob": "IH One mrr revenue", "_origin": "indiehackers",
                     "_ih": {"slug": "ih-one", "revenue": 100,
                             "revenue_raw": "$100 / mo", "period": "mo",
                             "posts": "2", "website": "https://ih.example",
                             "story": "we hit $100 MRR",
                             "headline": "自报收入 $100 / mo",
                             "calib": "", "note": "自报，需交叉核对。"}}]

        def f_ph(limit, token):
            return []

        def f_tm(limit):
            return [tm_item("TM One", "tm1"),
                    tm_item("Dup Product", "dup"),
                    tm_item("TM Two", "tm2")]

        def f_tms(limit, budget=100, dry_run=False, seeds_file=None):
            return [tm_item("TM Site One", "tms1", rank=False),
                    tm_item("TM Three", "tms3", rank=False)]

        H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt = f_hn, f_ih, f_ph
        H.harvest_trustmrr, H.harvest_trustmrr_sitemap = f_tm, f_tms
        old_argv = sys.argv
        env = _serial_env(serial)
        try:
            sys.argv = ["harvest.py", "--source", "all", "--limit", "5",
                        "--hn-comments", "2", "--trustmrr-md", "3"]
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(H, "fetch_hn_comments",
                                      lambda oid, top_n=5, max_chars=1000:
                                      ("comment for " + oid)
                                      if oid in {"11", "13"} else ""), \
                    mock.patch.object(H, "fetch_trustmrr_md",
                                      lambda slug, timeout=25:
                                      {"freshness": "2026-12-25T00:00:00Z",
                                       "provenance": "p " + slug,
                                       "x_followers": "9"}
                                      if slug in {"tm1", "dup", "tm2",
                                                  "tms1", "tms3"} else {}), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = H.main()
        finally:
            sys.argv = old_argv
        with open(os.path.join(tmp, "inbox.json"), "rb") as f:
            inbox_raw = f.read()
        return {"rc": rc, "inbox_sha": hashlib.sha256(inbox_raw).hexdigest()[:16],
                "n": len(json.loads(inbox_raw))}
    finally:
        H.DATA_DIR = orig_dir
        (H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt,
         H.harvest_trustmrr, H.harvest_trustmrr_sitemap) = orig_srcs
        shutil.rmtree(tmp, ignore_errors=True)


SCENARIOS = {"hn": scen_hn, "ih": scen_ih, "trustmrr": scen_tm,
             "enrich": scen_enrich, "main": scen_main,
             "main_enrich": scen_main_enrich}


def build_golden():
    out = {}
    for name, fn in SCENARIOS.items():
        ser = fn(True)
        par = fn(False)
        if _sha(ser) != _sha(par):
            raise SystemExit("[golden] 场景 %s：串行与并发输出不一致！" % name)
        out[name] = _sha(ser)
    with open(GOLDEN, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"scenarios": out}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("[golden] 写入 %s：%d 场景（串行==并发）" % (GOLDEN, len(out)))


def check_golden():
    if not os.path.exists(GOLDEN):
        print("[golden] 缺黄金快照，先跑 --golden")
        return False
    want = json.load(open(GOLDEN, encoding="utf-8")).get("scenarios") or {}
    bad = []
    for name, fn in SCENARIOS.items():
        ser = fn(True)
        par = fn(False)
        a, b, w = _sha(ser), _sha(par), want.get(name)
        ok = (a == b == w)
        print("  %-9s serial=%s parallel=%s golden=%s %s"
              % (name, a, b, w, "OK" if ok else "MISMATCH"))
        if not ok:
            bad.append(name)
    print("[golden] %d 场景：%s" % (len(SCENARIOS), "全部一致" if not bad else "失败 " + ",".join(bad)))
    return not bad


TESTS = [
    ("script", "scripts/test_harvest_sources.py"),
    ("unittest", "scripts.test_harvest_fast"),
    ("unittest", "scripts.test_fetch_tm_md"),
    ("unittest", "scripts.test_independent_source"),
    ("script", "scripts/test_daily_harvest.py"),
]


def check_tests():
    py = sys.executable
    bad = []
    total = 0
    for kind, target in TESTS:
        if kind == "script":
            p = subprocess.run([py, "-X", "utf8", os.path.join(ROOT, target)],
                               cwd=ROOT, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=300)
            ok = p.returncode == 0 and "全部通过" in (p.stdout or "")
            m = [ln for ln in (p.stdout or "").splitlines() if "全部通过" in ln]
            print("  %-34s %s" % (target, (m[-1].strip() if m else "rc=%d" % p.returncode)
                                  + (" OK" if ok else " FAIL")))
            if not ok:
                bad.append(target)
        else:
            p = subprocess.run([py, "-X", "utf8", "-m", "unittest", target],
                               cwd=ROOT, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=300)
            err = p.stderr or ""
            import re as _re
            mm = _re.search(r"Ran (\d+) tests", err)
            n = int(mm.group(1)) if mm else 0
            total += n
            ok = p.returncode == 0
            print("  %-34s Ran %d tests %s" % (target, n, "OK" if ok else "FAIL"))
            if not ok:
                bad.append(target)
    print("[tests] %s（unittest 合计 %d 项）" % ("全部通过" if not bad else "失败 " + ",".join(bad), total))
    return not bad


def check_ratchet():
    if not (os.path.exists(CEILINGS) and os.path.exists(LAST_BENCH)):
        print("[ratchet] 缺 ceilings.json 或 last_bench.json，跳过")
        return True
    lim = json.load(open(CEILINGS, encoding="utf-8")).get("total_s") or {}
    got = json.load(open(LAST_BENCH, encoding="utf-8"))
    bad = []
    for k, v in lim.items():
        g = got.get(k)
        if g is None:
            bad.append("%s 缺实测值" % k)
            continue
        ok = float(g) <= float(v)
        print("  %-22s 实测 %.2fs <= 上限 %.2fs %s" % (k, float(g), float(v), "OK" if ok else "超限"))
        if not ok:
            bad.append(k)
    print("[ratchet] %s" % ("OK" if not bad else "超限：" + "；".join(bad)))
    return not bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", action="store_true", help="重写黄金快照后再全检")
    ap.add_argument("--golden-only", action="store_true")
    ap.add_argument("--no-tests", action="store_true")
    args = ap.parse_args()
    ok = True
    if args.golden:
        build_golden()
        ok = check_golden() and ok
    else:
        ok = check_golden() and ok
    if args.golden_only:
        return 0 if ok else 1
    if not args.no_tests:
        ok = check_tests() and ok
    ok = check_ratchet() and ok
    print("\n护栏总评：%s" % ("全绿" if ok else "有红项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
