#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：生成器不得再产出薄稿（2026-12-13 用户红线）。

闸落在落盘路径 main()，不在 render()：render 是纯函数，调性/指纹单测
用合成 CASE 直接调它，不是要发布的稿，不该被字数拦。这里把两件事都钉死：
  1. 落盘前 guard_thickness 拦薄稿、放厚稿；main 薄稿不写盘且退出码非零；
  2. render 仍可被短 CASE 调用（不被闸误伤）；
  3. 两条落盘路径（LLM 扩写 / --no-llm 纯离线）都附调性体检注释，且幂等不重复。
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import gen_platform_md as GM  # noqa: E402


def _thick_md(n=2100):
    """够厚的正文（标题行不算数，正文实打实 >= n）。"""
    body = "工程取舍的具体边界与实现细节。" * 200
    return "# 标题\n\n## 小节\n\n" + body[:n] + "\n"


class TestBodyCharCount(unittest.TestCase):
    def test_标题行不算字数(self):
        self.assertEqual(GM.body_char_count("# 标题\n\n## 小节\n\n正文一二三"), 5)

    def test_html注释与markdown标记不凑数(self):
        md = "<!-- 这是注释不计入 -->\n# 标题\n\n**加粗**正文 `code`"
        # 只剩「加粗正文 code」去标记去空白
        self.assertEqual(GM.body_char_count(md), len("加粗正文code"))

    def test_空白不凑数(self):
        self.assertEqual(GM.body_char_count("  正 文 \n 一 二三 "), 5)


class TestThicknessGate(unittest.TestCase):
    def test_薄稿被拦(self):
        bad = GM.guard_thickness("cnblogs", "x", "# 标题\n\n只有几句话。")
        self.assertIsNotNone(bad)
        self.assertEqual(bad["level"], "block")
        self.assertIn("薄稿", bad["rule"])
        self.assertIn("cnblogs/x", bad["detail"])

    def test_厚稿放行(self):
        self.assertIsNone(GM.guard_thickness("cnblogs", "x", _thick_md()))

    def test_边界_1999拦_2000放(self):
        # 标题行不计，正文严格 1999 / 2000
        md1999 = "# 标题\n\n" + ("字" * 1999)
        md2000 = "# 标题\n\n" + ("字" * 2000)
        self.assertIsNotNone(GM.guard_thickness("csdn", "x", md1999))
        self.assertIsNone(GM.guard_thickness("csdn", "x", md2000))

    def test_真实case全部因薄被拦(self):
        """615 case 全过不了 2000——防止以后有人以为闸会大面积放行。"""
        cases = GM.load_cases()
        for cid in list(cases)[:20]:          # 抽样 20 条足够证明口径
            txt = GM.render("cnblogs", cases[cid])
            self.assertIsNotNone(
                GM.guard_thickness("cnblogs", cid, txt),
                "%s 是薄稿却没被拦（%d 字）" % (cid, GM.body_char_count(txt)))


class TestToneCommentsBoth(unittest.TestCase):
    """ensure_tone_comments：标题旁 + 文末各一份，幂等复位、单一源。"""

    def _case(self):
        return {"id": "demo", "name": "演示产品"}

    def test_markdown两处且字面一致(self):
        md = "# 演示标题\n\n## 小节\n\n正文内容足够多。" * 3
        out = GM.ensure_tone_comments("cnblogs", self._case(), md)
        self.assertEqual(out.count("<!-- 调性体检："), 2)
        self.assertRegex(out, r"<!-- 调性体检：[^\n]*-->\s*\n# ")
        comments = [ln for ln in out.split("\n") if "<!-- 调性体检：" in ln]
        self.assertEqual(len(comments), 2)
        self.assertEqual(comments[0], comments[1], "两处注释应字面一致")

    def test_html两种标题都覆盖(self):
        html = '<section>\n<h1 style="x">标题</h1>\n<p>正文</p>\n</section>'
        out = GM.ensure_tone_comments("wechat", self._case(), html)
        self.assertEqual(out.count("<!-- 调性体检："), 2)
        self.assertRegex(out, r"<!-- 调性体检：[^\n]*-->\s*\n<h1")

    def test_幂等_已有旧文末一份也不重复(self):
        """gen_thick 旧路径只留文末一份 → 复位重排，跑多次始终两处。"""
        md = "# 标题\n\n正文内容。" * 4
        old = md + "\n\n<!-- 调性体检：通过（cnblogs，硬禁忌 0 项） -->\n"
        once = GM.ensure_tone_comments("cnblogs", self._case(), old)
        twice = GM.ensure_tone_comments("cnblogs", self._case(), once)
        self.assertEqual(once.count("<!-- 调性体检："), 2)
        self.assertEqual(twice, once, "重复调用不应再追加")

    def test_无标题只附文末一份(self):
        """没有 # / <h1> 的纯文本：只在文末附一份，不崩。"""
        out = GM.ensure_tone_comments("wechat", self._case(), "一段没有标题的正文。")
        self.assertEqual(out.count("<!-- 调性体检："), 1)


