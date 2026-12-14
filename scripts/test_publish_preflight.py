#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发前内容质检闸的回归测试（2026-12-14）。

钉住当天四类「发完才发现」的内容事故，防止复发：
  ① 注释被 escape 成可见文本（公众号 OpenTTD 已发正文读者可见）
  ② 样式丢失（同一篇稿几经改写后变裸字）
  ③ 分段无主次（一整块、不分小段）
  ④ 薄稿 + HTML 字数虚高（CSS 属性被算进正文）

以及闸的接入契约：publish_one 全平台都挂了 preflight，缺一个就是裸奔。
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import gen_platform_md as GM          # noqa: E402
import publish_preflight as PF        # noqa: E402
import publish_one as P               # noqa: E402


def _thick_html(n=2100):
    """带样式、带 h2、字数够厚的正常 HTML 稿。"""
    body = '<h2 style="font-weight:bold">小节</h2>' + \
           '<p style="margin:0.6em 0;">' + ("技" * n) + '</p>'
    return "<h1>标题</h1>" + body


class TestVisibleComment(unittest.TestCase):
    """① 注释被 escape 成可见文本 —— 12-14 公众号事故根因。"""

    def test_双重escape的调性注释被拦(self):
        # html.escape 后再 escape：<!-- → &amp;lt;!--，事故稿的真实形态
        html = ('<p style="margin:0.6em 0;">&amp;lt;!-- 调性体检：通过'
                '（wechat，硬禁忌 0 项） --&amp;gt;</p>' + _thick_html())
        fs = PF.scan("wechat", html, True)
        c = [f for f in fs if f["rule"] == "注释被渲染"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["level"], "block")
        self.assertIn("html.escape", c[0]["detail"])

    def test_单次escape的注释也被拦(self):
        html = '<p>&lt;!-- 内部注释 --&gt;</p>' + _thick_html()
        fs = PF.scan("wechat", html, True)
        self.assertTrue(any(f["rule"] == "注释被渲染" and f["level"] == "block"
                            for f in fs))

    def test_数字实体escape的注释也被拦(self):
        html = '<p>&#60;!-- 内部注释 --&gt;</p>' + _thick_html()
        self.assertTrue(any(f["rule"] == "注释被渲染"
                            for f in PF.scan("wechat", html, True)))

    def test_真注释放行(self):
        # 写稿用的真注释，发布脚本会剥，不算事故
        html = '<!-- 调性体检：通过（wechat，硬禁忌 0 项） -->' + _thick_html()
        self.assertFalse(any(f["rule"] == "注释被渲染"
                             for f in PF.scan("wechat", html, True)))


class TestStyleAndSections(unittest.TestCase):
    """②③ 样式丢失 / 分段无主次。"""

    def test_公众号裸样式判block(self):
        html = "<p>" + ("裸" * 2100) + "</p><h2>小节</h2>"
        fs = PF.scan("wechat", html, True)
        s = [f for f in fs if f["rule"] == "样式丢失"]
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["level"], "block")

    def test_其他平台裸样式只warn(self):
        html = "<p>" + ("裸" * 2100) + "</p><h2>小节</h2>"
        fs = PF.scan("bilibili2", html, True)
        s = [f for f in fs if f["rule"] == "样式丢失"]
        self.assertEqual(s[0]["level"], "warn", "非公众号平台不该硬拦样式")

    def test_带样式不误伤(self):
        fs = PF.scan("wechat", _thick_html(), True)
        self.assertFalse(any(f["rule"] == "样式丢失" for f in fs))

    def test_无h2判分段warn(self):
        html = '<p style="margin:0.6em 0;">' + ("正文" * 1100) + '</p>'
        fs = PF.scan("wechat", html, True)
        self.assertTrue(any(f["rule"] == "分段无主次" and f["level"] == "warn"
                            for f in fs))

    def test_markdown稿不判样式(self):
        md = "# 标题\n\n## 小节\n\n" + ("正文" * 1100)
        fs = PF.scan("cnblogs", md, False)
        self.assertFalse(any(f["rule"] in ("样式丢失", "分段无主次") for f in fs))


