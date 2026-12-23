#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：薄稿自动调 LLM 扩写成厚稿，全程无人工（2026-12-13 用户要求）。

mock LLM，不打真网络。钉死：
  1. 够厚且干净 → 扩写成功落盘内容；
  2. 数字守卫：编素材里没有的数字 → 废稿；
  3. 用户硬红线：快照时点/直读/verification → 废稿；
  4. 措辞 scrub：已验证收入等强断言被确定性洗掉；
  5. 次数守卫：输出 bodies 数量/格式不对 → 失败；
  6. 重试：第一次不够厚，第二次够厚 → 成功；
  7. LLM 异常 → 干净失败，不静默落薄稿；
  8. 调性体检结果写进成稿末尾 HTML 注释（不影响字数/红线闸）。
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import gen_thick as GT        # noqa: E402
import gen_platform_md as GM  # noqa: E402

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

HEADINGS = [GT.re.sub(r"\{.*?\}", "", h).strip()
            for h, _ in GT.TONE.profile("cnblogs")["sections"]]
N = len(HEADINGS)


def thick_body(marker="具体的工程取舍与边界条件。"):
    return marker * 40          # 每节 ~520 字，4 节 → 2000+


def fake_llm(bodies, calls=None):
    """返回一个 mock llm，输出 bodies 的 JSON。"""
    payload = json.dumps({"bodies": bodies}, ensure_ascii=False)

    def _fn(messages, **kw):
        if calls is not None:
            calls.append(kw)
        return payload
    return _fn


