# -*- coding: utf-8 -*-
"""`check_patch_leak` 的判据测试（不跑真实套件，只验判据本身）。"""

import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_patch_leak as C       # noqa: E402
import bilibili_publish as bp      # noqa: E402


class _FakeTest(object):
    def id(self):
        return "fake.Case.test_x"


class TestGrade(unittest.TestCase):
    def test_函数换成lambda算A(self):
        self.assertEqual(C.grade(len, lambda: 0), "A")

    def test_函数换成另一个函数也算A(self):
        """fake 顶替真函数 —— 这就是「假桩残留」的本来面目。"""
        self.assertEqual(C.grade(bp.publish_all, lambda *a, **k: True), "A")

    def test_类换成字符串算A(self):
        class K(object):
            pass
        self.assertEqual(C.grade(K, "not a class"), "A")

    def test_常量变化不算A(self):
        """数据集路径、缓存被填是正常副作用，报了会淹掉真问题。"""
        self.assertEqual(C.grade(9223, 9224), "B")
        self.assertEqual(C.grade("bilibili", "bilibili2"), "B")

    def test_常量被Mock顶替算A(self):
        from unittest import mock
        self.assertEqual(C.grade(9223, mock.Mock()), "A")


class TestCompare(unittest.TestCase):
    def test_属性消失算A(self):
        base = {"m": {"f": len, "x": 1}}
        now = {"m": {"x": 1}}
        hits = C.compare(base, now)
        self.assertEqual([(h[0], h[1], h[2]) for h in hits], [("m", "f", "A")])

    def test_新增键不报(self):
        """模块被 import 时才会填充的缓存是正常现象。"""
        base = {"m": {"f": len}}
        now = {"m": {"f": len, "_CACHE": {"a": 1}}}
        self.assertEqual(C.compare(base, now), [])

    def test_同一个对象不报(self):
        base = {"m": {"f": len}}
        self.assertEqual(C.compare(base, {"m": {"f": len}}), [])

    def test_整个模块消失算A(self):
        hits = C.compare({"gone": {"f": len}}, {})
        self.assertEqual(hits[0][2], "A")


class TestVerdict(unittest.TestCase):
    """阈值三态：0 干净 / 1..N 告警放行 / >N 失败。"""

    def test_clean(self):
        self.assertEqual(C.verdict(0, 0), ("ok", 0))
        self.assertEqual(C.verdict(0, 5), ("ok", 0))

    def test_within_threshold_warns_and_passes(self):
        self.assertEqual(C.verdict(1, 1), ("warn", 0))
        self.assertEqual(C.verdict(2, 2), ("warn", 0))

    def test_over_threshold_fails(self):
        self.assertEqual(C.verdict(1, 0), ("fail", 1))
        self.assertEqual(C.verdict(3, 2), ("fail", 1))

    def test_zero_threshold_never_warns(self):
        """默认口径：阈值 0 时不存在「告警放行」这条路径。"""
        for n in range(0, 11):
            self.assertIn(C.verdict(n, 0), (("ok", 0), ("fail", 1)),
                          "阈值 0 下只有 ok / fail，不能出现 warn")

    def test_warn_requires_positive_threshold(self):
        """负数阈值也不放行 —— 只有正数才存在「在阈值内」。"""
        for n in (1, 2, 3):
            for m in (0, -1, -10):
                self.assertEqual(C.verdict(n, m), ("fail", 1))


class TestParseMaxLeaks(unittest.TestCase):
    def test_default_zero(self):
        self.assertEqual(C.parse_max_leaks([]), (0, ""))

    def test_equals_form(self):
        self.assertEqual(C.parse_max_leaks(["--max-leaks=3"]), (3, ""))

    def test_space_form(self):
        self.assertEqual(C.parse_max_leaks(["--max-leaks", "3"]), (3, ""))

    def test_zero_explicit(self):
        self.assertEqual(C.parse_max_leaks(["--max-leaks=0"]), (0, ""))

    def test_not_an_int(self):
        v, err = C.parse_max_leaks(["--max-leaks=x"])
        self.assertIsNone(v)
        self.assertIn("整数", err)

    def test_negative_rejected(self):
        v, err = C.parse_max_leaks(["--max-leaks=-1"])
        self.assertIsNone(v)
        self.assertIn("负", err)


