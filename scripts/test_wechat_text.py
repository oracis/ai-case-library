#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""纯函数层 wechat_text.py 的离线单测（P1-3 平台脚本分层）。

2026-12-14：从 5000 行的 wechat_publish.py 抽出「纯函数层」到同目录
`wechat_text.py`（标题清洗 / 正文组装 / 封面文案 / 封面主题 / 判定），
wechat_publish 顶部 re-export + 薄 wrapper。本文件只测纯函数层与
re-export 契约：不碰浏览器、不联网、不写台账。

约定：
- 每个搬迁符号在 wechat_publish 仍可经属性访问（re-export 不丢名）；
- 可变全局（`_COVER_TAG` / `_COVER_KICKER` / `_ALL_IDS_CACHE` /
  `_manual_title`）留在 wechat_publish，由薄 wrapper 注入 —— 这里钉死
  monkeypatch 语义不被拆层破坏。
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wechat_publish as wp  # noqa: E402
import wechat_text as wt  # noqa: E402

# 原样搬出的符号（wrapper 的 make_wechat_title/cover_html 单独钉）
REEXPORT_NAMES = [
    "COVER_H", "COVER_THEMES", "COVER_W", "WX_STYLE_DROP", "WX_STYLE_KEEP",
    "WX_STYLE_VALUE_OK", "_CLAUSE_SPLIT", "_COUNT_ANY", "_COVER_TEXT_W",
    "_MONEY_ANY", "_MONEY_TOKEN", "_RATIO_ANY", "_RESIDUE", "_REVENUE_PHRASE",
    "_del_api_body", "_del_api_url", "_desc_from_text", "_editor_ui_residue",
    "_finish_status", "_first_para", "_fit_font_size", "_is_metric_clause",
    "_parse_when", "_strip_name_prefix", "_text_em_width", "_tidy_desc",
    "_verdict_for", "cover_desc", "cover_theme_for", "evaluate_send",
    "extract_article", "fix_markdown", "load_all_case_ids",
    "pick_body_from_blocks", "pm_safe_body", "sanitize_style", "strip_tags",
]


class TestReexport(unittest.TestCase):

    def test_全部纯函数符号在_wechat_publish_仍可达(self):
        missing = [n for n in REEXPORT_NAMES if not hasattr(wp, n)]
        self.assertEqual(missing, [], "re-export 丢名：%s" % missing)

    def test_同一对象无重复实现(self):
        """re-export 必须是同一对象，不许在 wechat_publish 里再抄一份。"""
        for n in REEXPORT_NAMES:
            self.assertIs(getattr(wp, n), getattr(wt, n), n)

    def test_薄包装与可变全局仍在_wechat_publish(self):
        for n in ("_manual_title", "_COVER_TAG", "_COVER_KICKER",
                  "_ALL_IDS_CACHE", "_all_case_ids", "_cover_theme",
                  "make_wechat_title", "cover_html"):
            self.assertTrue(hasattr(wp, n), n)

    def test_wechat_text_不反向依赖_wechat_publish(self):
        """纯函数层不得 import 调用方（否则拆层变环）。"""
        import ast
        src = open(wt.__file__, encoding="utf-8").read()
        mods = []
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                mods.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                mods.append(node.module or "")
        self.assertNotIn("wechat_publish", mods)


