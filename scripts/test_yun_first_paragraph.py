#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""yun_finalize.first_paragraph 回归测试（2026-12-25 阿里云简介截断事故）。

钉死两条判据：
  1. 绝不按字数硬切出半句（旧实现 `p[:limit]` 把 publbee 导语截在「按月」）；
  2. 首段本身是残句时不原样交出，要么顺延拼到完整句，要么返回空串。

纯函数测试，不起浏览器、不联网。
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import yun_finalize as F                                       # noqa: E402


class TestFirstParagraph(unittest.TestCase):
    def test_complete_first_sentence(self):
        body = "# 标题\n\n这是一句完整的话。\n\n## 下一节\n后续内容。"
        self.assertEqual(F.first_paragraph(body), "这是一句完整的话。")

    def test_truncated_lead_is_not_returned_as_is(self):
        """publbee 原文残句：旧实现把这句 80 字残句原样发成线上简介。"""
        body = ("换个角度，从资源与弹性的账本看这个形态：给 Amazon KDP"
                "（Kindle 出版）作者的一套 AI 工具箱：市场调研、关键词优化、"
                "AI 辅助写书和配图，按月\n\n这里不谈定价策略，只谈负载形状。\n")
        got = F.first_paragraph(body)
        self.assertTrue(got.endswith("。"), got)
        self.assertIn("负载形状", got)
        self.assertTrue(got.startswith("换个角度"))

    def test_long_paragraph_cuts_at_sentence_boundary(self):
        body = ("第一句足够长，" + "甲" * 60 + "。第二句不该进摘要。"
                + "乙" * 60 + "。")
        got = F.first_paragraph(body, limit=40)
        self.assertEqual(got, "")
        got = F.first_paragraph(body, limit=72)
        self.assertTrue(got.endswith("。"), got)
        self.assertNotIn("第二句", got)

    def test_no_sentence_end_anywhere_returns_empty(self):
        body = "一段没有句号的残句\n接一段同样没有句号的残句"
        self.assertEqual(F.first_paragraph(body), "")

    def test_skips_quote_and_boilerplate(self):
        body = "> 引用导语\n栏目：每期只讲一款游戏\n真正讲这个项目的句子。\n"
        self.assertEqual(F.first_paragraph(body), "真正讲这个项目的句子。")

    def test_publbee_draft_lead_complete(self):
        with open(os.path.join(ROOT, "drafts", "newbatch", "aliyun",
                               "publbee.md"), encoding="utf-8") as f:
            raw = f.read()
        from csdn_publish import split_md
        _, body = split_md(raw)
        got = F.first_paragraph(body)
        self.assertTrue(got.endswith("。"), got)
        self.assertFalse(got.endswith("按月"), got)


if __name__ == "__main__":
    unittest.main()