class TestMain拒绝落盘(unittest.TestCase):
    def _case(self, thick):
        return {
            "id": "demo", "name": "Demo",
            "one_liner": "一个小产品。",
            "what_it_does": "做一件事。",
            "verdict": "结论。",
            "metrics": {"headline": "数字。"},
            "playbook": ["动作一"],
            "why_it_works": ["原因一"],
        }

    def test_薄稿不落盘且退出码非零(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(GM, "load_cases", return_value={"demo": self._case(False)}), \
                 mock.patch.object(GM, "render", return_value="# 标题\n\n薄稿正文。"), \
                 mock.patch.object(GM, "ROOT", tmp):
                rc = GM.main_from(["--ids", "demo", "--platforms", "cnblogs",
                                   "--no-llm"])
            fp = os.path.join(tmp, "drafts", "newbatch", "cnblogs", "demo.md")
            self.assertNotEqual(rc, 0, "薄稿被拦却返回成功码")
            self.assertFalse(os.path.exists(fp), "薄稿仍被写盘")

    def test_厚稿落盘且退出码零(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(GM, "load_cases", return_value={"demo": self._case(True)}), \
                 mock.patch.object(GM, "render", return_value=_thick_md()), \
                 mock.patch.object(GM, "ROOT", tmp):
                rc = GM.main_from(["--ids", "demo", "--platforms", "cnblogs"])
            fp = os.path.join(tmp, "drafts", "newbatch", "cnblogs", "demo.md")
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(fp), "厚稿未落盘")

    def test_no_llm路径成稿也带调性体检注释(self):
        """--no-llm 纯离线路径（render 直接出厚稿）也要附体检注释。"""
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(GM, "load_cases", return_value={"demo": self._case(True)}), \
                 mock.patch.object(GM, "render", return_value=_thick_md()), \
                 mock.patch.object(GM, "ROOT", tmp):
                rc = GM.main_from(["--ids", "demo", "--platforms", "cnblogs",
                                   "--no-llm"])
            fp = os.path.join(tmp, "drafts", "newbatch", "cnblogs", "demo.md")
            self.assertEqual(rc, 0)
            out = open(fp, encoding="utf-8").read()
            self.assertIn("<!-- 调性体检：", out, "--no-llm 路径成稿没带注释")
            self.assertEqual(out.count("<!-- 调性体检："), 2, "应标题旁+文末各一份")
            import re as _re
            self.assertRegex(out, r"<!-- 调性体检：[^\n]*-->\s*\n# ", "标题旁缺注释")
            # 注释不计数：剥掉注释后正文仍达标
            stripped = _re.sub(r"<!--.*?-->", "", out, flags=_re.S)
            self.assertGreaterEqual(GM.body_char_count(stripped), GM.MIN_THICK_CHARS)

    def test_ensure_tone_comment幂等(self):
        """已有注释就不再追加（LLM 路径的注释不被重复写）。"""
        md = _thick_md()
        once = GM.ensure_tone_comment("cnblogs", self._case(True), md)
        twice = GM.ensure_tone_comment("cnblogs", self._case(True), once)
        self.assertEqual(once.count("<!-- 调性体检："), 1)
        self.assertEqual(twice, once, "注释被重复追加")

    def test_overwrite也拦薄稿(self):
        """--overwrite 不能把人工厚稿洗回模板薄稿。"""
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "drafts", "newbatch", "cnblogs")
            os.makedirs(d)
            fp = os.path.join(d, "demo.md")
            with open(fp, "w", encoding="utf-8") as f:
                f.write("# 人工厚稿\n\n" + ("原正文" * 800))
            with open(fp, encoding="utf-8") as f:
                before = f.read()
            with mock.patch.object(GM, "load_cases", return_value={"demo": self._case(False)}), \
                 mock.patch.object(GM, "render", return_value="# 模板\n\n薄稿。"), \
                 mock.patch.object(GM, "ROOT", tmp):
                rc = GM.main_from(["--ids", "demo", "--platforms", "cnblogs",
                                   "--overwrite", "--no-llm"])
            self.assertNotEqual(rc, 0)
            with open(fp, encoding="utf-8") as f:
                after = f.read()
            self.assertEqual(after, before, "--overwrite 把厚稿洗成了薄稿")


class TestRender未被误伤(unittest.TestCase):
    def test_短CASE仍能render(self):
        """render 是纯函数，调性/指纹单测依赖它接受短稿。"""
        from test_platform_tone import CASE
        for p in GM.BUILDERS:
            txt = GM.render(p, CASE)
            self.assertTrue(txt.startswith("# "))
            self.assertLess(GM.body_char_count(txt), GM.MIN_THICK_CHARS,
                            "合成 CASE 本就该是薄稿，闸不该进 render")


if __name__ == "__main__":
    unittest.main(verbosity=2)
