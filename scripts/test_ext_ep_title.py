#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ext_ep_title 单一源单测：ext-ep-* 标题一律去期号、优先标题表。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ext_ep_title as E


class TestExtEpTitle(unittest.TestCase):
    def test_table_title_wins(self):
        self.assertEqual(
            E.title_for("ext-ep-019-vvvvvv", "游戏厅第19期：VVVVVV"),
            "VVVVVV，没有跳跃键的跳跃游戏")

    def test_strip_episode_no_variants(self):
        for raw in ("游戏厅第19期：VVVVVV", "第19期：VVVVVV", "第 19 期 - VVVVVV",
                    "游戏厅第019期·VVVVVV"):
            self.assertEqual(E.strip_episode_no(raw), "VVVVVV", raw)

    def test_non_ext_ep_keeps_default(self):
        self.assertEqual(E.title_for("medvi", "省掉的合规成本"), "省掉的合规成本")

    def test_unknown_ext_ep_strips_episode_no(self):
        self.assertEqual(E.title_for("ext-ep-999-unknown", "游戏厅第99期：某游戏"),
                         "某游戏")

    def test_empty_default(self):
        self.assertEqual(E.title_for("ext-ep-999-unknown", ""), "")


if __name__ == "__main__":
    unittest.main()