class TestCheckStructured(unittest.TestCase):
    """`check()` 必须从**返回值**给出结论 —— 发版闸据此判断，不解析打印文本。"""

    def _run(self, leak, max_leaks):
        rows = [("test_fake", 1, 0, 0, leak,
                 ["LEAK|t|m|f|function->function"] if leak else [])]
        real = C._subprocess_mode
        C._subprocess_mode = lambda mods: rows
        try:
            out = io.StringIO()
            got = C.check(["test_fake"], max_leaks, out=out)
        finally:
            C._subprocess_mode = real
        return got, out.getvalue()

    def test_ok(self):
        (status, rc, n), text = self._run(0, 0)
        self.assertEqual((status, rc, n), ("ok", 0, 0))
        self.assertIn("没有发现未还原的打桩", text)

    def test_warn_within_threshold(self):
        (status, rc, n), text = self._run(1, 1)
        self.assertEqual((status, rc, n), ("warn", 0, 1))
        self.assertIn("[WARN]", text)

    def test_fail_over_threshold(self):
        (status, rc, n), text = self._run(2, 1)
        self.assertEqual((status, rc, n), ("fail", 1, 2))
        self.assertIn("超过阈值", text)

    def test_zero_threshold_never_says_pass(self):
        """阈值 0 下出现泄漏：必须是失败口径，输出里不许出现「放行」。"""
        (status, rc, n), text = self._run(1, 0)
        self.assertEqual((status, rc, n), ("fail", 1, 1))
        self.assertIn("[!]", text)
        self.assertNotIn("放行", text)
        self.assertNotIn("没有发现未还原的打桩", text)

    def test_warn_with_zero_threshold_is_downgraded(self):
        """反证：就算 verdict 被改坏返回 warn，阈值 0 也必须当失败。"""
        rows = [("test_fake", 1, 0, 0, 1, ["LEAK|t|m|f|function->function"])]
        real_sub, real_verdict = C._subprocess_mode, C.verdict
        C._subprocess_mode = lambda mods: rows
        C.verdict = lambda n, m: ("warn", 0)
        try:
            status, rc, _ = C.check(["x"], 0, out=io.StringIO())
        finally:
            C._subprocess_mode, C.verdict = real_sub, real_verdict
        self.assertEqual((status, rc), ("fail", 1))

    def test_status_is_independent_of_output_text(self):
        """把 _emit 弄哑（不打印任何东西），status 仍然正确 ——
        证明结论不是从文本里「读」出来的。"""
        rows = [("test_fake", 1, 0, 0, 1, ["LEAK|t|m|f|function->function"])]
        real_sub, real_emit = C._subprocess_mode, C._emit
        C._subprocess_mode = lambda mods: rows
        C._emit = lambda *a, **k: None
        try:
            status, rc, n = C.check(["test_fake"], 2)
        finally:
            C._subprocess_mode, C._emit = real_sub, real_emit
        self.assertEqual((status, rc, n), ("warn", 0, 1))


class TestProbeEndToEnd(unittest.TestCase):
    """真的让它看一次「泄漏 → 报告」与「还原 → 静默」。"""

    def _probe(self, mutate=None):
        """先拍基线、再让 mutate 改全局、然后走一次 stopTest。"""
        res = C.Probe(io.StringIO(), True, 0)
        res.base = C.snap(C.script_modules())
        if mutate is not None:
            mutate()
        res.stopTest(_FakeTest())
        return [f for f in res.findings if f[3] == "A"]

    def test_泄漏会被抓到(self):
        old = bp.list_ids
        self.addCleanup(setattr, bp, "list_ids", old)
        hits = self._probe(lambda: setattr(bp, "list_ids", lambda: []))
        self.assertTrue(any(h[1] == "bilibili_publish" and h[2] == "list_ids"
                            for h in hits), "list_ids 被换成 lambda 必须报 A")

    def test_还原后静默(self):
        self.assertEqual(self._probe(), [])

    def test_只收scripts下的模块_排除测试自身(self):
        mods = C.script_modules()
        self.assertIn("bilibili_publish", mods)
        self.assertFalse([n for n in mods if n.startswith("test_")],
                         "测试模块自己的全局不在观察范围，否则每项都会报")


if __name__ == "__main__":
    unittest.main()