class TestTitleClean(unittest.TestCase):

    def test_strip_tags(self):
        self.assertEqual(wt.strip_tags("<b>a</b><br/>c"), "ac")
        self.assertEqual(wt.strip_tags(None), "")

    def test_名称加一句话(self):
        t = wt.make_wechat_title({"id": "x", "name": "Acme",
                                  "one_liner": "帮小店做对账"})
        self.assertEqual(t, "Acme：帮小店做对账")

    def test_手工标题优先且剥金额(self):
        t = wt.make_wechat_title({"id": "x", "name": "Acme"},
                                 manual_title=lambda cid: "Acme：月入 $5K 的对账工具")
        self.assertNotIn("$", t)
        self.assertIn("Acme", t)

    def test_manual_title_非可调用时忽略(self):
        t = wt.make_wechat_title({"id": "x", "name": "Acme",
                                  "one_liner": "一句话"}, manual_title="boom")
        self.assertEqual(t, "Acme：一句话")

    def test_无名称回退_id(self):
        self.assertEqual(wt.make_wechat_title({"id": "only-id"}), "only-id")
        self.assertEqual(wt.make_wechat_title({}), "untitled")

    def test_标题不带金额(self):
        t = wt.make_wechat_title({"id": "x", "name": "Acme",
                                  "one_liner": "月入 $30K"})
        self.assertNotIn("$", t)
        self.assertIn("Acme", t)

    def test_包装注入_manual_title_monkeypatch(self):
        orig = wp._manual_title
        try:
            wp._manual_title = lambda cid: "改过的标题"
            self.assertEqual(wp.make_wechat_title({"id": "a", "name": "N"}),
                             "改过的标题")
        finally:
            wp._manual_title = orig

    def test_包装_真实_manual_title_不炸(self):
        t = wp.make_wechat_title({"id": "__no_such_case__", "name": "N",
                                  "one_liner": "一句话"})
        self.assertTrue(t)


class TestStyleAndBody(unittest.TestCase):

    def test_sanitize_style_白名单与拉黑(self):
        s = wt.sanitize_style(
            "color:#333;position:absolute;display:flex;gap:4px;"
            "-webkit-transform:x;opacity:.5")
        self.assertIn("color:#333", s)
        self.assertIn("display:flex", s)
        self.assertIn("opacity:.5", s)
        for bad in ("position", "gap", "-webkit", "transform"):
            self.assertNotIn(bad, s)

    def test_sanitize_style_display_取值白名单(self):
        self.assertNotIn("none", wt.sanitize_style("display:none"))
        self.assertIn("display:inline-block",
                      wt.sanitize_style("display:inline-block"))

    def test_sanitize_style_禁渐变与外链和_important(self):
        self.assertNotIn("gradient", wt.sanitize_style(
            "background:linear-gradient(red,blue)"))
        self.assertNotIn("url", wt.sanitize_style("background:url(a.png)"))
        self.assertEqual(wt.sanitize_style("color:red !important"), "color:red")

    def test_pm_safe_body_去容器与标题与脚本(self):
        html = ("<h1>标题</h1><div class='x' id='y'><script>bad()</script>"
                '<p style="color:#111;position:fixed">正文</p></div>')
        out = wt.pm_safe_body(html)
        self.assertNotIn("<h1", out)
        self.assertNotIn("<div", out)
        self.assertNotIn("bad()", out)
        self.assertNotIn("class=", out)
        self.assertNotIn("position", out)
        self.assertIn("color:#111", out)
        self.assertIn("正文", out)

    def test_pm_safe_body_表格塌成段(self):
        out = wt.pm_safe_body("<table><tr><td>甲</td></tr></table>")
        self.assertNotIn("<table", out)
        self.assertNotIn("<td", out)
        self.assertIn("甲", out)

    def test_pm_safe_body_空输入(self):
        self.assertEqual(wt.pm_safe_body(""), "")
        self.assertEqual(wt.pm_safe_body(None), "")

    def test_fix_markdown(self):
        self.assertEqual(wt.fix_markdown("**粗**，*斜*"),
                         "<strong>粗</strong>，<em>斜</em>")
        self.assertEqual(wt.fix_markdown("用 `x` 表示"), "用「x」表示")

    def test_fix_markdown_不吞跨段加粗(self):
        html = "<p>前文 **加粗</p><p>中间正文</p>"
        self.assertNotIn("<strong>", wt.fix_markdown(html))

    def test_first_para_跳标题与标记(self):
        body = ("## 标题\n<!-- c -->\n"
                "这是**团队用来做对账并且自动生成表格**的正文内容。")
        self.assertEqual(wt._first_para(body),
                         "这是团队用来做对账并且自动生成表格的正文内容。")

    def test_extract_article_注释与回退(self):
        html = ("<!-- 主标题：标题甲\n摘要：\n这是摘要\n封面图：a.png -->"
                "<div><p>正文内容</p></div>")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.html")
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(html)
            art = wt.extract_article(p)
        self.assertEqual(art["title"], "标题甲")
        self.assertEqual(art["summary"], "这是摘要")
        self.assertEqual(art["cover"], "a.png")
        self.assertIn("正文内容", art["body_html"])


