#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云推广引流闸回归测试（2026-12-22，2818056 驳回后固化）。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import tc_content_guard as TCG  # noqa: E402
import publish_one as P         # noqa: E402

TC_DIR = os.path.join(ROOT, "drafts", "newbatch", "tencentcloud")


class TestTcContentGuard(unittest.TestCase):
    def test_approved_drafts_zero_false_positive(self):
        """2026-12-19~21 四篇真实过审稿必须零命中。"""
        for name in ("advanced-gsc-mcp.md", "genius-ai.md", "sandra-ai.md",
                     "tool-site-teardown.md"):
            with self.subTest(name=name):
                with open(os.path.join(TC_DIR, name), encoding="utf-8") as f:
                    txt = f.read()
                self.assertEqual(TCG.scan("", txt), [], name)

    def test_rejected_draft_hits(self):
        """2818056 被驳回的正文（复用的 csdn 版）必须命中多项。"""
        with open(os.path.join(ROOT, "drafts", "newbatch", "csdn",
                               "downconvert-sketchup-files.md"), encoding="utf-8") as f:
            txt = f.read()
        hits = TCG.scan("", txt)
        self.assertTrue(any("全大写产品名直出" in h for h in hits))
        self.assertTrue(any("下载型工具" in h for h in hits))
        self.assertTrue(any("免费试用" in h for h in hits))

    def test_all_caps_open(self):
        ok, why = TCG.check("某个标题", "DOWNCONVERT SKETCHUP FILES 是面向 SketchUp 的工具。")
        self.assertFalse(ok)
        self.assertIn("全大写产品名直出", why)

    def test_promo_phrases(self):
        for phrase in ("免费试用", "立即下载", "点击下载", "访问官网",
                       "提交文件，拿到结果", "限时优惠"):
            with self.subTest(phrase=phrase):
                ok, _ = TCG.check("", "本文讨论工程问题。" + phrase)
                self.assertFalse(ok)

    def test_ops_phrases(self):
        for phrase in ("转化率", "获客门槛", "护城河"):
            with self.subTest(phrase=phrase):
                ok, _ = TCG.check("", "这一节的" + phrase + "值得讨论。")
                self.assertFalse(ok)

    def test_abstract_hits(self):
        ok, why = TCG.check("技术标题", "这是纯工程正文。", "免费试用这个工具")
        self.assertFalse(ok)
        self.assertIn("摘要", why)

    def test_plain_engineering_passes(self):
        ok, _ = TCG.check("三维模型文件跨版本迁移：能力集差异与语义保真",
                          "版本差异意味着数据结构与字段含义的变化。\n\n"
                          "把无损映射、有损降级与信息丢弃分开处理，再回读校验结果。")
        self.assertTrue(ok)

    def test_gate_registered_in_publish_one(self):
        self.assertIn("tcpromo", P.EXTRA_GATES["tencentcloud"])
        self.assertIn("tcpromo", P.GATE_ORDER)
        self.assertIs(P.GATE_FN["tcpromo"], P._gate_tcpromo)

    def test_gate_fn_on_real_files(self):
        # 原始产品宣传稿（csdn 版，2818056 首提被驳回的正文）必须被拦
        bad = os.path.join(ROOT, "drafts", "newbatch", "csdn",
                           "downconvert-sketchup-files.md")
        ok, why = P._gate_tcpromo("tencentcloud", "downconvert-sketchup-files", bad)
        self.assertFalse(ok)
        self.assertIn("推广引流", why)
        # 原地重提的纯工程改稿 + 已过审真实稿都必须放行
        rewritten = os.path.join(ROOT, "drafts", "newbatch", "tencentcloud",
                                 "downconvert-sketchup-files.md")
        ok_r, why_r = P._gate_tcpromo("tencentcloud", "downconvert-sketchup-files", rewritten)
        self.assertTrue(ok_r, why_r)
        good = os.path.join(TC_DIR, "advanced-gsc-mcp.md")
        ok2, _ = P._gate_tcpromo("tencentcloud", "advanced-gsc-mcp", good)
        self.assertTrue(ok2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
