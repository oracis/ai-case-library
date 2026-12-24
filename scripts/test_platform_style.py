# -*- coding: utf-8 -*-
"""platform_style.py 单一源回归锁（各平台排版式样）。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import platform_style as PS            # noqa: E402
import md2wechat as M                  # noqa: E402


class TestPlatformStyle(unittest.TestCase):
    def test_md2wechat_uses_single_source(self):
        s = PS.inline_style("wechat")
        self.assertEqual(M.S_H2, s["S_H2"])
        self.assertEqual(M.S_P, s["S_P"])
        self.assertEqual(M.S_CODE, s["S_CODE"])
        self.assertIn("#e5b567", M.S_H2)

    def test_inline_styles_differ_by_platform(self):
        colors = {p: PS.inline_style(p)["S_H2"]
                  for p in ("wechat", "toutiao", "bilibili", "xhs", "zhihu")}
        self.assertEqual(len(set(colors.values())), 5)
        for css in colors.values():
            self.assertIn("border-left:3px solid", css)

    def test_game_house_style_from_single_source(self):
        self.assertIn("#2f6fed", PS.GAME_H2_OPEN)
        self.assertIn("line-height:1.75", PS.GAME_P_OPEN)

    def test_modes_and_cover_specs(self):
        self.assertEqual(PS.profile("oschina")["mode"], "markdown")
        self.assertEqual(PS.profile("segmentfault")["mode"], "markdown")
        self.assertEqual(PS.profile("wechat")["mode"], "html")
        self.assertEqual(PS.cover_spec("segmentfault"), (21, 9, (1580, 676)))
        self.assertEqual(PS.cover_spec("xhs"), (3, 4, (1080, 1440)))
        self.assertEqual(PS.tag_limit("segmentfault"), 5)

    def test_normalize_markdown_strips_h1_and_tone_note(self):
        txt = ("<!-- 调性体检：通过 -->\n# Veloren，用 Rust 拆分\n\n"
               "根 Cargo.toml 声明 26 个 member。\n\n```\ncargo build\n```\n")
        out = PS.normalize_markdown("oschina", txt)
        self.assertFalse(out.startswith("# "))
        self.assertNotIn("调性体检", out)
        self.assertIn("26 个 member", out)
        self.assertIn("```text", out)
        self.assertEqual(PS.normalize_markdown("oschina", out), out)

    def test_normalize_markdown_keeps_existing_lang(self):
        out = PS.normalize_markdown("segmentfault", "```rust\nfn main() {}\n```\n")
        self.assertIn("```rust", out)
        self.assertNotIn("```text", out)

    def test_non_markdown_untouched(self):
        txt = "# 标题\n\n正文\n"
        self.assertEqual(PS.normalize_markdown("wechat", txt), txt)

    def test_split_title_body(self):
        title, body = PS.split_title_body("\n# 标题\n\n第一段。\n")
        self.assertEqual(title, "标题")
        self.assertEqual(body, "第一段。")

    def test_oschina_rules_two_rewritten_drafts(self):
        for name in ("ext-ep-021-veloren", "downconvert-sketchup-files"):
            with open("drafts/newbatch/oschina/%s.md" % name, encoding="utf-8") as f:
                raw = f.read()
            title, _ = PS.split_title_body(raw)
            body = PS.normalize_markdown("oschina", raw)
            self.assertEqual(PS.oschina_rules_issues(title, body), [], name)

    def test_oschina_rules_rejects_old_thin_markdown(self):
        title, body = PS.split_title_body("## 问题边界\n\n" + "版本号不是线性刻度。" * 200)
        self.assertIn("缺示例代码或复现代码块", PS.oschina_rules_issues(title, body))

    def test_oschina_rules_rejects_links_and_css(self):
        body = "## 问题\n\n" + "示例文本。" * 250 + "\n\n```text\ncargo tree\n```\n\n<a style=\"color:red\">x</a> https://example.com"
        got = PS.oschina_rules_issues("技术架构笔记", body)
        self.assertIn("正文禁外链导流", got)
        self.assertIn("正文禁额外 CSS", got)


if __name__ == "__main__":
    unittest.main(verbosity=2)
