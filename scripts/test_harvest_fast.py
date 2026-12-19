#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集（获取源数据）并发化（#352）的安全网：并发路径与串行路径输出逐字一致。

覆盖：
  · HN Algolia 多查询并行 → 命中顺序/去重与串行一致，单查询失败不中断
  · IH 列表页并行、详情页并行 → items 顺序与串行一致（含跳过规则）
  · TrustMRR /api/ai + discovery 并发 → 合并顺序/截断一致
  · enrich_added 并发滑动窗口 → 选中的 HN/TrustMRR 条目集合与串行一致
    （失败跳过、预算只在成功时扣减）；请求数有界 ≤ budget+width
  · main(--source all) 各源并发 → 入队条目顺序一致、输出按源原序
  · fetch_tm_md 并发抓档案 → summary 键顺序/失败清单/计数与串行一致
  · 环境开关：CASE_LIB_HARVEST_SERIAL / CASE_LIB_HARVEST_WORKERS / CASE_LIB_TM_* 解析

用法：python -X utf8 -m unittest scripts.test_harvest_fast
"""
import io
import contextlib
import json
import os
import sys
import tempfile
import shutil
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harvest as H  # noqa: E402
import fetch_tm_md as F  # noqa: E402

# 注意：测试里 patch H.time.sleep / F.time.sleep 会改到全局 time 模块，
# 假函数里用来制造并发重叠的延时必须用真 sleep（否则并发窗口被压没）。
_REAL_SLEEP = time.sleep


def _ih_listing_html(slugs):
    return "<html>" + "".join(
        '<a href="/product/%s">x</a>' % s for s in slugs) + "</html>"


def _ih_product_html(name, slug, revenue=" $120 / mo"):
    return (
        "<html><head><title>%s - Indie Hackers</title>"
        '<meta name="description" content="%s helps founders ship faster.">'
        "</head><body>"
        '<a class="product-metrics__stat product-metrics__stat--revenue" href="/x">'
        '<span class="product-metrics__stat-label">Revenue</span>'
        '<div class="product-metrics__stat-value"><span class="product-metrics__stat-number">%s</span>'
        '<span class="product-metrics__stat-unit">mo</span></div></a>'
        '<a class="product-metrics__stat product-metrics__stat--posts" href="/x">'
        '<span class="product-metrics__stat-number">3</span></a>'
        '<p>We reached $5,000 MRR in about five months of building.</p>'
        "</body></html>" % (name, name, revenue))


class TestSwitches(unittest.TestCase):
    def test_serial_env_turns_off_parallel(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "1"}, clear=False):
            self.assertTrue(H._harvest_serial())
            self.assertEqual(H._parallel_width(10), 0)

    def test_workers_clamped_and_invalid_default(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0",
                                          "CASE_LIB_HARVEST_WORKERS": "999"}, clear=False):
            self.assertEqual(H._harvest_workers(), 16)
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_WORKERS": "abc"}, clear=False):
            self.assertEqual(H._harvest_workers(), H.HARVEST_WORKERS)
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_WORKERS": "1"}, clear=False):
            self.assertEqual(H._parallel_width(10), 0)

    def test_tm_workers_env(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_TM_WORKERS": "10"}, clear=False):
            self.assertEqual(H._tm_workers(), 10)
        with mock.patch.dict(os.environ, {"CASE_LIB_TM_WORKERS": ""}, clear=False):
            self.assertEqual(H._tm_workers(), H.TM_WORKERS)
        with mock.patch.dict(os.environ, {"CASE_LIB_TM_MD_WORKERS": "1"}, clear=False):
            self.assertEqual(F._tm_md_workers(), 1)
        with mock.patch.dict(os.environ, {"CASE_LIB_TM_MD_WORKERS": "8",
                                          "CASE_LIB_HARVEST_SERIAL": "1"}, clear=False):
            self.assertEqual(F._tm_md_workers(), 1, "总开关=1 时退回串行")


class TestHNParallel(unittest.TestCase):
    def _run(self, serial):
        calls = []
        data = {
            "show_new": [{"title": "Alpha AI – ship faster", "url": "https://a.example",
                          "points": 5, "objectID": "1", "created_at": "2026-12-18T01:00:00Z"}],
            "show_hot": [{"title": "Beta AI – do more", "url": "https://b.example",
                          "points": 30, "objectID": "2", "created_at": "2026-12-18T02:00:00Z"}],
        }
        for kw in ("MRR", "ARR", "bootstrapped", "solo founder", "side project",
                   "indie hacker", "my SaaS"):
            data[kw] = [{"title": ("%s Tools – " % kw) + "make money",
                         "story_text": "we hit MRR and revenue",
                         "url": "https://%s.example" % kw.replace(" ", ""),
                         "points": 11, "objectID": "9%s" % len(calls),
                         "created_at": "2026-12-18T03:00:00Z"}]

        def fake_http_json(url, **kw):
            calls.append(url)
            if "numericFilters" in url:
                return {"hits": data["show_hot"]}
            if "query=" in url:
                q = url.split("query=")[1].split("&")[0]
                return {"hits": data[q]}
            return {"hits": data["show_new"]}

        env = {"CASE_LIB_HARVEST_SERIAL": "1"} if serial else {"CASE_LIB_HARVEST_SERIAL": "0"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "http_json", fake_http_json):
            items = H.harvest_hn(10, ["MRR", "ARR", "bootstrapped", "solo founder",
                                      "side project", "indie hacker", "my SaaS"])
        return items, calls

    def test_parallel_matches_serial_and_order(self):
        ser, c_ser = self._run(True)
        par, c_par = self._run(False)
        self.assertEqual(par, ser, "并发与串行产出必须完全一致（含顺序）")
        self.assertEqual(sorted(c_par), sorted(c_ser), "请求集合一致")
        self.assertGreater(len(par), 0)

    def test_parallel_actually_runs_concurrently(self):
        active = {"n": 0, "max": 0}
        lock = threading.Lock()

        def fake_http_json(url, **kw):
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            _REAL_SLEEP(0.05)
            with lock:
                active["n"] -= 1
            return {"hits": []}

        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0"},
                             clear=False), \
                mock.patch.object(H, "http_json", fake_http_json):
            H.harvest_hn(10, ["MRR", "ARR", "bootstrapped"])
        self.assertGreater(active["max"], 1, "并发路径必须真的并发起请求")

    def test_one_query_failure_does_not_break_rest(self):
        def fake_http_json(url, **kw):
            if "numericFilters" in url:
                raise RuntimeError("boom")
            return {"hits": [{"title": "Gamma AI – ok", "url": "https://g.example",
                              "points": 7, "objectID": "3",
                              "created_at": "2026-12-18T00:00:00Z"}]}

        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0"},
                             clear=False), \
                mock.patch.object(H, "http_json", fake_http_json):
            items = H.harvest_hn(10, ["MRR"])
        self.assertTrue(items, "单查询失败不该拖垮其他查询")


class TestIHParallel(unittest.TestCase):
    def _run(self, serial, workers="8"):
        slugs = ["alpha", "beta", "gamma", "delta", "epsilon"]
        pages = {
            "https://www.indiehackers.com/products?sorting=highest-revenue":
                _ih_listing_html(["alpha", "beta"]),
            "https://www.indiehackers.com/products":
                _ih_listing_html(["beta", "gamma", "delta", "epsilon"]),
        }
        detail_calls = []
        lock = threading.Lock()
        active = {"n": 0, "max": 0}

        def fake_fetch_html(url, timeout=30):
            if "/product/" in url:
                slug = url.rsplit("/", 1)[-1]
                with lock:
                    detail_calls.append(slug)
                    active["n"] += 1
                    active["max"] = max(active["max"], active["n"])
                _REAL_SLEEP(0.03)                      # 让并发真的重叠
                with lock:
                    active["n"] -= 1
                if slug == "gamma":
                    raise RuntimeError("403 blocked")
                if slug == "delta":                    # 无收入/无 story → 跳过
                    return _ih_product_html("Delta", slug, revenue="$0 / mo").replace(
                        "<p>We reached $5,000 MRR in about five months of building.</p>", "")
                return _ih_product_html("Prod " + slug, slug)
            return pages[url]

        sleeps = []
        env = {"CASE_LIB_HARVEST_SERIAL": "1" if serial else "0",
               "CASE_LIB_HARVEST_WORKERS": workers}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "_fetch_html", fake_fetch_html), \
                mock.patch.object(H.time, "sleep", lambda s: sleeps.append(s)):
            items = H.harvest_indiehackers(3, persist=False)
        return items, detail_calls, sleeps, active, lock

    def test_details_parallel_matches_serial(self):
        ser, c_ser, s_ser, _a1, _l1 = self._run(True)
        par, c_par, s_par, active, _l2 = self._run(False)
        self.assertEqual(par, ser, "详情并发后 items 顺序/内容必须与串行一致")
        self.assertEqual(sorted(c_par), sorted(c_ser), "请求集合一致")
        self.assertEqual(c_par[:3], ["alpha", "beta", "gamma"], "结果仍按 slugs 原序组装")
        self.assertTrue(s_ser and all(x == H.IH_DELAY for x in s_ser),
                        "串行路径保留原 1.5s 礼貌间隔")
        self.assertFalse(s_par, "并发路径不再逐页 sleep")
        self.assertGreater(active["max"], 1, "并发路径必须真的并发抓详情页")

    def test_listing_parallel_keeps_order(self):
        calls = []

        def fake_fetch_html(url, timeout=25):
            calls.append(url)
            _REAL_SLEEP(0.05)
            if "highest-revenue" in url:
                return _ih_listing_html(["first", "shared"])
            return _ih_listing_html(["shared", "second"])

        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0"},
                             clear=False), \
                mock.patch.object(H, "_fetch_html", fake_fetch_html):
            got = H.ih_listing_slugs()
        self.assertEqual(got, ["first", "shared", "second"],
                         "列表页结果按 IH_LIST_URLS 原序拼接并去重")
        self.assertEqual(len(calls), 2)

    def test_round_budget_caps_detail_pages(self):
        detail_calls = []
        listing = _ih_listing_html(["alpha", "beta", "gamma", "delta", "epsilon"])

        def fake_fetch_html(url, timeout=30):
            if "/product/" in url:
                slug = url.rsplit("/", 1)[-1]
                detail_calls.append(slug)
                return _ih_product_html("Prod " + slug, slug)
            return listing

        env = {"CASE_LIB_HARVEST_SERIAL": "0"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "_fetch_html", fake_fetch_html):
            items = H.harvest_indiehackers(10, persist=False, budget=2)
        self.assertEqual(detail_calls, ["alpha", "beta"],
                         "单轮预算只限制详情页数量，且保序取前 N 个")
        self.assertEqual([it["_ih"]["slug"] for it in items], ["alpha", "beta"])
        self.assertEqual(H.IH_ROUND_BUDGET, 30,
                         "默认单轮 IH 详情页预算为 30（与 .md 预算对齐）")

        detail_calls.clear()
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "_fetch_html", fake_fetch_html):
            got = H.harvest_indiehackers(10, persist=False, budget=0)
        self.assertEqual(got, [], "预算 0 本轮跳过 IH")
        self.assertEqual(detail_calls, [], "预算 0 不该发详情页请求")


class TestTrustMRRParallel(unittest.TestCase):
    def _api_rec(self, slug, name):
        return {"name": name, "one_liner": "x", "url": "https://trustmrr.com/startup/" + slug,
                "website": "https://%s.example" % slug, "points": 0, "comments": 0,
                "created_at": "2026-12-18", "_blob": name + " verified revenue mrr",
                "_origin": "trustmrr", "_verified_rank": True,
                "_api": {"slug": slug, "mrr": 500, "revenue_last30d": 500,
                         "revenue_total": 6000}}

    def test_api_and_discovery_run_concurrently_and_merge_in_order(self):
        api = [self._api_rec("one", "One"), self._api_rec("two", "Two")]
        disc = [self._api_rec("two", "Two"), self._api_rec("three", "Three"),
                self._api_rec("four", "Four")]
        barrier = threading.Barrier(2, timeout=3)

        def fake_api(limit):
            barrier.wait(timeout=3)          # 串行调用会在这里 TimeoutError
            return list(api)

        def fake_disc(limit):
            barrier.wait(timeout=3)
            return list(disc)

        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0"},
                             clear=False), \
                mock.patch.object(H, "harvest_trustmrr_api", fake_api), \
                mock.patch.object(H, "harvest_trustmrr_discovery", fake_disc):
            got = [x["name"] for x in H.harvest_trustmrr(4)]
        self.assertEqual(got, ["One", "Two", "Three", "Four"],
                         "两路并发、主通道在前、discovery 只补未覆盖 slug、按 limit 截断")

    def test_serial_path_merge_identical(self):
        api = [self._api_rec("one", "One"), self._api_rec("two", "Two")]
        disc = [self._api_rec("two", "Two"), self._api_rec("three", "Three"),
                self._api_rec("four", "Four")]
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "1"},
                             clear=False), \
                mock.patch.object(H, "harvest_trustmrr_api", lambda limit: list(api)), \
                mock.patch.object(H, "harvest_trustmrr_discovery", lambda limit: list(disc)):
            ser = [x["name"] for x in H.harvest_trustmrr(4)]
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0"},
                             clear=False), \
                mock.patch.object(H, "harvest_trustmrr_api", lambda limit: list(api)), \
                mock.patch.object(H, "harvest_trustmrr_discovery", lambda limit: list(disc)):
            par = [x["name"] for x in H.harvest_trustmrr(4)]
        self.assertEqual(par, ser)


class TestEnrichParallel(unittest.TestCase):
    def _pairs(self):
        hn = [{"harvest_source": "hn", "hn_id": str(i), "metrics": {}} for i in range(1, 9)]
        tm = [{"harvest_source": "trustmrr", "trustmrr_slug": "s%d" % i, "metrics": {}}
              for i in range(1, 9)]
        return [(c, 0) for c in hn + tm]

    def _run(self, serial, hn_ok, tm_ok, width="8"):
        pairs = self._pairs()
        calls = {"hn": [], "tm": []}
        lock = threading.Lock()
        active = {"n": 0, "max": 0}

        def fake_hn(oid, top_n=5, max_chars=1000):
            with lock:
                calls["hn"].append(oid)
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            _REAL_SLEEP(0.01)
            with lock:
                active["n"] -= 1
            return ("comment body for " + oid) if int(oid) in hn_ok else ""

        def fake_tm(slug):
            with lock:
                calls["tm"].append(slug)
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            _REAL_SLEEP(0.01)
            with lock:
                active["n"] -= 1
            if slug not in tm_ok:
                return {}
            return {"freshness": "2026-12-19T00:00:00Z", "provenance": "src " + slug,
                    "x_followers": "12"}

        sleeps = []
        env = {"CASE_LIB_HARVEST_SERIAL": "1" if serial else "0",
               "CASE_LIB_HARVEST_WORKERS": width}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "fetch_hn_comments", fake_hn), \
                mock.patch.object(H, "fetch_trustmrr_md", fake_tm), \
                mock.patch.object(H.time, "sleep", lambda s: sleeps.append(s)):
            H.enrich_added(pairs, hn_comments=3, trustmrr_md=4)
        return pairs, calls, sleeps, active

    def test_selection_matches_serial_with_failures(self):
        # HN：第 1 条成功，2 失败，3/4 成功（到预算 3 需 5 条）；TM：s2 失败 → 取 s1,s3,s4,s5
        hn_ok = {1, 3, 4, 7, 8}
        tm_ok = {"s1", "s3", "s4", "s5", "s6"}
        ser, c_ser, s_ser, _ = self._run(True, hn_ok, tm_ok)
        par, c_par, s_par, active = self._run(False, hn_ok, tm_ok)
        self.assertEqual(
            [dict(c) for c, _ in par], [dict(c) for c, _ in ser],
            "并发补富后每条候选的字段必须与串行逐字一致（选中集合相同）")
        self.assertTrue(s_ser, "串行路径保留原 sleep")
        self.assertFalse(s_par, "并发路径不再 sleep")
        self.assertGreater(active["max"], 1)
        hn_calls_ser = len(c_ser["hn"])
        tm_calls_ser = len(c_ser["tm"])
        self.assertLessEqual(len(c_par["hn"]), hn_calls_ser + int("8") - 1)
        self.assertLessEqual(len(c_par["tm"]), tm_calls_ser + int("8") - 1)

    def test_request_count_bounded_when_all_succeed(self):
        hn_ok = set(range(1, 9))
        tm_ok = {"s%d" % i for i in range(1, 9)}
        _p, calls, _s, active = self._run(False, hn_ok, tm_ok, width="4")
        # 预算 3 + 窗口 4 - 1 = 6 上限；TM 预算 4 + 窗口 4 - 1 = 7
        self.assertLessEqual(len(calls["hn"]), 3 + 4 - 1)
        self.assertLessEqual(len(calls["tm"]), 4 + 4 - 1)
        self.assertGreater(active["max"], 1)


class TestMainAllConcurrent(unittest.TestCase):
    def _run(self, serial, hn_comments=0, trustmrr_md=0):
        tmp = tempfile.mkdtemp(prefix="harvest_fast_main_")
        orig_dir = H.DATA_DIR
        orig_srcs = (H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt,
                     H.harvest_trustmrr, H.harvest_trustmrr_sitemap)
        try:
            H.DATA_DIR = tmp

            def fake_hn(limit, keywords):
                time.sleep(0.03)
                return [{"name": "HN One", "one_liner": "we hit mrr", "url": "https://hn.example/1",
                         "points": 5, "comments": 1, "created_at": "2026-12-18",
                         "object_id": "11", "_blob": "HN One mrr revenue", "_origin": "hn"}]

            def fake_ih(limit, delay=1.5, refresh_slugs=False, persist=True, breadth=False,
                        budget=None):
                time.sleep(0.03)
                return [{"name": "IH One", "one_liner": "自报 mrr", "url": "https://ih.example/1",
                         "website": "https://ih.example", "points": 0, "comments": 0,
                         "created_at": "2026-12-18", "_blob": "IH One mrr revenue",
                         "_origin": "indiehackers",
                         "_ih": {"slug": "ih-one", "revenue": 100, "revenue_raw": "$100 / mo",
                                 "period": "mo", "posts": "2", "website": "https://ih.example",
                                 "story": "we hit $100 MRR", "headline": "自报收入 $100 / mo",
                                 "calib": "", "note": "自报，需交叉核对。"}}]

            def fake_ph(limit, token):
                time.sleep(0.03)
                return []

            def fake_tm(limit):
                time.sleep(0.03)
                return [{"name": "TM One", "one_liner": "api", "url": "https://trustmrr.com/startup/tm1",
                         "website": "https://tm1.example", "points": 0, "comments": 0,
                         "created_at": "2026-12-18", "_blob": "TM One mrr verified revenue",
                         "_origin": "trustmrr", "_verified_rank": True,
                         "_api": {"slug": "tm1", "mrr": 900, "revenue_last30d": 900,
                                  "revenue_total": 9000}}]

            def fake_tm_s(limit, budget=100, dry_run=False, seeds_file=None):
                time.sleep(0.03)
                return [{"name": "TM Sitemap One", "one_liner": "md",
                         "url": "https://trustmrr.com/startup/tms1", "website": "https://tms1.example",
                         "points": 0, "comments": 0, "created_at": "2026-12-18",
                         "_blob": "TM Sitemap One mrr verified revenue",
                         "_origin": "trustmrr", "_verified_rank": False,
                         "_api": {"slug": "tms1", "mrr": 800, "revenue_last30d": 800,
                                  "revenue_total": 8000}}]

            H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt = fake_hn, fake_ih, fake_ph
            H.harvest_trustmrr, H.harvest_trustmrr_sitemap = fake_tm, fake_tm_s
            argv = ["harvest.py", "--source", "all", "--limit", "5",
                    "--hn-comments", str(hn_comments),
                    "--trustmrr-md", str(trustmrr_md)]
            old_argv = sys.argv
            buf = io.StringIO()
            env = {"CASE_LIB_HARVEST_SERIAL": "1" if serial else "0",
                   "CASE_LIB_HARVEST_WORKERS": "8"}

            def fake_hn_comments(oid, top_n=5, max_chars=1000):
                _REAL_SLEEP(0.02)
                return "comment for " + oid

            def fake_tm_md(slug, timeout=25):
                _REAL_SLEEP(0.02)
                return {"freshness": "2026-12-25T00:00:00Z",
                        "provenance": "Data identified in the Verification Sources.",
                        "x_followers": "77"}

            try:
                sys.argv = argv
                with mock.patch.dict(os.environ, env, clear=False), \
                        mock.patch.object(H, "fetch_hn_comments", fake_hn_comments), \
                        mock.patch.object(H, "fetch_trustmrr_md", fake_tm_md), \
                        redirect_stdout(buf):
                    rc = H.main()
            finally:
                sys.argv = old_argv
            with open(os.path.join(tmp, "inbox.json"), encoding="utf-8") as f:
                inbox = json.load(f)
            return rc, inbox, buf.getvalue()
        finally:
            H.DATA_DIR = orig_dir
            (H.harvest_hn, H.harvest_indiehackers, H.harvest_producthunt,
             H.harvest_trustmrr, H.harvest_trustmrr_sitemap) = orig_srcs
            shutil.rmtree(tmp, ignore_errors=True)

    def test_all_sources_parallel_same_inbox_and_print_order(self):
        rc_s, ib_s, out_s = self._run(True)
        rc_p, ib_p, out_p = self._run(False)
        self.assertEqual(rc_p, rc_s)
        self.assertEqual([c["id"] for c in ib_p], [c["id"] for c in ib_s],
                         "并发后入队顺序必须与串行一致（raw 按源原序拼）")
        self.assertEqual(ib_p, ib_s, "入队条目内容必须一致")
        heads = lambda s: [ln for ln in s.splitlines() if ln.startswith("[*]")]
        self.assertEqual(heads(out_p), heads(out_s), "各源输出块顺序与本行一致")
        self.assertLessEqual(out_p.count("→ 拉到"), 5)

    def test_early_hn_enrich_matches_serial(self):
        rc_s, ib_s, out_s = self._run(True, hn_comments=1, trustmrr_md=1)
        rc_p, ib_p, out_p = self._run(False, hn_comments=1, trustmrr_md=1)
        self.assertEqual(rc_p, rc_s)
        self.assertEqual(ib_p, ib_s,
                         "HN 提前补评论 + 其余 .md 的并发路径产出必须与串行逐字一致")
        hn = [c for c in ib_p if c.get("harvest_source") == "hn"][0]
        self.assertEqual((hn.get("metrics") or {}).get("hn_discussion"),
                         "comment for 11", "HN 评论要按 id 回填到正式条目")
        tm = [c for c in ib_p if c.get("harvest_source") == "trustmrr" and
              c.get("trustmrr_slug") == "tm1"][0]
        self.assertEqual(tm.get("data_freshness"), "2026-12-25T00:00:00Z")
        self.assertIn("补到 1 条 HN 评论正文", out_p)
        self.assertEqual(
            [l for l in out_p.splitlines() if "补到" in l],
            [l for l in out_s.splitlines() if "补到" in l],
            "补富计数打印一致")


class TestFetchTmMdParallel(unittest.TestCase):
    SAMPLE = ("# Demo\n\n## Profile\n\n- Name: Demo\n- Slug: `demo`\n"
              "- Verified payment provider API source: Stripe (API key)\n\n"
              "## Revenue\n\n| Period | Revenue |\n|---|---|\n"
              "| Last 30 days | $1,200 |\n| All time | $9,000 |\n\n"
              "- Current MRR: $1,200\n\n## Startup Insights\n\n"
              + "\n".join("- Insight %d: 这是一行用来把档案撑到真实长度的说明文字。" % i
                          for i in range(20))
              + "\n\n## Related TrustMRR Pages\n\n- [Acquire startups](https://trustmrr.com/acquire)\n")

    def _run(self, workers):
        d = tempfile.mkdtemp(prefix="harvest_fast_tm_")
        out = os.path.join(d, "tm_md")
        os.makedirs(out)
        slugs = ["a", "b", "c", "d", "e", "f"]
        cands = [{"id": s, "trustmrr_slug": s} for s in slugs]
        calls = []
        lock = threading.Lock()
        active = {"n": 0, "max": 0}

        def fake_fetch(slug):
            with lock:
                calls.append(slug)
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            _REAL_SLEEP(0.02)
            with lock:
                active["n"] -= 1
            if slug == "c":
                return None, "HTTPError: 404"
            return self.SAMPLE.replace("`demo`", "`%s`" % slug), ""

        o_out, o_root = F.OUT, F.ROOT
        o_load, o_cases = F.CSt.load_candidates, None
        import case_store as CS
        o_cases = CS.load_cases
        buf = io.StringIO()
        env = {"CASE_LIB_TM_MD_WORKERS": str(workers),
               "CASE_LIB_HARVEST_SERIAL": "0"}
        try:
            F.OUT, F.ROOT = out, d
            F.CSt.load_candidates = lambda path=None: list(cands)
            CS.load_cases = lambda: []
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(F, "fetch", fake_fetch), \
                    mock.patch.object(F.time, "sleep", lambda s: None), \
                    redirect_stdout(buf):
                F.main()
            with open(os.path.join(out, "summary.json"), encoding="utf-8") as f:
                summary = json.load(f)
            failed = []
            fp = os.path.join(out, "failed.txt")
            if os.path.exists(fp):
                with open(fp, encoding="utf-8") as f:
                    failed = f.read().split()
            return summary, failed, calls, active, buf.getvalue()
        finally:
            F.OUT, F.ROOT = o_out, o_root
            F.CSt.load_candidates = o_load
            CS.load_cases = o_cases
            shutil.rmtree(d, ignore_errors=True)

    def test_parallel_matches_serial(self):
        s_sum, s_fail, s_calls, _a1, s_out = self._run(1)
        p_sum, p_fail, p_calls, active, p_out = self._run(6)
        self.assertEqual(json.dumps(p_sum, ensure_ascii=False),
                         json.dumps(s_sum, ensure_ascii=False),
                         "summary 内容与键顺序必须与串行一致")
        self.assertEqual(p_fail, s_fail, "失败清单一致")
        self.assertEqual(p_fail, ["c"])
        self.assertEqual(sorted(p_calls), sorted(s_calls))
        self.assertGreater(active["max"], 1, "并发路径必须真的并发抓取")
        self.assertIn("新抓 5", p_out)

    def test_cache_hits_skip_fetch_in_parallel(self):
        d = tempfile.mkdtemp(prefix="harvest_fast_tm_cache_")
        try:
            calls = []

            def fake_fetch(slug):
                calls.append(slug)
                return self.SAMPLE, ""

            # 先串行跑一遍把 5 条成功档案落缓存，再并发跑：应全部命中缓存不重抓
            for _ in range(2):
                out = os.path.join(d, "tm_md")
                cands = [{"id": s, "trustmrr_slug": s} for s in ("a", "b")]
                o_out, o_root = F.OUT, F.ROOT
                import case_store as CS
                o_cases = CS.load_cases
                o_load = F.CSt.load_candidates
                try:
                    F.OUT, F.ROOT = out, d
                    F.CSt.load_candidates = lambda path=None: list(cands)
                    CS.load_cases = lambda: []
                    with mock.patch.dict(os.environ, {"CASE_LIB_TM_MD_WORKERS": "4"},
                                         clear=False), \
                            mock.patch.object(F, "fetch", fake_fetch), \
                            mock.patch.object(F.time, "sleep", lambda s: None), \
                            redirect_stdout(io.StringIO()):
                        F.main()
                finally:
                    F.OUT, F.ROOT = o_out, o_root
                    CS.load_cases = o_cases
                    F.CSt.load_candidates = o_load
            self.assertEqual(sorted(calls), ["a", "b"], "第二次全部命中缓存，不该重抓")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_cache_hit_and_new_mixed_order(self):
        d = tempfile.mkdtemp(prefix="harvest_fast_tm_mix_")
        out = os.path.join(d, "tm_md")
        os.makedirs(out)
        try:
            with open(os.path.join(out, "b.md"), "w", encoding="utf-8") as f:
                f.write(self.SAMPLE)
            slugs = ["a", "b", "c"]
            cands = [{"id": s, "trustmrr_slug": s} for s in slugs]
            calls = []

            def fake_fetch(slug):
                calls.append(slug)
                return self.SAMPLE, ""

            import case_store as CS
            o_out, o_root, o_cases = F.OUT, F.ROOT, CS.load_cases
            o_load = F.CSt.load_candidates
            try:
                F.OUT, F.ROOT = out, d
                F.CSt.load_candidates = lambda path=None: list(cands)
                CS.load_cases = lambda: []
                with mock.patch.dict(os.environ, {"CASE_LIB_TM_MD_WORKERS": "4"},
                                     clear=False), \
                        mock.patch.object(F, "fetch", fake_fetch), \
                        mock.patch.object(F.time, "sleep", lambda s: None), \
                        redirect_stdout(io.StringIO()):
                    F.main()
            finally:
                F.OUT, F.ROOT = o_out, o_root
                CS.load_cases = o_cases
                F.CSt.load_candidates = o_load
            with open(os.path.join(out, "summary.json"), encoding="utf-8") as f:
                summary = json.load(f)
            self.assertEqual(list(summary.keys()), ["a", "b", "c"],
                             "summary 键仍按候选原顺序（含缓存命中项）")
            self.assertEqual(sorted(calls), ["a", "c"], "缓存命中 b 不重抓")
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestStreamEnricher(unittest.TestCase):
    """_StreamEnricher：渐进喂候选的选中集合必须与串行一致。"""

    def _serial(self, targets, budget, fetch):
        got = []
        for t in targets:
            if len(got) >= budget:
                break
            r = fetch(t)
            if r:
                got.append((t, r))
        return got

    def _mk(self, budget, fetch, width=4):
        applied = []
        ex = H._StreamEnricher(budget, fetch, lambda t, r: applied.append((t, r)),
                               width, name="t")
        ex.start()
        return ex, applied

    def test_progressive_feed_matches_serial(self):
        ok = {2, 5, 6, 11, 14, 17}
        fetch = lambda t: ("r%d" % t if t in ok else "")          # noqa: E731
        targets = list(range(20))
        ser = self._serial(targets, 4, fetch)
        ex, applied = self._mk(4, fetch)
        # 分三批渐进喂入，批间留真 sleep 让结算重叠
        ex.feed(targets[:7])
        _REAL_SLEEP(0.05)
        ex.feed(targets[7:15])
        _REAL_SLEEP(0.05)
        ex.feed(targets[15:])
        ex.close()
        ex.join(timeout=5)
        self.assertIsNone(ex.error)
        self.assertEqual(applied, ser, "渐进喂入的选中集合必须与串行一致")
        self.assertEqual(ex.got, 4)

    def test_request_count_bounded(self):
        ok = set(range(3, 40, 3))
        calls = []
        lock = threading.Lock()

        def fetch(t):
            with lock:
                calls.append(t)
            _REAL_SLEEP(0.005)
            return "r" if t in ok else ""

        ex, _ap = self._mk(5, fetch, width=4)
        ex.feed(list(range(40)))
        ex.close()
        ex.join(timeout=5)
        self.assertIsNone(ex.error)
        # 保序结算的固有界：必须抓到「第 budget 个成功」的下标才能确认选中，
        # 请求上界 = 该下标 + width（与旧 _enrich_batch 的窗口语义一致）
        ordered_ok = sorted(ok)
        self.assertLessEqual(len(calls), ordered_ok[4] + 4)

    def test_budget_met_cancels_rest(self):
        calls = []
        lock = threading.Lock()

        def fetch(t):
            with lock:
                calls.append(t)
            _REAL_SLEEP(0.02)
            return "r"

        ex, applied = self._mk(3, fetch, width=4)
        ex.feed(list(range(30)))
        ex.close()
        ex.join(timeout=5)
        self.assertIsNone(ex.error)
        self.assertEqual([t for t, _r in applied], [0, 1, 2])
        self.assertLessEqual(len(calls), 3 + 4, "预算达成后剩余在途请求被取消")

    def test_fetch_error_recorded_and_stops(self):
        def fetch(t):
            if t == 1:
                raise RuntimeError("boom")
            return "r"

        ex, applied = self._mk(3, fetch)
        ex.feed([0, 1, 2, 3])
        ex.close()
        ex.join(timeout=5)
        self.assertIsInstance(ex.error, RuntimeError)
        self.assertLessEqual(len(applied), 1, "出错后不再结算后续目标")

    def test_close_idempotent_and_feed_after_close_ignored(self):
        fetch = lambda t: "r"                                       # noqa: E731
        ex, applied = self._mk(2, fetch)
        ex.feed([0])
        ex.close()
        ex.close()                                                 # 幂等
        ex.feed([1, 2])                                            # 关闭后忽略
        ex.join(timeout=5)
        self.assertEqual(len(applied), 1)


class TestEarlyHnCommentSkip(unittest.TestCase):
    """num_comments==0 的条目跳过不改变选中集合（有/无 counts 输出一致）。"""

    def _pairs(self):
        return [({"harvest_source": "hn", "hn_id": str(i), "metrics": {}}, 0)
                for i in range(1, 9)]

    def _run(self, counts):
        pairs = self._pairs()

        def fake_hn(oid, top_n=5, max_chars=1000):
            # 元数据 num_comments==0 的条目其评论区必为空 —— 假 fetch 与真实
            # 语义一致：id 3 无讨论，返回空串
            return ("c" + oid) if oid in {"1", "4", "7"} else ""

        env = {"CASE_LIB_HARVEST_SERIAL": "0", "CASE_LIB_HARVEST_WORKERS": "4"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "fetch_hn_comments", fake_hn), \
                mock.patch.object(H.time, "sleep", lambda s: None):
            H.enrich_added(pairs, hn_comments=3, trustmrr_md=0,
                           hn_comment_counts=counts)
        return [dict(c) for c, _p in pairs]

    def test_skip_keeps_selection_identical(self):
        with_skip = self._run({str(i): (0 if i == 3 else 1) for i in range(1, 9)})
        without = self._run(None)
        self.assertEqual(with_skip, without,
                         "跳过 0 讨论条目（其 fetch 必空）不得改变选中集合")

    def test_serial_branch_also_skips_zero_comments(self):
        pairs = self._pairs()
        calls = []

        def fake_hn(oid, top_n=5, max_chars=1000):
            calls.append(oid)
            return ("c" + oid) if oid in {"1", "4", "7"} else ""

        env = {"CASE_LIB_HARVEST_SERIAL": "1"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(H, "fetch_hn_comments", fake_hn), \
                mock.patch.object(H.time, "sleep", lambda s: None):
            H.enrich_added(pairs, hn_comments=2, trustmrr_md=0,
                           hn_comment_counts={"2": 0, "5": 0})
        self.assertNotIn("2", calls, "串行分支同样跳过 0 讨论条目")
        self.assertNotIn("5", calls)
        got = [c for c, _p in pairs if (c.get("metrics") or {}).get("hn_discussion")]
        self.assertEqual([c["hn_id"] for c in got], ["1", "4"])


class TestEarlyTmStream(unittest.TestCase):
    """_EarlyTmStream：fed 超集 + added 原序回填 == 串行选中集合（含冲突吸收）。"""

    def _items(self):
        def it(name, slug):
            return {"name": name, "one_liner": "x",
                    "url": "https://trustmrr.com/startup/" + slug,
                    "_blob": name + " mrr verified revenue",
                    "_origin": "trustmrr",
                    "_api": {"slug": slug, "mrr": 900, "revenue_last30d": 900,
                             "revenue_total": 9000}}
        return [it("TM One", "tm1"), it("Dup Product", "dup"),
                it("TM Two", "tm2"), it("TM Dead", "dead"),
                it("TM Site One", "tms1"), it("TM Three", "tms3")]

    def _added_pairs(self):
        # 主流程视角：dup 被跨源同名去重淘汰、dead 的 .md 抓不到
        def cand(name, slug):
            return {"harvest_source": "trustmrr", "trustmrr_slug": slug,
                    "name": name, "metrics": {}}
        return [(cand("TM One", "tm1"), 0), (cand("TM Two", "tm2"), 0),
                (cand("TM Site One", "tms1"), 0), (cand("TM Three", "tms3"), 0)]

    def _fake_md(self, slug, timeout=25):
        if slug == "dead":
            return {}
        return {"freshness": "2026-12-25T00:00:00Z", "provenance": "p " + slug,
                "x_followers": "9"}

    def test_backfill_matches_serial_enrich(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(H, "DATA_DIR", td), \
                    mock.patch.object(H, "fetch_trustmrr_md", self._fake_md):
                flt = type("F", (), {"verdict": staticmethod(
                    lambda b: (True, ""))})()
                stream = H._EarlyTmStream(flt, 3, 4)
                try:
                    # 模拟两路源按 raw 顺序喂（冲突项 dup 也在 fed 里）
                    stream.feed_items(self._items()[:4])
                    stream.feed_items(self._items()[4:])
                    stream.ensure_closed()
                    stream.enricher.join(timeout=5)
                    self.assertIsNone(stream.enricher.error)
                    added = self._added_pairs()
                    stream.apply_to_added(added, 3)
                finally:
                    stream.close()
                # 串行口径
                ser = [(dict(c), _p) for c, _p in self._added_pairs()]
                env = {"CASE_LIB_HARVEST_SERIAL": "1"}
                with mock.patch.dict(os.environ, env, clear=False), \
                        mock.patch.object(H, "fetch_trustmrr_md", self._fake_md), \
                        mock.patch.object(H.time, "sleep", lambda s: None):
                    H.enrich_added(ser, hn_comments=0, trustmrr_md=3)
                self.assertEqual([dict(c) for c, _p in added],
                                 [dict(c) for c, _p in ser],
                                 "流式 fed 超集 + 回填必须与串行选中集合一致")

    def test_out_of_order_completion_keeps_raw_order(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(H, "DATA_DIR", td), \
                    mock.patch.object(H, "fetch_trustmrr_md", self._fake_md):
                flt = type("F", (), {"verdict": staticmethod(
                    lambda b: (True, ""))})()
                stream = H._EarlyTmStream(flt, 3, 4)
                try:
                    feed_tr, feed_ts = H._tm_feed_in_raw_order(stream)
                    # sitemap 通道先完成（罕见但必须正确）：先喂 sitemap，
                    # trustmrr 回来后才按 raw 顺序喂入
                    feed_ts(self._items()[4:])
                    _REAL_SLEEP(0.05)
                    self.assertEqual(stream.enricher.targets, [],
                                     "trustmrr 未回前 sitemap 候选先暂存")
                    feed_tr(self._items()[:4])
                    stream.enricher.join(timeout=5)
                    self.assertIsNone(stream.enricher.error)
                finally:
                    stream.close()
                added = self._added_pairs()
                stream.apply_to_added(added, 3)
                ser = [(dict(c), _p) for c, _p in self._added_pairs()]
                env = {"CASE_LIB_HARVEST_SERIAL": "1"}
                with mock.patch.dict(os.environ, env, clear=False), \
                        mock.patch.object(H, "fetch_trustmrr_md", self._fake_md), \
                        mock.patch.object(H.time, "sleep", lambda s: None):
                    H.enrich_added(ser, hn_comments=0, trustmrr_md=3)
                self.assertEqual([dict(c) for c, _p in added],
                                 [dict(c) for c, _p in ser])


class TestTmMdRawCache(unittest.TestCase):
    def test_same_slug_fetched_once_and_released(self):
        H._TM_MD_RAW.clear()
        calls = []
        lock = threading.Lock()

        def fake_fetch_text(url, timeout=30, gzip_ok=True):
            with lock:
                calls.append(url)
            _REAL_SLEEP(0.02)
            if "gone" in url:
                raise RuntimeError("HTTP 404")
            return "raw md for " + url

        with mock.patch.object(H, "_fetch_text", fake_fetch_text):
            a = H._fetch_tm_md_raw("alpha")
            b = H._fetch_tm_md_raw("alpha")
            self.assertEqual(a, b)
            self.assertEqual(len(calls), 1, "同 slug 一轮只抓一次")
            with self.assertRaises(RuntimeError):
                H._fetch_tm_md_raw("gone")          # 失败不进缓存
            with self.assertRaises(RuntimeError):
                H._fetch_tm_md_raw("gone")
            self.assertEqual(len(calls), 3, "失败不缓存，可重试")
        H._TM_MD_RAW.clear()


class TestIHWorkersKnob(unittest.TestCase):
    def test_default_and_env_and_serial_fallback(self):
        base = {"CASE_LIB_HARVEST_SERIAL": "0",
                "CASE_LIB_HARVEST_WORKERS": "12"}
        with mock.patch.dict(os.environ, base, clear=False):
            os.environ.pop("CASE_LIB_IH_WORKERS", None)
            self.assertEqual(H.IH_WORKERS, 30, "默认 IH 详情页并发 30")
            self.assertEqual(H._ih_workers(), 30)
        with mock.patch.dict(os.environ, dict(base, CASE_LIB_IH_WORKERS="20"),
                             clear=False):
            self.assertEqual(H._ih_workers(), 20, "环境变量可显式指定")
        with mock.patch.dict(os.environ, dict(base, CASE_LIB_IH_WORKERS="999"),
                             clear=False):
            self.assertEqual(H._ih_workers(), 32, "上限 32")
        with mock.patch.dict(os.environ, dict(base, CASE_LIB_IH_WORKERS="abc"),
                             clear=False):
            self.assertEqual(H._ih_workers(), H.IH_WORKERS, "非法值回落默认")
        with mock.patch.dict(os.environ, dict(base, CASE_LIB_HARVEST_SERIAL="1"),
                             clear=False):
            os.environ.pop("CASE_LIB_IH_WORKERS", None)
            self.assertEqual(H._ih_workers(), 1, "串行开关回退 1（走原礼貌间隔）")
        with mock.patch.dict(os.environ, {"CASE_LIB_HARVEST_SERIAL": "0",
                                         "CASE_LIB_HARVEST_WORKERS": "1"},
                             clear=False):
            os.environ.pop("CASE_LIB_IH_WORKERS", None)
            self.assertEqual(H._ih_workers(), 1, "HARVEST_WORKERS=1 回退串行")


class TestRunCache(unittest.TestCase):
    def _mkdata(self, td):
        with open(os.path.join(td, "inbox.json"), "w", encoding="utf-8") as f:
            json.dump([{"id": "a", "name": "Alpha"}], f)
        with open(os.path.join(td, "inbox_archive.json"), "w",
                  encoding="utf-8") as f:
            json.dump([{"id": "b", "name": "Beta"}], f)

    def test_load_json_and_seen_keys_reuse_snapshot_with_copies(self):
        with tempfile.TemporaryDirectory() as td:
            self._mkdata(td)
            with mock.patch.object(H, "DATA_DIR", td), \
                    mock.patch.object(H, "DEDUP_FILES",
                                      ("inbox", "inbox_archive")):
                H._enter_run_cache()
                try:
                    calls = []
                    orig = H._load_json_uncached

                    def counting(name, default=None):
                        calls.append(name)
                        return orig(name, default)

                    with mock.patch.object(H, "_load_json_uncached", counting):
                        a = H.load_json("inbox", [])
                        b = H.load_json("inbox", [])
                        self.assertEqual(calls.count("inbox"), 1,
                                         "运行期同一文件只解析一次")
                        self.assertIsNot(a, b, "列表返回浅拷贝")
                        a.append({"id": "mut", "name": "Mut"})
                        self.assertEqual(len(H.load_json("inbox")), 1,
                                         "改返回列表不污染缓存")
                        s1 = H.seen_keys()
                        s2 = H.seen_keys()
                        self.assertEqual(s1["ids"], {"a", "b"})
                        s1["ids"].add("zzz")
                        self.assertIn("zzz", s1["ids"])
                        self.assertNotIn("zzz", H.seen_keys()["ids"],
                                         "seen_keys 每次返回副本")
                        self.assertIn("a", s2["ids"])
                        self.assertEqual(calls.count("inbox"), 1,
                                         "seen_keys 走缓存不再重复解析 inbox")
                finally:
                    H._leave_run_cache()

    def test_scope_exit_clears_and_save_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            self._mkdata(td)
            with mock.patch.object(H, "DATA_DIR", td), \
                    mock.patch.object(H, "DEDUP_FILES",
                                      ("inbox", "inbox_archive")):
                H._enter_run_cache()
                try:
                    self.assertEqual(H.load_json("inbox")[0]["id"], "a")
                    H.save_json("inbox", [{"id": "c", "name": "Gamma"}])
                    self.assertEqual(H.load_json("inbox")[0]["id"], "c",
                                     "save_json 写入后缓存失效")
                finally:
                    H._leave_run_cache()
                self.assertFalse(H._RUN_CACHE["json"], "退出作用域清空缓存")


class TestPoolBank(unittest.TestCase):
    """银行池：sleep 占位必须真的把线程生成满（int 占位会被 CPython 的
    空闲线程快路径吞掉 —— 30 席只建成 7 席，submit 长蛇没根治）。"""

    def test_prespawn_fills_threads(self):
        from concurrent.futures import ThreadPoolExecutor
        ex = ThreadPoolExecutor(max_workers=12)
        try:
            H._prespawn(ex, 12)
            self.assertEqual(len(ex._threads), 12,
                             "sleep 占位应把线程生成到 12 个")
            # 幂等：再跑一次不增不减
            H._prespawn(ex, 12)
            self.assertEqual(len(ex._threads), 12)
            # 提交真实任务走空闲快路径，不新建线程
            futs = [ex.submit(lambda i=i: i) for i in range(12)]
            self.assertEqual([f.result() for f in futs], list(range(12)))
            self.assertEqual(len(ex._threads), 12)
        finally:
            ex.shutdown(wait=True)

    def test_prespawn_zero_and_negative(self):
        from concurrent.futures import ThreadPoolExecutor
        ex = ThreadPoolExecutor(max_workers=2)
        try:
            H._prespawn(ex, 0)
            H._prespawn(ex, -1)
            self.assertEqual(len(ex._threads), 0)
        finally:
            ex.shutdown(wait=True)

    def test_text_conn_pool_roundtrip(self):
        """连接池：取→还→再取是同一个；超上限归还的关掉。"""
        import http.client
        c1 = http.client.HTTPSConnection("example.com")
        H._text_conn_put("example.com:443", c1)
        self.assertIs(H._text_conn_take("example.com:443"), c1)
        self.assertIsNone(H._text_conn_take("example.com:443"))
        # 超上限：溢出的连接被 close
        conns = []
        for _ in range(H._TEXT_CONN_MAX_IDLE + 3):
            c = http.client.HTTPSConnection("example.com")
            conns.append(c)
            H._text_conn_put("example.com:443", c)
        kept = H._TEXT_CONN_POOL["example.com:443"]
        self.assertLessEqual(len(kept), H._TEXT_CONN_MAX_IDLE)
        closed = sum(1 for c in conns if c.sock is None and c not in kept)
        self.assertGreaterEqual(closed, 3, "溢出连接应被关闭")
        H._TEXT_CONN_POOL.pop("example.com:443", None)


class TestSeenDiskCache(unittest.TestCase):
    """跨运行去重集合磁盘缓存（tmp/seen_keys.cache.json）+ 单飞行构建。

    缓存是纯派生数据的加速器：指纹（4 文件 mtime_ns+size）一致才复用，
    文件变动即重建。测试全程把缓存文件指进临时目录，不碰真实 tmp/。
    """

    def _mk(self, td):
        with open(os.path.join(td, "inbox.json"), "w", encoding="utf-8") as f:
            json.dump([{"id": "a", "name": "Alpha"}], f)
        with open(os.path.join(td, "inbox_archive.json"), "w",
                  encoding="utf-8") as f:
            json.dump([{"id": "b", "name": "Beta"}, {"id": "c",
                      "name": "Gamma", "trustmrr_slug": "gamma"}], f)

    def _patch(self, td):
        return [mock.patch.object(H, "DATA_DIR", td),
                mock.patch.object(H, "DEDUP_FILES",
                                  ("inbox", "inbox_archive")),
                mock.patch.object(H, "_seen_cache_file",
                                  lambda: os.path.join(td, "seen.cache.json"))]

    def test_roundtrip_and_invalidation(self):
        with tempfile.TemporaryDirectory() as td:
            self._mk(td)
            patches = self._patch(td)
            with contextlib.ExitStack() as st:
                for p in patches:
                    st.enter_context(p)
                s1 = H.seen_keys()                       # 冷：构建并落盘
                self.assertTrue(os.path.isfile(os.path.join(td, "seen.cache.json")))
                s2 = H.seen_keys()                       # 热：磁盘命中
                self.assertEqual(s1["ids"], {"a", "b", "c"}, s2["ids"])
                self.assertEqual(s2["names"], {H.TC.norm_name(n)
                                               for n in ("Alpha", "Beta", "Gamma")})
                self.assertEqual(s2["slugs"], {"gamma"})
                # 改文件 → 指纹失效 → 重建且新条目可见
                with open(os.path.join(td, "inbox.json"), "w",
                          encoding="utf-8") as f:
                    json.dump([{"id": "a", "name": "Alpha"},
                               {"id": "d", "name": "Delta"}], f)
                s3 = H.seen_keys()
                self.assertIn("d", s3["ids"])
                self.assertNotIn("d", s2["ids"])

    def test_single_flight_builds_once(self):
        with tempfile.TemporaryDirectory() as td:
            self._mk(td)
            patches = self._patch(td)
            with contextlib.ExitStack() as st:
                for p in patches:
                    st.enter_context(p)
                builds = []
                orig = H._load_json_uncached

                def counting(name, default=None):
                    if name == "inbox_archive":
                        builds.append(name)
                    return orig(name, default)

                with mock.patch.object(H, "_load_json_uncached", counting):
                    bar = threading.Barrier(4)
                    res = []

                    def worker():
                        bar.wait()
                        res.append(H.seen_keys())

                    ts = [threading.Thread(target=worker) for _ in range(4)]
                    for t in ts:
                        t.start()
                    for t in ts:
                        t.join()
                    self.assertEqual(len(builds), 1,
                                     "并发调用只允许构建一次（单飞行）")
                    for r in res:
                        self.assertEqual(r["ids"], res[0]["ids"])

    def test_sig_tracks_file_changes(self):
        with tempfile.TemporaryDirectory() as td:
            self._mk(td)
            with mock.patch.object(H, "DATA_DIR", td), \
                    mock.patch.object(H, "DEDUP_FILES",
                                      ("inbox", "inbox_archive")):
                sig1 = H._dedup_files_sig()
                time.sleep(0.02)
                with open(os.path.join(td, "inbox.json"), "w",
                          encoding="utf-8") as f:
                    json.dump([{"id": "a", "name": "Alpha"},
                               {"id": "d", "name": "Delta"}], f)
                sig2 = H._dedup_files_sig()
                self.assertNotEqual(sig1, sig2, "文件改动必须改变指纹")
                # 缺文件 → None 槽位
                os.remove(os.path.join(td, "inbox.json"))
                self.assertIsNone(H._dedup_files_sig()[0])


if __name__ == "__main__":
    unittest.main()
