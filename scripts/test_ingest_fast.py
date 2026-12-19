#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""入库链路并发提速（#351）：collect_pages 保序并发 / verify_many / draft_targets。

只测「并发后结果与串行逐字一致 + 真的并行 + 开关可回退」，不联网不调 LLM。
"""
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import ai_verify as A      # noqa: E402
import draft_case_text as DC  # noqa: E402


class _Env:
    def __init__(self, refresh, ingest):
        self.refresh = refresh
        self.ingest = ingest

    def __enter__(self):
        self._p = mock.patch.dict(os.environ, {
            "CASE_LIB_FETCH_WORKERS": str(self.refresh),
            "CASE_LIB_INGEST_WORKERS": str(self.ingest),
        })
        self._p.start()

    def __exit__(self, *a):
        self._p.stop()


class CollectPagesParallelTest(unittest.TestCase):
    def _run(self, workers):
        calls = []

        def fake_fetch(u, cap=6000):
            calls.append(u)
            time.sleep(0.15)
            if "bad" in u:
                return None
            return "BODY:" + u + "x" * 300

        cand = {"id": "x"}
        with _Env(workers, workers), \
                mock.patch.object(A, "known_urls", lambda c: [
                    "https://a.example/1",
                    "https://a.example/bad",
                    "https://a.example/2",
                    "https://a.example/3",
                ]), \
                mock.patch.object(A, "fetch_text", fake_fetch), \
                mock.patch.object(A, "render_page", lambda u, timeout=40, budget_ms=8000: None), \
                mock.patch.object(A, "build_queries", lambda c: []):
            t0 = time.perf_counter()
            pages, used = A.collect_pages(cand, max_pages=5)
            dt = time.perf_counter() - t0
        return pages, used, calls, dt

    def test_并发结果与串行逐字一致且更快(self):
        p1, u1, c1, d1 = self._run(1)
        p5, u5, c5, d5 = self._run(5)
        self.assertEqual(p1, p5, "pages 顺序/内容必须与串行一致")
        self.assertEqual(u1, u5, "used_urls 必须与串行一致")
        self.assertEqual(u5, ["https://a.example/1", "https://a.example/2",
                              "https://a.example/3"])
        self.assertEqual(c1, c5, "抓取调用次数/顺序应与串行一致")
        self.assertLess(d5, d1 * 0.75, "4 页并发应明显快于串行：%.2fs vs %.2fs" % (d5, d1))

    def test_官方md孪生页_抓到md就跳过html(self):
        calls = []

        def fake_fetch(u, cap=6000):
            calls.append(u)
            return None if "fail" in u else "OK:" + u + "x" * 300

        known = ["https://trustmrr.com/startup/x.md", "https://trustmrr.com/startup/x"]
        for workers in (1, 5):
            calls.clear()
            with _Env(workers, workers), \
                    mock.patch.object(A, "known_urls", lambda c, k=known: list(k)), \
                    mock.patch.object(A, "fetch_text", fake_fetch), \
                    mock.patch.object(A, "render_page", lambda *a, **k: None), \
                    mock.patch.object(A, "build_queries", lambda c: []):
                pages, used = A.collect_pages({"id": "x"}, max_pages=5)
            self.assertEqual(used, ["https://trustmrr.com/startup/x.md"])
            self.assertIn("https://trustmrr.com/startup/x.md", calls)
            self.assertNotIn("https://trustmrr.com/startup/x", calls,
                             "md 成功后不该再抓孪生 html")

    def test_搜索补料_并发保序且不多抓(self):
        calls = []

        def fake_fetch(u, cap=6000):
            calls.append(u)
            time.sleep(0.1)
            return "OK:" + u

        def fake_search(q, per_query=6):
            time.sleep(0.1)
            if q == "q1":
                return ["https://junk.zhihu.com/x", "https://s.example/a"]
            return ["https://s.example/b", "https://s.example/c"]

        outs = []
        for workers in (1, 5):
            calls.clear()
            with _Env(workers, workers), \
                    mock.patch.object(A, "known_urls", lambda c: []), \
                    mock.patch.object(A, "fetch_text", fake_fetch), \
                    mock.patch.object(A, "render_page", lambda *a, **k: None), \
                    mock.patch.object(A, "build_queries", lambda c: ["q1", "q2"]), \
                    mock.patch.object(A, "search", fake_search):
                pages, used = A.collect_pages({"id": "x"}, max_pages=3)
            outs.append((pages, used, list(calls)))
        self.assertEqual(outs[0], outs[1], "串行/并行结果、抓取清单完全一致")
        self.assertEqual(outs[0][1], ["https://s.example/a", "https://s.example/b",
                                      "https://s.example/c"])


class IngestWorkersTest(unittest.TestCase):
    def test_env解析与上限(self):
        with _Env("2", "3"):
            self.assertEqual(A._ingest_workers(), 3)
            self.assertEqual(A._fetch_workers(), 2)
        with mock.patch.dict(os.environ, {"CASE_LIB_INGEST_WORKERS": "99"}):
            self.assertEqual(A._ingest_workers(), 12)
        with mock.patch.dict(os.environ, {"CASE_LIB_INGEST_WORKERS": "abc"}):
            self.assertEqual(A._ingest_workers(), 5)
        with mock.patch.dict(os.environ, {"CASE_LIB_FETCH_WORKERS": "0"}):
            self.assertEqual(A._fetch_workers(), 1)


class VerifyManyTest(unittest.TestCase):
    def _run(self, workers, fail_id=""):
        calls = []
        lock = __import__("threading").Lock()

        def fake_verify(cand, admin, publish=False, min_score=0, log=None):
            with lock:
                calls.append(cand["id"])
            (log or (lambda m: None))("== %s  running" % cand["id"])
            time.sleep(0.15)
            if cand["id"] == fail_id:
                raise RuntimeError("boom")
            return {"id": cand["id"], "ok": True, "published": False, "verdict": "可发布"}

        cands = [{"id": "c%d" % i} for i in range(4)]
        emitted = []
        with mock.patch.object(A, "verify_one", fake_verify):
            t0 = time.perf_counter()
            res = A.verify_many(cands, object(), workers=workers, emit=emitted.append)
            dt = time.perf_counter() - t0
        return res, calls, emitted, dt

    def test_并发保持输入顺序且更快(self):
        r1, c1, e1, d1 = self._run(1)
        r5, c5, e5, d5 = self._run(4)
        self.assertEqual([x["cand"]["id"] for x in r5], ["c0", "c1", "c2", "c3"])
        self.assertEqual([x["result"]["verdict"] for x in r5], ["可发布"] * 4)
        self.assertEqual(len(c5), 4)
        self.assertEqual(len(e5), 8, "每条 1 行日志 + 1 空行")
        self.assertLess(d5, d1 * 0.75, "并发应明显快：%.2fs vs %.2fs" % (d5, d1))

    def test_单条异常不中断且计数正确(self):
        r, calls, emitted, _ = self._run(4, fail_id="c2")
        self.assertEqual(len(r), 4)
        errs = [x for x in r if x["error"] is not None]
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["cand"]["id"], "c2")
        self.assertTrue(any("[失败]" in ln for ln in emitted))

    def test_workers1_原串行回退(self):
        r, calls, emitted, _ = self._run(1)
        self.assertEqual(calls, ["c0", "c1", "c2", "c3"], "workers=1 应按原顺序串行")


class DraftTargetsTest(unittest.TestCase):
    def _run(self, workers, fail_id=""):
        def fake_draft_one(cid, slug, summ, retries=2, ev=None, article_ev=None):
            time.sleep(0.15)
            if cid == fail_id:
                return None, "无素材"
            return {"one_liner": "L:" + cid, "_problems": [], "_needs_human": False}, None

        targets = [("d%d" % i, "s%d" % i) for i in range(4)]
        stage = {}
        saves = []
        with mock.patch.object(DC, "draft_one", fake_draft_one):
            t0 = time.perf_counter()
            ok, fail = DC.draft_targets(targets, {}, {}, stage, sleep=0,
                                        workers=workers, save=lambda st: saves.append(len(st)),
                                        log=lambda *a, **k: None)
            dt = time.perf_counter() - t0
        return ok, fail, stage, saves, dt

    def test_并发起草_全部入stage且每条落盘(self):
        ok1, f1, s1, sv1, d1 = self._run(1)
        ok5, f5, s5, sv5, d5 = self._run(4)
        self.assertEqual((ok1, f1), (4, 0))
        self.assertEqual((ok5, f5), (4, 0))
        self.assertEqual(set(s5), {"d0", "d1", "d2", "d3"})
        self.assertEqual(s5["d0"]["one_liner"], "L:d0")
        self.assertEqual(len(sv5), 4, "每条成功都要调 save（每条落盘原语义）")
        self.assertEqual(s5, s1)
        self.assertLess(d5, d1 * 0.75, "并发应明显快：%.2fs vs %.2fs" % (d5, d1))

    def test_失败条计入fail不落盘(self):
        ok, fail, stage, saves, _ = self._run(4, fail_id="d1")
        self.assertEqual((ok, fail), (3, 1))
        self.assertNotIn("d1", stage)
        self.assertEqual(len(saves), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
