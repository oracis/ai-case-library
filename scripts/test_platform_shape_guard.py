#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小红书 / B站二号形态红线单测（2026-12-26 事故固化）。"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import platform_shape_guard as PSG  # noqa: E402
import gen_platform_md as GM  # noqa: E402
import xhs_publish as XP  # noqa: E402
from _oneoff.scale_preview import write_png  # noqa: E402


def _png(path, w, h, color_fn):
    ch = 3
    rows = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            row.extend(color_fn(x, y))
        rows.append(bytes(row))
    write_png(path, w, h, ch, rows)


class XhsBody(unittest.TestCase):
    def test_thickness_bounds_platform_specific(self):
        self.assertEqual(PSG.thickness_bounds("xhs"), (200, 1000))
        self.assertEqual(PSG.thickness_bounds("toutiao"), (2000, None))

    def test_body_1000_pass_1001_block(self):
        self.assertIsNone(PSG.guard_xhs_body("字" * 1000, "标题"))
        bad = PSG.guard_xhs_body("字" * 1001, "标题")
        self.assertEqual(bad["rule"], "小红书正文超 1000 字上限")
        self.assertIn("gen_thick.expand_with_llm", bad["detail"])

    def test_body_too_thin_and_title_too_long(self):
        self.assertEqual(PSG.guard_xhs_body("字" * 199)["rule"], "小红书正文过薄")
        self.assertIsNone(PSG.guard_xhs_body("字" * 200))
        self.assertEqual(PSG.guard_xhs_body("字" * 300, "标" * 21)["rule"],
                         "小红书标题超 20 字上限")

    def test_gen_thickness_xhs_upper_and_no_expand(self):
        self.assertIsNone(GM.guard_thickness("xhs", "c1", "字" * 900))
        bad = GM.guard_thickness("xhs", "c1", "字" * 2100)
        self.assertEqual(bad["rule"], "小红书正文超 1000 字上限")
        # 只判薄时，超长不应触发 LLM 扩写
        self.assertIsNone(GM.guard_thickness("xhs", "c1", "字" * 2100,
                                             thin_only=True))
        # 其他平台仍守 2000 下限
        self.assertEqual(GM.guard_thickness("toutiao", "c1", "字" * 900)["rule"],
                         "薄稿拒绝生成")


