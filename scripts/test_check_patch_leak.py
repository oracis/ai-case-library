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
