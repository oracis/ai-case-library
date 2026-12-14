#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：out/articles 两条公众号生成路径也附调性体检注释（2026-12-13 用户确认）。

两条路径与 drafts 成稿路径共用同一单一源 `gen_platform_md.ensure_tone_comments`，
幂等附在标题旁 + 文末各一份。钉死：
  1. make_article.main() 的 md + html 产物标题旁/文末都带注释、不重复；
  2. gen_anti_articles.main() 的 html 产物标题旁/文末都带注释、不重复；
  3. HTML 末尾追加注释不破坏原有 HTML 注释（banner / 标题提示）。
不联网：make_article 的 build_titles/build_sections 是纯模板。
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


class TestOutArticleToneComment(unittest.TestCase):

    def test_make_article_md_html都带注释(self):
        import make_article as M
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["make_article", "--id", "citron-app",
                    "--format", "both", "--out", tmp]
            with mock.patch.object(sys, "argv", argv):
                M.main()
            mdp = os.path.join(tmp, "citron-app.md")
            htmlp = os.path.join(tmp, "citron-app.html")
            self.assertTrue(os.path.exists(mdp), "md 未生成")
            self.assertTrue(os.path.exists(htmlp), "html 未生成")
            md = open(mdp, encoding="utf-8").read()
            html = open(htmlp, encoding="utf-8").read()
        # md：标题旁 + 文末各一份
        self.assertEqual(md.count("<!-- 调性体检："), 2, "md 应标题旁+文末各一份")
        self.assertRegex(md, r"<!-- 调性体检：[^\n]*-->\s*\n# ", "md 标题旁缺注释")
        # html：标题旁 + 文末各一份
        self.assertEqual(html.count("<!-- 调性体检："), 2, "html 应标题旁+文末各一份")
        self.assertRegex(html, r"<!-- 调性体检：[^\n]*-->\s*\n<h1", "html 标题旁缺注释")

    def test_gen_anti_html标题旁与文末各带注释且保留banner(self):
        import gen_anti_articles as A
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(A, "OUT", tmp), \
                 mock.patch.object(sys, "argv", ["gen_anti", "anti-i-bill"]):
                A.main()
            htmlp = os.path.join(tmp, "anti-i-bill.html")
            self.assertTrue(os.path.exists(htmlp), "anti html 未生成")
            html = open(htmlp, encoding="utf-8").read()
        # 标题旁 + 文末各一份（同源同格式）
        self.assertEqual(html.count("<!-- 调性体检："), 2,
                         "anti html 应标题旁、文末各一份注释")
        self.assertIn("<!-- [!] ", html, "原有 banner 注释被破坏")
        # 标题上方那份：注释紧跟在 <h1 之前
        self.assertRegex(html, r"<!-- 调性体检：[^\n]*-->\s*\n<h1 style=",
                         "h1 标题上方缺注释")
        # 文末那份
        self.assertIn("调性体检", html.strip()[-120:])

    def test_gen_anti_两处注释字面一致(self):
        from gen_platform_md import tone_comment
        html = "<section><h1 style=\"x\">标题</h1><p>正文 MRR $301。</p></section>"
        c = {"id": "x", "name": "X"}
        comment = tone_comment("wechat", c, html)
        self.assertTrue(comment.startswith("<!-- 调性体检："))
        # 两处复用同一串 → 字面完全一致
        titled = html.replace('<h1 style=', comment + '\n<h1 style=', 1)
        both = titled.rstrip() + '\n\n' + comment + '\n'
        self.assertEqual(both.count(comment), 2)

    def test_同一源对wechat_html幂等(self):
        from gen_platform_md import ensure_tone_comment
        html = "<section><p>正文 MRR $301，17 个订阅。</p></section>"
        c = {"id": "x", "name": "X"}
        once = ensure_tone_comment("wechat", c, html)
        twice = ensure_tone_comment("wechat", c, once)
        self.assertIn("<!-- 调性体检：", once)
        self.assertEqual(once, twice, "HTML 注释被重复追加")
        # 正文原样保留
        self.assertIn("MRR $301，17 个订阅", once)


if __name__ == "__main__":
    unittest.main(verbosity=2)
