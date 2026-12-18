#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：写稿按节并行路径（2026-12-18 huashu-flash 提速）的解析与守卫。

mock LLM（不打真网络），钉死：
  1. 4 节并行假数据 → 全部守卫通过、注释 2 处、调用恰好 4 次；
  2. 某一节编数字 → 只重试该节，最终成功；
  3. 某一节过短 → 只重试该节，最终成功；
  4. 单节持续过短 → 干净失败不落薄稿；
  5. _parse_section 兼容 body/content/bodies/markdown/坏 JSON。
"""
import json
import re
import sys
import unittest
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import gen_thick as GT        # noqa: E402
import gen_platform_md as GM  # noqa: E402
import platform_tone as T     # noqa: E402
import meta_scrub as MS       # noqa: E402

CASE = {
    "id": "demo", "name": "Demo 工具", "one_liner": "一个帮人记账的工具，MRR $1200。",
    "what_it_does": "它把零散账目归集到一张表，支持按标签筛选。",
    "how_it_makes_money": "按月订阅，具体定价未公开。",
    "verdict": "它卖的是省下来的对账时间。",
    "metrics": {"headline": "MRR $1200", "subscriptions": 40},
    "why_it_works": ["40 个订阅说明有稳定需求"],
    "playbook": ["先把账目归集再做筛选"],
    "uncertain": ["团队规模未公开"],
}
HEADINGS = [re.sub(r"\{.*?\}", "", h).strip()
            for h, _ in T.profile("cnblogs")["sections"]]


def body(n=50):
    return "具体的工程取舍与边界条件。" * n      # 13*50 = 650 字


def section_llm(seq=None):
    """返回 (fn, calls)；seq 为按调用顺序的 body 字符串列表，用完后回落到长正文。"""
    calls = []
    seq = list(seq or [])

    def _fn(messages, **kw):
        calls.append(messages)
        if seq:
            text = seq.pop(0)
        else:
            text = body()
        return json.dumps({"body": text}, ensure_ascii=False)
    return _fn, calls


class TestSections(unittest.TestCase):
    def test_按节并行_全部守卫通过(self):
        fn, calls = section_llm()
        md, info = GT._expand_sections("cnblogs", CASE, HEADINGS, fn)
        self.assertTrue(info.get("ok"), info)
        self.assertGreaterEqual(GM.body_char_count(md), GM.MIN_THICK_CHARS)
        self.assertEqual(len(calls), 4)
        self.assertEqual(md.count("<!-- 调性体检："), 2)
        self.assertEqual(MS.scan(md), [])
        for h in HEADINGS:
            self.assertIn(h, md)

    def test_单节编数字_只重试该节(self):
        fn, calls = section_llm([body() + " 它有 88888 个用户。"])
        md, info = GT._expand_sections("cnblogs", CASE, HEADINGS, fn)
        self.assertTrue(info.get("ok"), info)
        self.assertEqual(len(calls), 5)           # 4 节 + 重试 1 次
        self.assertNotIn("88888", md)

    def test_单节过短_只重试该节(self):
        fn, calls = section_llm(["太短"])
        md, info = GT._expand_sections("cnblogs", CASE, HEADINGS, fn)
        self.assertTrue(info.get("ok"), info)
        self.assertEqual(len(calls), 5)
        self.assertGreaterEqual(GM.body_char_count(md), GM.MIN_THICK_CHARS)

    def test_单节持续过短_干净失败(self):
        fn = lambda messages, **kw: json.dumps({"body": "太短"}, ensure_ascii=False)
        md, info = GT._expand_sections("cnblogs", CASE, HEADINGS, fn)
        self.assertIsNone(md)
        self.assertIn("失败", info.get("error", ""))

    def test_parse_section_兼容多形状(self):
        self.assertEqual(GT._parse_section('{"body":"甲"}'), "甲")
        self.assertEqual(GT._parse_section('{"content":"乙"}'), "乙")
        self.assertEqual(GT._parse_section('{"bodies":["丙"]}'), "丙")
        self.assertEqual(GT._parse_section("## 标题\n\n正文内容"), "正文内容")
        self.assertEqual(GT._parse_section('{"body":'), "")

    def test_fast路径端点记录不串(self):
        """线程内 _gen_one_section 能正常返回 endpoint 字段（由 _expand_sections 填）。"""
        fn, _ = section_llm()
        md, info = GT._expand_sections("zhihu", CASE, HEADINGS, fn)
        self.assertTrue(info.get("ok"), info)
        self.assertIn("endpoint", info)

    def test_单节请求预算1500(self):
        """2026-12-18：单节 600~700 字只需 350~560 token，上限 1500 足够且退化时少烧一半。"""
        seen = []

        def fn(messages, **kw):
            seen.append(kw.get("max_tokens"))
            return json.dumps({"body": body()}, ensure_ascii=False)

        md, info = GT._expand_sections("cnblogs", CASE, HEADINGS, fn)
        self.assertTrue(info.get("ok"), info)
        self.assertEqual(GT.SECTION_MAX_TOKENS, 1500)
        self.assertEqual(seen, [1500, 1500, 1500, 1500])


if __name__ == "__main__":
    unittest.main(verbosity=2)