class XhsImages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="xhs_shape_")

    def test_flat_placeholder_blocked(self):
        p = os.path.join(self.tmp, "xhs-1.png")
        _png(p, 1080, 1440, lambda x, y: (20, 30, 60))
        self.assertTrue(PSG.image_is_flat(p))
        bad = PSG.guard_xhs_images(self.tmp, ["xhs-1.png"])
        self.assertEqual(bad["rule"], "小红书纯色占位图")

    def test_same_size_cards_pass(self):
        for i in range(1, 4):
            p = os.path.join(self.tmp, "card-%d.png" % i)
            _png(p, 160, 200,
                 lambda x, y: ((x // 4 * 17) % 256, (y // 5 * 23) % 256,
                               ((x + y) // 3 * 7) % 256))
        self.assertFalse(PSG.image_is_flat(os.path.join(self.tmp, "card-1.png")))
        self.assertIsNone(PSG.guard_xhs_images(
            self.tmp, ["card-1.png", "card-2.png", "card-3.png"]))

    def test_mixed_card_size_blocked(self):
        rgb = lambda x, y: ((x // 4 * 17) % 256, (y // 5 * 23) % 256,
                            ((x + y) // 3 * 7) % 256)
        for name, w, h in (("card-1.png", 240, 300), ("card-2.png", 200, 250)):
            _png(os.path.join(self.tmp, name), w, h, rgb)
        bad = PSG.guard_xhs_images(self.tmp, ["card-1.png", "card-2.png"])
        self.assertEqual(bad["rule"], "小红书卡片尺寸混杂")

    def test_real_productions_pass(self):
        for cid in ("ai-prank-call", "ext-ep-019-vvvvvv"):
            d = os.path.join(ROOT, "out", "xhs", cid)
            nj = os.path.join(d, "note.json")
            if not os.path.isfile(nj):
                continue
            note = json.load(open(nj, encoding="utf-8"))
            bad = PSG.guard_xhs_pack(note, d)
            self.assertIsNone(bad, "%s 形态闸误杀：%s" % (cid, bad))


class XhsEditors(unittest.TestCase):
    def test_editor_url_detection(self):
        self.assertTrue(PSG.is_xhs_editor_url(
            "https://creator.xiaohongshu.com/publish/publish?target=draft"))
        self.assertTrue(PSG.is_xhs_editor_url(
            "https://creator.xiaohongshu.com/publish/publish?source=official"))
        self.assertTrue(PSG.is_xhs_editor_url(
            "https://creator.xiaohongshu.com/publish/update?id=123"))
        self.assertFalse(PSG.is_xhs_editor_url(
            "https://creator.xiaohongshu.com/new/note-manager"))
        self.assertFalse(PSG.is_xhs_editor_url(
            "https://creator.xiaohongshu.com/publish/success"))


class Bili2GameReady(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="b2_ready_")
        self.slug = "ep-999-guardtest"
        self.case = "ext-" + self.slug
        self.base = os.path.join(self.tmp, "content", self.slug)
        os.makedirs(self.base)
        self._write("article-free.md", "# 标题\n\n正文")
        self._write("meta.json", json.dumps({"title": "标题", "title_alt": "二号标题"}))
        self._write(os.path.join(self.tmp, "content", "topics.json"),
                    json.dumps([{"slug": self.slug}]))

        import ext_ep_title as ET
        self._orig_table = ET.table_title
        self._orig_for = ET.title_for
        ET.table_title = lambda cid: ("测试标题" if cid == self.case else "")
        ET.title_for = lambda cid, default="": ET.table_title(cid) or default

    def tearDown(self):
        import ext_ep_title as ET
        ET.table_title = self._orig_table
        ET.title_for = self._orig_for

    def _write(self, rel, text):
        p = rel if os.path.isabs(rel) else os.path.join(self.base, rel)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_ready_pass(self):
        self.assertIsNone(PSG.guard_b2_game_ready(self.case, self.tmp))

    def test_missing_free_article_blocked(self):
        os.remove(os.path.join(self.base, "article-free.md"))
        bad = PSG.guard_b2_game_ready(self.case, self.tmp)
        self.assertEqual(bad["rule"], "游戏仓缺少该期产物")

    def test_missing_title_alt_blocked(self):
        self._write("meta.json", json.dumps({"title": "标题"}))
        bad = PSG.guard_b2_game_ready(self.case, self.tmp)
        self.assertEqual(bad["rule"], "B站二号缺 title_alt")

    def test_missing_topic_blocked(self):
        self._write(os.path.join(self.tmp, "content", "topics.json"),
                    json.dumps([{"slug": "ep-000-other"}]))
        bad = PSG.guard_b2_game_ready(self.case, self.tmp)
        self.assertEqual(bad["rule"], "游戏仓 topics.json 缺该期")

    def test_overlong_title_blocked(self):
        import ext_ep_title as ET
        ET.table_title = lambda cid: "标" * 31
        bad = PSG.guard_b2_game_ready(self.case, self.tmp)
        self.assertEqual(bad["rule"], "游戏标题超 30 字")


class GameXhsUnifiedFlow(unittest.TestCase):
    """游戏稿与 AI case 统一 5 卡管线，栏目按游戏语义而非生意拆解。"""
    CASE = {
        "id": "ext-ep-999-guardtest",
        "name": "测试游戏：没有跳跃键的跳跃游戏",
        "game": True,
        "body": "一款靠重力反转移动的像素平台游戏。\n\n"
                "它把跳跃换成了上下翻转，关卡全靠重力方向解。\n\n"
                "开源免费，可直接下载源码本地构建。\n\n"
                "- 手感独特，反转瞬间有强反馈\n- 关卡设计紧凑",
        "game_images": [],
        "game_cover": "",
    }

    def test_cards_text_game_semantics(self):
        text = XP.cards_text(self.CASE)
        self.assertIn("免费", text)
        self.assertNotIn("怎么赚钱", text)
        self.assertNotIn("三张评分", text)

    def test_sectioned_game_fields(self):
        c = dict(self.CASE, body="> 钩子一句话。\n\n「游戏厅」栏目导语。\n\n"
                 "## 它是什么\n\n重力反转的像素游戏。\n\n"
                 "## 免费到什么程度\n\n源码自定义许可，个人编译免费。\n\n"
                 "## 值得抄的实现\n\n- 状态机简洁\n- 关卡数据分离")
        f = XP._game_card_fields(c)
        self.assertEqual(f["what"], "重力反转的像素游戏。")
        self.assertIn("免费", f["free"])
        self.assertIn("状态机简洁", f["why"])
        self.assertNotIn("栏目", f["hook"])

    def test_card_html_unified_shell_and_game_columns(self):
        for page in range(1, 6):
            html = XP.card_html(self.CASE, page, 5)
            self.assertIn("拆解海外", html)
            self.assertIn("%02d / 05" % page, html)
            self.assertIn("width:1080px;height:1440px", html)  # clip.scale=2 → 2160x2880
            self.assertNotIn("海外小生意", html)
            self.assertNotIn("怎么赚钱", html)
            self.assertNotIn("三张评分", html)
            self.assertNotIn("万物解释者", html)
        self.assertIn("为什么值得玩", XP.card_html(self.CASE, 3, 5))
        self.assertIn("免费到什么程度", XP.card_html(self.CASE, 2, 5))


if __name__ == "__main__":
    unittest.main(verbosity=2)
