#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wx_orphan_backfill 编排测试：只验调用顺序/参数/停止条件，不碰真实台账。"""
import os
import sys
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wx_orphan_backfill as W  # noqa: E402


class TestWxOrphanBackfill(unittest.TestCase):
    def _argv(self, *extra):
        return ["wx_orphan_backfill.py"] + list(extra)

    @patch("wx_orphan_backfill.subprocess.call")
    def test_默认两步干跑(self, call):
        call.return_value = 0
        with patch.object(sys, "argv", self._argv()):
            self.assertEqual(W.main(), 0)
        self.assertEqual(call.call_count, 2)
        for c, path in zip(call.call_args_list, W.STEPS):
            cmd = c.args[0]
            self.assertEqual(cmd[1], path)
            self.assertNotIn("--apply", cmd)

    @patch("wx_orphan_backfill.subprocess.call")
    def test_apply后默认干跑复验(self, call):
        call.return_value = 0
        with patch.object(sys, "argv", self._argv("--apply")):
            self.assertEqual(W.main(), 0)
        self.assertEqual(call.call_count, 4)
        for i, c in enumerate(call.call_args_list):
            has = "--apply" in c.args[0]
            self.assertEqual(has, i < 2)
            self.assertEqual(c.args[0][1], W.STEPS[i % 2])

    @patch("wx_orphan_backfill.subprocess.call")
    def test_no_verify只跑两步apply(self, call):
        call.return_value = 0
        with patch.object(sys, "argv", self._argv("--apply", "--no-verify")):
            self.assertEqual(W.main(), 0)
        self.assertEqual(call.call_count, 2)
        self.assertTrue(all("--apply" in c.args[0]
                            for c in call.call_args_list))

    @patch("wx_orphan_backfill.subprocess.call")
    def test_第一步失败立即停下(self, call):
        call.return_value = 1
        with patch.object(sys, "argv", self._argv("--apply")):
            self.assertEqual(W.main(), 1)
        self.assertEqual(call.call_count, 1)

    @patch("wx_orphan_backfill.os.path.isfile")
    @patch("wx_orphan_backfill.subprocess.call")
    def test_子步骤缺失直接拒绝(self, call, isfile):
        isfile.return_value = False
        with patch.object(sys, "argv", self._argv("--apply")):
            self.assertEqual(W.main(), 2)
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
