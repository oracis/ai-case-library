#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：去 AI 味步骤（2026-12-13 用户「llm 扩写的，需要后面加一步，去 ai 味」）。

mock LLM，不打真网络。钉死：
  1. ai_smell 命中套话词表（复用 draft_case_text.BAN_PHRASES）；
  2. 改写后套话减少、数字保留 → 采用；
  3. 数字守卫：改写编了新数字 → 回退（de_ai 返回 None）；
  4. 数字保留率不足 → 回退；
  5. 变薄 → 回退；
  6. LLM 异常 / 格式不符 → 干净回退（不阻断）；
  7. bodies 数量不符 → 回退；
  8. 调性体检：改写引入新的平台硬禁忌（如腾讯云「可复制的玩法」）→ 回退；
     原文自带的硬禁忌、改写没新增 → 采用（只拦新增，不误伤）。
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import de_ai as DA           # noqa: E402
import gen_platform_md as GM  # noqa: E402

CASE = {"id": "d", "name": "Demo", "metrics": {"headline": "MRR $1200"}}
N = len(DA.TONE.profile("cnblogs")["sections"])


def body_with_smell(n=N, nums=""):
    base = "值得注意的是，这个产品通过赋能与闭环解决了用户的痛点。" * 20
    return (base + nums) * 1


def thick_clean(n=2200):
    return ("它把分散的账目归集到一张表里，按标签筛选。"
            "订阅价 19 美元，17 个活跃用户，这些是能确认的事实。") * 30


def fake(bodies):
    payload = json.dumps({"bodies": bodies}, ensure_ascii=False)
    return lambda m, **k: payload


class TestAiSmell(unittest.TestCase):
    def test_命中套话词表(self):
        s = "值得注意的是，它赋能了一站式解决方案，颠覆了行业。"
        hits = DA.ai_smell(s)
        self.assertIn("值得注意的是", hits)
        self.assertIn("赋能", hits)
        self.assertIn("一站式", hits)

    def test_干净文本无命中(self):
        self.assertEqual(DA.ai_smell("它按月订阅，十七个活跃用户付了钱。"), [])


class TestDeAi(unittest.TestCase):
    def test_改写去套话且数字保留(self):
        original = [thick_clean() + " 值得注意的是，它赋能了一站式服务。" for _ in range(N)]
        cleaned = [thick_clean() for _ in range(N)]   # 套话被删
        new, info = DA.de_ai("cnblogs", CASE, original, llm=fake(cleaned))
        self.assertEqual(info.get("deai"), "ok", info)
        self.assertIsNotNone(new)
        self.assertEqual(len(new), N)
        self.assertNotIn("赋能", "\n".join(new))
        self.assertIn("17", "\n".join(new))   # 数字保留

    def test_改写编数字被拒(self):
        original = [thick_clean() for _ in range(N)]
        bad = [thick_clean() + " 它服务了 88888 个用户。" for _ in range(N)]
        new, info = DA.de_ai("cnblogs", CASE, original, llm=fake(bad))
        self.assertIsNone(new)
        self.assertIn("数字", info.get("reason", ""))

    def test_数字保留率不足被拒(self):
        original = [thick_clean() + " MRR $1200，17 个订阅，客单价 $71。" for _ in range(N)]
        # 把所有数字润掉
        stripped = [thick_clean().replace("19", "").replace("17", "") for _ in range(N)]
        new, info = DA.de_ai("cnblogs", CASE, original, llm=fake(stripped))
        self.assertIsNone(new)
        self.assertIn("保留率", info.get("reason", ""))

    def test_变薄被拒(self):
        original = [thick_clean() for _ in range(N)]
        thin = ["太短" for _ in range(N)]
        new, info = DA.de_ai("cnblogs", CASE, original, llm=fake(thin), min_chars=2000)
        self.assertIsNone(new)
        self.assertIn("字", info.get("reason", ""))   # 变薄回退

    def test_LLM异常干净回退(self):
        def boom(m, **k):
            raise RuntimeError("timeout")
        new, info = DA.de_ai("cnblogs", CASE, [thick_clean() for _ in range(N)], llm=boom)
        self.assertIsNone(new)
        self.assertEqual(info.get("deai"), "skip")

    def test_格式不符干净回退(self):
        new, info = DA.de_ai("cnblogs", CASE, [thick_clean() for _ in range(N)],
                             llm=lambda m, **k: '{"bodies":["只有一节"]}')
        self.assertIsNone(new)
        self.assertIn("格式", info.get("reason", ""))

    def test_bodies数量不符回退(self):
        new, info = DA.de_ai("cnblogs", CASE, [thick_clean() for _ in range(N)] * 2,
                             llm=fake([thick_clean()] * N))
        self.assertIsNone(new)

    def test_调性体检_引入新硬禁忌回退(self):
        """改写引入原文没有的平台硬禁忌 → 回退原文。"""
        # 用 tencentcloud（硬禁忌「可复制的玩法」），原文干净、改写带入 → 应拦
        n = len(DA.TONE.profile("tencentcloud")["sections"])
        original = [thick_clean() for _ in range(n)]
        dirtied = [thick_clean() + " 这是一套可复制的玩法。" for _ in range(n)]
        new, info = DA.de_ai("tencentcloud", CASE, original, llm=fake(dirtied))
        self.assertIsNone(new, "引入调性硬禁忌却没回退")
        self.assertIn("调性", info.get("reason", ""))

    def test_调性体检_原文自带不误伤(self):
        """硬禁忌是原文自带的、改写并未新增 → 采用（只拦新增口径）。"""
        n = len(DA.TONE.profile("tencentcloud")["sections"])
        # 原文和改写都带「月入」体裁词 → tone_before == tone_after，无新增
        original = [thick_clean() + " 这块月入的部分先不展开。" for _ in range(n)]
        kept = [thick_clean() + " 这块月入的部分先不展开，详见正文。" for _ in range(n)]
        new, info = DA.de_ai("tencentcloud", CASE, original, llm=fake(kept))
        self.assertEqual(info.get("deai"), "ok", info)
        self.assertIsNotNone(new, "原文自带硬禁忌被误伤回退")
        self.assertIn("tone_before", info)
        self.assertIn("tone_after", info)


if __name__ == "__main__":
    unittest.main(verbosity=2)