class TestCover(unittest.TestCase):

    def test_cover_desc_手写优先并剥项目名前缀(self):
        c = {"id": "a", "name": "Acme", "cover_desc": "Acme帮团队做账",
             "one_liner": "别的"}
        self.assertEqual(wt.cover_desc(c), "帮团队做账")

    def test_cover_desc_剥离金额子句(self):
        c = {"id": "a", "name": "Acme",
             "one_liner": "帮开发者做日志，月入 30 万"}
        d = wt.cover_desc(c)
        self.assertNotIn("30", d)
        self.assertIn("帮开发者做日志", d)

    def test_cover_desc_全是指标返回空(self):
        c = {"id": "a", "name": "Acme", "one_liner": "月入 30 万"}
        self.assertEqual(wt.cover_desc(c), "")

    def test_cover_theme_相邻不同色且稳定(self):
        ids = ["a1", "b2", "c3", "d4", "e5", "f6", "g7", "h8", "i9", "j10",
               "k11", "l12"]
        cols = [wt.cover_theme_for(cid, ids)[0] for cid in ids]
        for i in range(len(cols) - 1):
            self.assertNotEqual(cols[i], cols[i + 1], (ids[i], ids[i + 1]))
        for cid in ids:
            self.assertEqual(wt.cover_theme_for(cid, ids)[0],
                             cols[ids.index(cid)])

    def test_cover_theme_未知id与空ids不炸(self):
        self.assertIn(wt.cover_theme_for("zzz", ["a", "b"]), wt.COVER_THEMES)
        self.assertIn(wt.cover_theme_for("", ["a", "b"]), wt.COVER_THEMES)

    def test_cover_html_默认角标与转义(self):
        c = {"id": "a", "name": "A&B", "cover_desc": "一句话"}
        h = wt.cover_html(c, 7, ids=["a"])
        self.assertIn("<!doctype html>", h)
        self.assertIn("拆解海外 · 第 7 篇", h)
        self.assertIn("CASE STUDY", h)
        self.assertIn("A&amp;B", h)
        self.assertNotIn("A&B", h)

    def test_cover_html_自定义角标与无文案(self):
        c = {"id": "a", "name": "N", "one_liner": "月入 30 万"}
        h = wt.cover_html(c, 1, tag="数据特辑", kicker="DATA REPORT", ids=["a"])
        self.assertIn("数据特辑", h)
        self.assertIn("DATA REPORT", h)
        self.assertNotIn('id="t-line"', h)

    def test_包装_cover_html_读可变全局(self):
        orig_t, orig_k = wp._COVER_TAG, wp._COVER_KICKER
        orig_cache = wp._ALL_IDS_CACHE
        try:
            wp._ALL_IDS_CACHE = ["a"]
            wp._COVER_TAG = "独立稿角标"
            wp._COVER_KICKER = "NOTE"
            h = wp.cover_html({"id": "a", "name": "N", "cover_desc": "说明"},
                              3)
            self.assertIn("独立稿角标", h)
            self.assertIn("NOTE", h)
            self.assertIn(wp.cover_desc({"id": "z", "name": "N",
                                         "cover_desc": "说明"}), h)
        finally:
            wp._COVER_TAG, wp._COVER_KICKER = orig_t, orig_k
            wp._ALL_IDS_CACHE = orig_cache

    def test_包装_cover_theme_缓存重置语义(self):
        orig = wp._ALL_IDS_CACHE
        try:
            wp._ALL_IDS_CACHE = None
            t1 = wp._cover_theme("a", "toutiao")
            self.assertIsNotNone(wp._ALL_IDS_CACHE)
            wp._ALL_IDS_CACHE = None
            self.assertEqual(wp._cover_theme("a", "toutiao"), t1)
        finally:
            wp._ALL_IDS_CACHE = orig

    def test_字体估算与自适应(self):
        self.assertGreater(wt._text_em_width("中文"), wt._text_em_width("ab"))
        self.assertEqual(wt._fit_font_size("短", 600, [68, 56]), 68)
        self.assertEqual(wt._fit_font_size("很长" * 50, 600, [68, 56]), 56)