class TestThin(unittest.TestCase):
    """④ 薄稿 + HTML 字数虚高。"""

    def test_html的CSS属性不撑字数(self):
        para = '进去看一眼就懂了。'
        html = "".join(
            '<p style="font-weight:bold;font-size:19px;line-height:1.8;'
            'color:#222222;margin:12px 0;padding:4px 8px">%s</p>' % para
            for _ in range(10))
        fs = PF.scan("wechat", html, True)
        t = [f for f in fs if f["rule"] == "薄稿"]
        self.assertEqual(len(t), 1)
        self.assertIn("90 字", t[0]["detail"])      # 10 × 9 字，非 style 虚高

    def test_markdown薄稿用md口径(self):
        md = "# 标题\n\n只有一句话。"
        fs = PF.scan("cnblogs", md, False)
        self.assertTrue(any(f["rule"] == "薄稿" and f["level"] == "block"
                            for f in fs))

    def test_厚度复用生成侧常量(self):
        # 闸的下限必须与生成侧同一个源，不能各写一套 2000
        md = "# 标题\n\n## 小节\n\n" + ("字" * GM.MIN_THICK_CHARS)
        self.assertFalse(any(f["rule"] == "薄稿"
                             for f in PF.scan("cnblogs", md, False)))
        md_short = "# 标题\n\n" + ("字" * (GM.MIN_THICK_CHARS - 1))
        self.assertTrue(any(f["rule"] == "薄稿"
                            for f in PF.scan("cnblogs", md_short, False)))

    def test_读不到正文判未生效不是干净(self):
        fs, _t, _h = PF.check("wechat", "x", "/nonexistent/path.html")
        self.assertTrue(any(f["level"] == "block" and "未生效" in f["rule"]
                            for f in fs))

    def test_产物为空判未生效(self):
        fs, _t, _h = PF.check("wechat", "x", None)
        self.assertTrue(any(f["level"] == "block" for f in fs))


class TestCheckReadsRealPack(unittest.TestCase):
    """check() 从真实文件读正文，目录产物按 article.html 口径。"""

    def test_单文件html真读(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.html")
            with open(p, "w", encoding="utf-8") as f:
                f.write("&lt;!-- 泄漏的注释 --&gt;" + _thick_html())
            fs, text, is_html = PF.check("wechat", "x", p)
            self.assertTrue(is_html)
            self.assertIn("泄漏", text)
            self.assertTrue(any(f["rule"] == "注释被渲染" for f in fs))

    def test_目录产物读article_html(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "article.html"), "w", encoding="utf-8") as f:
                f.write("<p>内部注记不该发</p>" + _thick_html())
            fs, text, _h = PF.check("toutiao", "x", d)
            self.assertIn("内部注记", text)

    def test_note_json读body字段(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "note.json"), "w", encoding="utf-8") as f:
                json.dump({"title": "标题", "body": "&lt;!-- 注释 --&gt;" +
                           "正文" * 1100}, f, ensure_ascii=False)
            fs, text, _h = PF.check("xhs", "x", d)
            self.assertIn("正文", text)
            self.assertTrue(any(f["rule"] == "注释被渲染" for f in fs))


class TestPublishOneIntegration(unittest.TestCase):
    """闸必须接进 publish_one，否则等于没有。"""

    def test_全平台都挂了preflight(self):
        for platform, names in P.GATES.items():
            self.assertIn("preflight", names,
                          "%s 没挂发前质检闸 ⇒ 裸奔发布" % platform)
        self.assertIn("preflight", P.GATE_FN)

    def test_gate_fn存在且不依赖全局态(self):
        self.assertTrue(callable(P.GATE_FN["preflight"]))

    def test_gate读到事故产物会拦(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "bad.html")
            with open(p, "w", encoding="utf-8") as f:
                f.write(_thick_html().replace(
                    '<p style="margin:0.6em 0;">',
                    '<p style="margin:0.6em 0;">&amp;lt;!-- 调性体检 --&amp;gt;', 1))
            ok, why = P._gate_preflight("wechat", "x", p)
            self.assertFalse(ok)
            self.assertIn("注释", why)

    def test_gate读到干净产物放行(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "good.html")
            with open(p, "w", encoding="utf-8") as f:
                f.write(_thick_html())
            ok, why = P._gate_preflight("wechat", "x", p)
            self.assertTrue(ok, why)


if __name__ == "__main__":
    unittest.main(verbosity=2)