class TestExpand(unittest.TestCase):
    def test_够厚且干净_扩写成功(self):
        bodies = [thick_body() for _ in range(N)]
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
        self.assertTrue(info.get("ok"), info)
        self.assertIsNotNone(md)
        self.assertGreaterEqual(GM.body_char_count(md), GM.MIN_THICK_CHARS)
        # 标题/小标题/正文齐全（标题旁有注释，剥掉后应以 # 开头）
        import re as _re
        self.assertTrue(_re.sub(r"<!--.*?-->", "", md, flags=_re.S).lstrip().startswith("# "))
        for h in HEADINGS:
            self.assertIn(h, md)

    def test_调性体检结果写进成稿(self):
        """调性体检结果以 HTML 注释附在成稿末尾，且不影响字数/红线闸。"""
        bodies = [thick_body() for _ in range(N)]
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
        self.assertTrue(info.get("ok"), info)
        # 文末有调性体检注释
        self.assertIn("<!-- 调性体检：", md)
        self.assertIn("调性体检：通过", md)          # cnblogs 这条 case 体检通过
        self.assertEqual(info.get("tone_issues"), [])
        # 注释不污染正文：字数按剥注释口径仍达标，红线扫描干净
        self.assertGreaterEqual(GM.body_char_count(md), GM.MIN_THICK_CHARS)
        import meta_scrub as MS
        self.assertEqual(MS.scan(md), [])

    def test_调性体检命中也如实写进成稿(self):
        """体检命中项也写进注释（如实报告，不是只报通过）。直接测纯函数。"""
        # 造一篇 tencentcloud 命中「商业拆解体裁」的成稿
        md = "# 标题\n\n正文。\n\n这是一套可复制的玩法，月入过万。"
        issues, comment = GT.tone_report("tencentcloud", CASE, md)
        self.assertTrue(issues, "应命中腾讯云体裁禁忌")
        self.assertIn("调性体检：命中", comment)
        self.assertIn(issues[0], comment)

    def test_数字守卫_编数字被拒(self):
        bodies = [thick_body() for _ in range(N)]
        bodies[0] += " 它有 88888 个用户。"     # 素材里没有的数字
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
        self.assertIsNone(md)
        self.assertIn("数字", info.get("error", ""))

    def test_硬红线_快照直读被改掉(self):
        """2026-12-13 用户：碰见就修改掉，不是废稿拒绝——稿照样出，红线词被清。"""
        for banned in ("支付网关直读数据为：MRR $1200", "是快照而不是现值",
                       "到 2026-10-14 的快照时点", "verification=stripe"):
            bodies = [thick_body() for _ in range(N)]
            bodies[0] += " " + banned
            md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿",
                                          llm=fake_llm(bodies))
            self.assertTrue(info.get("ok"), "红线「%s」不该废稿，应改掉：%s" % (banned, info))
            self.assertIsNone(GT.check_hard_red(md), "成稿仍带红线「%s」" % banned)
            self.assertNotIn("不是现值", md)
            self.assertNotIn("verification", md)

    def test_正常数字_不误伤(self):
        """素材里出现过的数字（1200/40）不该被数字守卫拦。"""
        bodies = [thick_body() for _ in range(N)]
        bodies[0] += " 当前 MRR $1200，40 个订阅。"
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
        self.assertTrue(info.get("ok"), info)

    def test_措辞scrub_已验证收入被洗掉(self):
        bodies = [thick_body() for _ in range(N)]
        bodies[1] += " 近 30 天已验证收入 $500。"
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
        # scrub 后不应残留「已验证收入」
        self.assertNotIn("已验证收入", md or "")

    def test_bodies格式不对_失败(self):
        bad = json.dumps({"bodies": ["只有一节"]}, ensure_ascii=False)
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿",
                                      llm=lambda m, **k: bad)
        self.assertIsNone(md)
        self.assertIn("格式", info.get("error", ""))

    def test_重试_第一次薄第二次厚(self):
        seq = [json.dumps({"bodies": ["太短" for _ in range(N)]}, ensure_ascii=False),
               json.dumps({"bodies": [thick_body() for _ in range(N)]}, ensure_ascii=False)]
        it = iter(seq)

        def _llm(messages, **kw):
            sys_prompt = messages[0]["content"]
            if "文字编辑" in sys_prompt:
                # 去AI味调用：原样返回扩写稿的结构（不消耗扩写 seq）
                user = messages[1]["content"]
                n = user.count("【节】")
                return json.dumps({"bodies": [thick_body() for _ in range(n)]},
                                  ensure_ascii=False)
            return next(it)

        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=_llm)
        self.assertTrue(info.get("ok"), info)
        self.assertEqual(info.get("attempt"), 2)

    def test_平台模板closing红线不进成稿(self):
        """cnblogs/aliyun 的存量模板 closing 自带「不是现值/快照」，端到端实测抓到。"""
        bodies = [thick_body() for _ in range(N)]
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
        self.assertTrue(info.get("ok"), info)
        self.assertIsNone(GT.check_hard_red(md), "成稿仍带平台模板的红线词")

    def test_LLM异常_干净失败不落薄稿(self):
        def boom(m, **k):
            raise RuntimeError("network down")
        md, info = GT.expand_with_llm("cnblogs", CASE, "# t\n\n薄稿", llm=boom)
        self.assertIsNone(md)
        self.assertIn("LLM 调用失败", info.get("error", ""))


class TestGuards(unittest.TestCase):
    def test_hard_red_命中证据(self):
        self.assertIsNotNone(GT.check_hard_red("这是支付网关直读的数据。"))
        self.assertIsNone(GT.check_hard_red("这是一段干净的正文。"))

    def test_allowed_numbers_来自整个case(self):
        nums = GT.allowed_numbers(CASE)
        self.assertIn(1200.0, nums)
        self.assertIn(40.0, nums)


# 2026-12-23：gen_thick 6 处 MS.scrub 全部补上 scrub_result_safe，破损回退原文。
BROKEN_BRACKET = "MRR $492（TrustMRR 从支付网关 API 直读，2026-10-14 同步，RevenueCat (API key)）。"
BROKEN_PARTICLE = "收入数字来自 TrustMRR 的支付网关 API 直读快照，方式是 Dodo Payments 的 API key，同步日为 2026-11-01。"


def fake_section_llm(bodies):
    """按 prompt 的节号返回对应正文（供 _expand_sections 生产路径单测用）。"""
    import re as _re

    def _fn(messages, **kw):
        m = _re.search(r"现在只写第 (\d+) 节", messages[1]["content"])
        idx = int(m.group(1)) - 1 if m else 0
        return json.dumps({"body": bodies[idx]}, ensure_ascii=False)
    return _fn


