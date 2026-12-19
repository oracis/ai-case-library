#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ui_wait 回归锁（2026-12-18 发布提速新建）。

钉死四件事：
1. 条件成立就早退（轮询到第 N 拍立刻返回，不睡满）；
2. 条件不成立时最多等到 timeout（不增加最坏等待）；
3. check 抛异常 / eval 抛错一律当「未就绪」，不炸发布流程；
4. `CASE_LIB_FAST_WAIT=0` 退回固定 sleep（A/B 与回滚开关）。
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ui_wait as W                                           # noqa: E402


class FakeClock(object):
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def time(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(round(s, 4))
        self.t += s


class FakeCDP(object):
    def __init__(self, answers):
        self.answers = list(answers)
        self.evals = 0

    def eval(self, _js):
        self.evals += 1
        if not self.answers:
            return None
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


class WaitUntilTests(unittest.TestCase):
    def setUp(self):
        self.clk = FakeClock()
        self._p = mock.patch.object(W, "time", self.clk)
        self._p.start()
        self._e = mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": "1"})
        self._e.start()

    def tearDown(self):
        self._p.stop()
        self._e.stop()

    def test_early_exit_on_poll(self):
        # 第 3 拍成立：0.3 + 0.3 = 0.6s 就返回，远小于 timeout=16
        seq = [False, False, True]
        ok, waited = W.wait_until(lambda: seq.pop(0), 16.0, gap=0.3)
        self.assertTrue(ok)
        self.assertAlmostEqual(waited, 0.6, places=3)
        self.assertLess(waited, 16.0)

    def test_immediate_true_no_sleep(self):
        ok, waited = W.wait_until(lambda: True, 10.0)
        self.assertTrue(ok)
        self.assertEqual(waited, 0.0)
        self.assertEqual(self.clk.sleeps, [])

    def test_timeout_same_as_fixed_sleep(self):
        ok, waited = W.wait_until(lambda: False, 7.0, gap=0.3)
        self.assertFalse(ok)
        self.assertAlmostEqual(waited, 7.0, places=3)
        # 等满也不超过原 sleep 上限
        self.assertLessEqual(sum(self.clk.sleeps), 7.0 + 1e-6)

    def test_exception_is_not_ready(self):
        def boom():
            raise RuntimeError("Execution context was destroyed")
        ok, waited = W.wait_until(boom, 2.0, gap=0.25)
        self.assertFalse(ok)
        self.assertAlmostEqual(waited, 2.0, places=3)

    def test_dwell_requires_continuous_true(self):
        # 抖一下（True→False→True→True）不算；需连续成立 0.3s
        seq = [True, False, True, True, True, True, True]
        ok, waited = W.wait_until(lambda: seq.pop(0) if seq else True,
                                  5.0, gap=0.2, dwell=0.3)
        self.assertTrue(ok)
        # 第 1 拍 True 后掉了；第 3 拍 True 起算，经过 0.2+0.2=0.4 >= 0.3 才过
        self.assertGreaterEqual(waited, 0.4)
        self.assertLess(waited, 5.0)

    def test_min_wait_floor(self):
        ok, waited = W.wait_until(lambda: True, 5.0, gap=0.2, min_wait=0.5)
        self.assertTrue(ok)
        self.assertGreaterEqual(waited, 0.5)
        self.assertLess(waited, 1.0)

    def test_disabled_falls_back_to_fixed_sleep(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": "0"}):
            self.assertFalse(W.enabled())
            ok, waited = W.wait_until(lambda: True, 5.0)
            self.assertFalse(ok, "关闭早退时不该跑条件")
            self.assertEqual(waited, 5.0)
            self.assertEqual(self.clk.sleeps, [5.0])

    def test_wait_value_disabled_sleeps_then_reads_final(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": "0"}):
            calls = []

            def _fetch():
                calls.append(1)
                return "OK"
            v, waited = W.wait_value(_fetch, 2.0, gap=0.1)
            self.assertEqual(v, "OK", "关闭早退时应睡满后读一次最终值")
            self.assertEqual(waited, 2.0)
            self.assertEqual(self.clk.sleeps, [2.0],
                             "等待期间不该轮询，只睡满一次")
            self.assertEqual(len(calls), 1)

    def test_env_leave_off_aliases(self):
        for v in ("0", "false", "OFF", "no"):
            with mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": v}):
                self.assertFalse(W.enabled(), v)
        for v in ("1", "", "true", "yes"):
            with mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": v}):
                self.assertTrue(W.enabled(), v)


class WaitJsTests(unittest.TestCase):
    def setUp(self):
        self.clk = FakeClock()
        self._p = mock.patch.object(W, "time", self.clk)
        self._p.start()
        self._e = mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": "1"})
        self._e.start()

    def tearDown(self):
        self._p.stop()
        self._e.stop()

    def test_wait_js_survives_eval_errors_and_returns_early(self):
        cdp = FakeCDP([RuntimeError("nav"), ValueError("x"), "", "ok", True])
        ok, waited = W.wait_js(cdp, "expr", 5.0, gap=0.2)
        self.assertTrue(ok)
        self.assertLess(waited, 5.0)
        self.assertEqual(cdp.evals, 4)

    def test_wait_value_returns_last_on_timeout(self):
        vals = ["", "", ""]
        v, waited = W.wait_value(lambda: vals.pop(0) if vals else "", 1.0,
                                 gap=0.25)
        self.assertFalse(v)
        self.assertAlmostEqual(waited, 1.0, places=3)

    def test_wait_value_early_truthy(self):
        vals = ["", "SMALL:700", "https://img/x.png"]
        v, waited = W.wait_value(lambda: vals.pop(0), 4.0, gap=0.3)
        self.assertEqual(v, "SMALL:700")
        self.assertAlmostEqual(waited, 0.3, places=3)

    def test_wait_card_skips_empty_json_shapes(self):
        vals = ["{}", "[]", "", '{"cover":"http://x"}']
        v = W.wait_card(FakeCDP(vals), "CARD", 3.0, gap=0.25)
        self.assertEqual(v, '{"cover":"http://x"}')

    def test_wait_card_direct(self):
        class C(object):
            def __init__(self): self.seq = ["{}", "", '{"cover":"u"}']
            def eval(self, _js): return self.seq.pop(0) if self.seq else None
        v = W.wait_card(C(), "CARD", 3.0, gap=0.2)
        self.assertEqual(v, '{"cover":"u"}')


class RealClockSanity(unittest.TestCase):
    def test_immediate_condition_returns_fast_for_real(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_FAST_WAIT": "1"}):
            import time as _t
            t0 = _t.time()
            ok, waited = W.wait_until(lambda: True, 3.0)
            self.assertTrue(ok)
            self.assertLess(_t.time() - t0, 0.2)
            self.assertLess(waited, 0.2)


if __name__ == "__main__":
    unittest.main()
