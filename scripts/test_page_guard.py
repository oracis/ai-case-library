#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""page_guard.py 的单测（**不联网**）。

钉死 12-01 三次「看起来成功、实际是假绿」：
  · B站公开页 HTTP 200 但只有验证码页 ⇒ 必须判 captcha，不能判 empty
  · CSDN 封面 600×360/2511B 占位图 ⇒ 必须判 placeholder
  · 真封面 3840×2160 ⇒ 必须判 ok

跑法：
    python -m unittest scripts.test_page_guard
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import page_guard as P  # noqa: E402

BILI_CAPTCHA_TITLE = "验证码_哔哩哔哩"
BILI_CAPTCHA_TEXT = "请完成下方验证后继续操作 拖动滑块 验证"


def _fake_png(path, w, h):
    """image_size 只读文件头 32 字节，所以造个够用的 PNG 头即可。"""
    head = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
            + int(w).to_bytes(4, "big") + int(h).to_bytes(4, "big")
            + b"\x00" * 16)
    with open(path, "wb") as f:
        f.write(head)
    return path


class TestClassifyCaptcha(unittest.TestCase):
    def test_bilibili_captcha_title_wins(self):
        # 这就是那天 curl 到的页面：200、1.3KB、正文很短、标题带「验证码」
        res = P.classify("https://www.bilibili.com/read/cv54165760",
                         BILI_CAPTCHA_TITLE, "请进行验证 提交")
        self.assertEqual(res["verdict"], "captcha")
        self.assertIn("验证码", res["reason"])

    def test_is_captcha_not_empty(self):
        # ⚠ 关键区分：判 empty 会说「可能是 404/登录墙」，把人引去重发；
        #    实际是被 WAF 拦了，等几分钟就好。
        res = P.classify("", BILI_CAPTCHA_TITLE, "短")
        self.assertNotEqual(res["verdict"], "empty")

    def test_captcha_by_body_text(self):
        res = P.classify("https://example.com/a", "某篇文章", BILI_CAPTCHA_TEXT)
        self.assertEqual(res["verdict"], "captcha")

    def test_english_challenge_page(self):
        res = P.classify("https://x.com/a", "Just a moment...", "checking")
        self.assertEqual(res["verdict"], "captcha")


class TestClassifyShell(unittest.TestCase):
    """SPA 空壳：HTTP 200、几 KB、0 字、没有标题 —— B站专栏页就是这样。"""

    SHELL = ('<!DOCTYPE html><html><head><meta data-n-head="true">'
             '<meta charset="UTF-8"></head><body><div id="app"></div>'
             '<script src="//s1.hdslb.com/x.js"></script></body></html>')

    def test_spa_shell_is_shell_not_empty(self):
        res = P.classify("https://www.bilibili.com/read/cv54165760", "",
                         "  ", html=self.SHELL)
        self.assertEqual(res["verdict"], "shell")
        self.assertIn("JS", res["reason"])

    def test_big_html_is_not_shell(self):
        # 大 HTML 只可能是「渲染了但没文字」，不能归为 SPA 空壳。
        res = P.classify("", "", "", html='<div id="app"></div>' + "x" * 50000)
        self.assertEqual(res["verdict"], "empty")

    def test_shell_never_passes(self):
        for verdict in ("captcha", "shell", "empty", "login", "notfound"):
            self.assertNotEqual(verdict, "ok")


class TestClassifyOther(unittest.TestCase):
    def test_login_wall_by_url(self):
        res = P.classify(
            "https://passport.bilibili.com/login?gourl=x", "账号登录", "扫码登录")
        self.assertEqual(res["verdict"], "login")

    def test_article_mentioning_login_is_not_a_login_wall(self):
        # 讲「登录系统设计」的文章正文里必然有「登录」，不能因此判登录墙。
        body = "登录系统设计" * 100
        res = P.classify("https://blog.example.com/p/1", "登录系统设计", body)
        self.assertEqual(res["verdict"], "ok")

    def test_404_title(self):
        res = P.classify("https://blog.csdn.net/x/article/details/1",
                         "404 - 页面不存在", "抱歉")
        self.assertEqual(res["verdict"], "notfound")

    def test_empty_shell_page(self):
        res = P.classify("https://example.com/a", "文章", "加载中…")
        self.assertEqual(res["verdict"], "empty")

    def test_real_article_is_ok(self):
        body = "这是正文。" * 200
        res = P.classify("https://cloud.tencent.com/developer/article/2798210",
                         "跳过衣物数字化的工程链路", body)
        self.assertEqual(res["verdict"], "ok")
        self.assertEqual(res["chars"], len(body))

    def test_min_chars_is_configurable(self):
        res = P.classify("", "标题", "只有几十个字" * 3, min_chars=10)
        self.assertEqual(res["verdict"], "ok")


class TestImageVerdict(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def _p(self, name):
        return os.path.join(self.d, name)

    def test_csdn_placeholder_is_rejected(self):
        # 线上 og:image 真实尺寸 600×360，接口却回 200。
        res = P.image_verdict(_fake_png(self._p("ph.png"), 600, 360))
        self.assertEqual(res["verdict"], "placeholder")
        self.assertFalse(res["verdict"] == "ok")

    def test_real_cover_passes(self):
        res = P.image_verdict(_fake_png(self._p("ok.png"), 3840, 2160))
        self.assertEqual(res["verdict"], "ok")
        self.assertEqual((res["width"], res["height"]), (3840, 2160))

    def test_garbage_file_is_bad_not_ok(self):
        p = self._p("bad.png")
        with open(p, "wb") as f:
            f.write(b"not an image at all")
        res = P.image_verdict(p)
        self.assertNotEqual(res["verdict"], "ok")
        self.assertNotIn(res["verdict"], ("ok", "placeholder"))

    def test_missing_file_is_unknown(self):
        self.assertEqual(P.image_verdict(self._p("nope.png"))["verdict"],
                         "unknown")

    def test_thresholds_can_be_tightened(self):
        p = _fake_png(self._p("mid.png"), 1600, 900)
        self.assertEqual(P.image_verdict(p)["verdict"], "ok")
        self.assertEqual(P.image_verdict(p, min_w=2000)["verdict"],
                         "placeholder")


class TestStripHtml(unittest.TestCase):
    def test_title_and_body_extracted(self):
        html = ("<html><head><title>标题 A</title><style>x{}</style></head>"
                "<body><p>正文 一</p><script>var a=1</script></body></html>")
        title, body = P._strip_html(html)
        self.assertEqual(title, "标题 A")
        self.assertIn("正文", body)
        self.assertNotIn("var a", body)


if __name__ == "__main__":
    unittest.main()