def _patch_broken_scrub(at_call):
    """让第 at_call 次 MS.scrub 产出「（。」病句，其余走真实实现。

    注入点放在 MS.scrub 而非 _safe_scrub，确保被守卫的 `scrub_result_safe`
    判定真实运行，从而逐入口钉死「破损回退原文」。
    """
    from unittest import mock
    import meta_scrub as MS
    real = MS.scrub
    count = [0]

    def patched(text, is_html=False):
        count[0] += 1
        if count[0] == at_call:
            return text + "（。", 1
        return real(text, is_html=is_html)

    return mock.patch.object(MS, "scrub", side_effect=patched), count


class TestSafeScrub(unittest.TestCase):
    """生成侧破损守卫：改写引入残句/丢数字则回退原文（与发布侧同口径）。"""

    def test_破损回退原文_给出原因(self):
        from unittest import mock
        import meta_scrub as MS
        # 规则边界收紧后，这两条真实原文一次过守卫，不再需要回退
        for raw, expect in ((BROKEN_BRACKET, "MRR $492。"),
                            (BROKEN_PARTICLE, "收入数字来自 TrustMRR，方式是 Dodo Payments 的 API key，同步日为 2026-11-01。")):
            new, hits, reason = GT._safe_scrub(raw)
            self.assertEqual(new, expect)
            self.assertEqual(hits, 1)
            self.assertEqual(reason, "")
            self.assertEqual(MS.scan(new), [])
        # 守卫本身：改写一旦引入破损仍回退原文并给出原因
        for raw, bad, expect in (
                ("MRR $492，是快照不是现值。", "MRR $492（。", "孤立左括号"),
                ("收入数字来自 TrustMRR 的支付网关 API 直读快照，方式是按月订阅。",
                 "收入数字来自 TrustMRR 的，方式是按月订阅。", "残句助词")):
            with mock.patch.object(MS, "scrub", return_value=(bad, 1)):
                new, hits, reason = GT._safe_scrub(raw)
            self.assertEqual(new, raw, "破损应回退原文")
            self.assertEqual(hits, 0)
            self.assertIn(expect, reason)

    def test_正常红线照常改写(self):
        raw = "到 2026-10-14 的快照时点，收入以公开记录为准。"
        new, hits, reason = GT._safe_scrub(raw)
        self.assertEqual(reason, "")
        self.assertGreater(hits, 0)
        self.assertNotIn("快照时点", new)

    def test_整篇路径_每处scrub入口都拦破损(self):
        """expand_with_llm 整篇路径：逐段 N 处 + 成稿兜底 1 处，共 N+1 处。"""
        from unittest import mock
        bodies = [thick_body() for _ in range(N)]
        for at in range(1, N + 2):
            with self.subTest(at=at):
                patcher, count = _patch_broken_scrub(at)
                with patcher:
                    md, info = GT.expand_with_llm(
                        "cnblogs", CASE, "# t\n\n薄稿", llm=fake_llm(bodies))
                self.assertTrue(info.get("ok"), info)
                self.assertGreaterEqual(count[0], N + 1)
                self.assertNotIn("（。", md or "", "第 %d 处入口漏了破损守卫" % at)

    def test_fast路径_每处scrub入口都拦破损(self):
        """_expand_sections 生产路径：单节 1 处 + assemble 3 处，共 4 处。"""
        from unittest import mock
        bodies = [thick_body() for _ in range(N)]
        for at in range(1, 5):
            with self.subTest(at=at):
                patcher, count = _patch_broken_scrub(at)
                with mock.patch.object(GT, "fast_mode", return_value=True), \
                        mock.patch.object(GT.A, "llm", fake_section_llm(bodies)), \
                        patcher:
                    md, info = GT.expand_with_llm(
                        "cnblogs", CASE, "# t\n\n薄稿", llm=None)
                self.assertTrue(info.get("ok"), info)
                self.assertGreaterEqual(count[0], 4)
                self.assertNotIn("（。", md or "", "第 %d 处入口漏了破损守卫" % at)


if __name__ == "__main__":
    unittest.main(verbosity=2)