class TestVerdicts(unittest.TestCase):

    def test_finish_status(self):
        self.assertEqual(wt._finish_status(True, True), "ok")
        self.assertEqual(wt._finish_status(True, False), "partial")
        self.assertEqual(wt._finish_status(False, True), "partial")

    def test_pick_body_from_blocks_取最长(self):
        blocks = [{"text": "标题"}, {"text": ""}, {"text": "正文很长很长"}]
        self.assertEqual(wt.pick_body_from_blocks(blocks), "正文很长很长")

    def test_pick_body_from_blocks_与标题相同返空(self):
        blocks = [{"text": "标 题"}]
        self.assertEqual(wt.pick_body_from_blocks(blocks, "标题"), "")
        self.assertEqual(wt.pick_body_from_blocks([]), "")

    def test_del_api_拼装(self):
        self.assertIn("token=T1", wt._del_api_url("T1"))
        body = wt._del_api_body(123, "T1", None)
        self.assertIn("AppMsgId=123", body)
        self.assertIn("fingerprint=&", body)

    def test_evaluate_send_四种结论(self):
        norm = lambda s: s or ""
        ok = wt.evaluate_send({"1"}, [{"appmsg_id": "2", "title": "T"}],
                              False, "T", norm=norm)
        self.assertEqual(ok[0], "ok")
        self.assertEqual(ok[1], "2")
        pend = wt.evaluate_send({"1"}, [{"appmsg_id": "1", "title": "T"}],
                                False, "T", norm=norm)
        self.assertEqual(pend[0], "pending")
        gone = wt.evaluate_send({"1"}, [], True, "T", norm=norm)
        self.assertEqual(gone[0], "unverified")
        stay = wt.evaluate_send({"1"}, [{"appmsg_id": "2", "title": "乱"}],
                                False, "T", norm=norm)
        self.assertEqual(stay[0], "unverified")

    def test_parse_when(self):
        a = wt._parse_when("2026-10-01 20:04")
        b = wt._parse_when(" 2026-10-01 20:04 ")
        self.assertEqual(a, b)
        self.assertGreater(a, 0)

    def test_verdict_for_四种(self):
        meta = {"draft_ok": True, "pub_ok": True}
        pub = wt._verdict_for(([("x", "DRAFT_GONE_BUT_PUBLISHED", "c1", "d")],
                               meta), "c1")
        self.assertEqual(pub[0], "PUBLISHED")
        miss = wt._verdict_for(([("x", "REMOTE_MISSING", "c1", "d")], meta),
                               "c1")
        self.assertEqual(miss[0], "MISSING")
        rate = wt._verdict_for(([], meta), "c1")
        self.assertEqual(rate[0], "RATE_LIMIT")
        unk = wt._verdict_for(([], {"draft_ok": False, "pub_ok": True}), "c1")
        self.assertEqual(unk[0], "UNKNOWN")
        self.assertEqual(wt._verdict_for(None, "c1")[0], "UNKNOWN")

    def test_editor_ui_residue_返回二元组(self):
        ev, err = wt._editor_ui_residue("<p>正常正文</p>")
        self.assertIsNone(err)
        self.assertIsNone(ev)

    def test_metric_clause_识别(self):
        self.assertTrue(wt._is_metric_clause("月入 30 万"))
        self.assertTrue(wt._is_metric_clause("3 万用户"))
        self.assertFalse(wt._is_metric_clause("帮团队做对账"))


if __name__ == "__main__":
    unittest.main()
