#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""线上原地改脚本单测（5 个 _oneoff 稳定名脚本，全离线、零 CDP / 零写盘仓库）。

钉死 2026-12-22 标题序号 / 占位封面事故里踩过的判据：
- csdn_retitle：只换 title 与可选首行 h1，封面/标签/正文零 diff，用 id 非 articleId；
- toutiao_published_recover：blob 预览 + disabled 不算上传成功，标题+列表双回读；
- bili_published_recover：封面 sha 命中新图且不同于旧图才算换成功；
- scale_preview：零依赖 PNG 双线性缩放；
- sync_ep019_to_caselib：标题强制归一到标题表、找不到 h1 拒绝、导入无副作用。
"""
import importlib.util
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ONE_OFF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_oneoff")


def _load(name):
    path = os.path.join(ONE_OFF, name + ".py")
    spec = importlib.util.spec_from_file_location("oo_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


C = _load("csdn_retitle")
TT = _load("toutiao_published_recover")
B = _load("bili_published_recover")
SP = _load("scale_preview")
SY = _load("sync_ep019_to_caselib")


class TestCsdnRetitle(unittest.TestCase):
    OLD_MD = "# 游戏厅第19期：VVVVVV\n\n正文第二段，保持不变。\n"
    OLD_HTML = '<h1 class="t">游戏厅第19期：VVVVVV</h1><p>正文第二段，保持不变。</p>'
    TITLE = "VVVVVV，没有跳跃键的跳跃游戏"

    def test_replace_h1_only_first_line_and_html_escape(self):
        md, html = C.replace_h1(self.OLD_MD, self.OLD_HTML, 'A & "B"')
        self.assertEqual(md, '# A & "B"\n\n正文第二段，保持不变。\n')
        self.assertEqual(html,
                         '<h1 class="t">A &amp; &quot;B&quot;</h1>'
                         '<p>正文第二段，保持不变。</p>')

    def test_replace_h1_rejects_bad_md_head(self):
        with self.assertRaises(SystemExit):
            C.replace_h1("没有井号标题\n正文", self.OLD_HTML, self.TITLE)

    def test_replace_h1_rejects_missing_html_h1(self):
        with self.assertRaises(SystemExit):
            C.replace_h1(self.OLD_MD, "<p>只有正文</p>", self.TITLE)

    def test_build_payload_uses_id_and_keeps_cover_tags(self):
        old = {"tags": "人工智能", "cover_images": ["https://img/old.png"],
               "cover_type": "1"}
        p = C.build_payload("172876214", self.TITLE, self.OLD_MD, self.OLD_HTML, old)
        self.assertEqual(p["id"], "172876214")
        self.assertNotIn("articleId", p)
        self.assertEqual(p["cover_images"], ["https://img/old.png"])
        self.assertEqual(p["cover_type"], "1")
        self.assertEqual(p["tags"], "人工智能")
        self.assertEqual(p["status"], 0)
        self.assertEqual(p["pubStatus"], "publish")

    def test_readback_checks_all_gates(self):
        old = {"cover_images": ["https://img/ok.png"]}
        new = {"title": self.TITLE, "markdowncontent": "# " + self.TITLE + "\n正文",
               "content": "<h1>" + self.TITLE + "</h1><p>正文</p>",
               "cover_images": ["https://img/ok.png"], "status": 1}
        checks, ok = C.readback_checks(old, new, self.TITLE,
                                       new["markdowncontent"], new["content"],
                                       old["cover_images"])
        self.assertTrue(ok, checks)
        # 封面被清 / 残留旧期号 / 审核态 / 标题不一致：任一失败即不算成功
        for mutate in (
            {"cover_images": []},
            {"markdowncontent": "# 游戏厅第19期：VVVVVV\n正文"},
            {"status": 0},
            {"title": "旧标题"},
        ):
            bad = dict(new, **mutate)
            _, bad_ok = C.readback_checks(old, bad, self.TITLE,
                                          new["markdowncontent"], new["content"],
                                          old["cover_images"])
            self.assertFalse(bad_ok, mutate)


class TestToutiaoRecover(unittest.TestCase):
    def test_cover_upload_ready_online_url_and_enabled(self):
        self.assertTrue(TT.cover_upload_ready("https://p3.toutiaoimg.com/tos-cn-i-a/abc", "false"))

    def test_cover_upload_ready_rejects_blob_and_disabled(self):
        for src, dis in (("blob:https://mp.toutiao.com/123", "false"),
                         ("https://p3.toutiaoimg.com/tos-cn-i-a/abc", "true"),
                         ("", "false"), (None, "false")):
            self.assertFalse(TT.cover_upload_ready(src, dis), (src, dis))

    def test_cover_sha_from_url(self):
        self.assertEqual(
            TT.cover_sha_from_url("https://p3.toutiaoimg.com/tos-cn-i-abc/0123456789abcdef~noop.image"),
            "0123456789abcdef")
        self.assertEqual(TT.cover_sha_from_url("https://example.com/old.png"), "")

    def test_retitle_ok_requires_published_list(self):
        title = "VVVVVV，没有跳跃键的跳跃游戏"
        self.assertTrue(TT.retitle_ok(title, " " + title + " ", [title, "其他"]))
        self.assertFalse(TT.retitle_ok(title, title, ["其他"]))
        self.assertFalse(TT.retitle_ok("旧标题", title, ["旧标题"]))
        self.assertFalse(TT.retitle_ok(title, "", [title]))

    def test_cover_changed(self):
        self.assertTrue(TT.cover_changed("https://new", "https://old"))
        self.assertFalse(TT.cover_changed("", "https://old"))
        self.assertFalse(TT.cover_changed("https://old", "https://old"))


class TestBiliRecover(unittest.TestCase):
    def test_cover_url_sha_strips_query_and_ext(self):
        self.assertEqual(B.cover_url_sha("https://i0.hdslb.com/bfs/article/deadbeef1234.jpg@880w.webp"),
                         "deadbeef1234")
        self.assertEqual(B.cover_url_sha("https://x/a/b/abc123.png?t=1"), "abc123")

    def test_cover_first_url_safe(self):
        self.assertEqual(B.cover_first_url([]), "")
        self.assertEqual(B.cover_first_url([{"url": "https://u/old.png"}]), "https://u/old.png")
        self.assertEqual(B.cover_first_url(["bad"]), "")

    def test_cover_swapped_requires_new_sha(self):
        old = [{"url": "https://i0.hdslb.com/bfs/article/oldsha01.jpg"}]
        new = "https://i0.hdslb.com/bfs/article/newsha02.jpg"
        self.assertTrue(B.cover_swapped(old, new, [{"url": new}]))
        self.assertFalse(B.cover_swapped(old, new, old))
        self.assertFalse(B.cover_swapped(old, new, []))
        self.assertFalse(B.cover_swapped(old, "", [{"url": new}]))


class TestScalePreview(unittest.TestCase):
    def test_scale_roundtrip_and_bilinear(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a.png"), os.path.join(d, "b.png")
            # 2×2 RGB：左黑右白 ⇒ 中心对齐缩到 1×1 是两列等权混合 ≈ 中灰
            rows = [bytes([0, 0, 0] + [255, 255, 255]) for _ in range(2)]
            SP.write_png(src, 2, 2, 3, rows)
            SP.scale(src, dst, 1)
            w, h, ch, out = SP.read_png(dst)
            self.assertEqual((w, h, ch), (1, 1, 3))
            self.assertTrue(all(100 <= v <= 155 for v in out[0]), out[0])

    def test_scale_keeps_rgba_channel(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a.png"), os.path.join(d, "b.png")
            rows = [bytes([10, 20, 30, 255] * 2) for _ in range(2)]
            SP.write_png(src, 2, 2, 4, rows)
            SP.scale(src, dst, 1)
            w, h, ch, out = SP.read_png(dst)
            self.assertEqual((w, h, ch), (1, 1, 4))
            self.assertEqual(out[0][3], 255)

    def test_write_png_chunks_valid(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.png")
            SP.write_png(p, 1, 1, 3, [bytes([1, 2, 3])])
            with open(p, "rb") as f:
                data = f.read()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn(b"IHDR", data)
            self.assertIn(b"IDAT", data)
            self.assertTrue(data.endswith(b"IEND\xaeB`\x82"))


class TestSyncEp019(unittest.TestCase):
    TITLE = "VVVVVV，没有跳跃键的跳跃游戏"

    def test_normalize_html_h1_keeps_attrs_and_body(self):
        src = '<h1 class="t">游戏厅第19期：VVVVVV</h1><p>正文</p><h1>第二个</h1>'
        out = SY.normalize_html_h1(src, self.TITLE)
        self.assertEqual(out,
                         '<h1 class="t">' + self.TITLE + '</h1><p>正文</p><h1>第二个</h1>')

    def test_normalize_html_h1_rejects_missing(self):
        with self.assertRaises(SystemExit):
            SY.normalize_html_h1("<p>无 h1</p>", self.TITLE)

    def test_normalize_md_h1_keeps_body(self):
        src = "# 游戏厅第19期：VVVVVV\n\n正文 # 不是标题\n"
        self.assertEqual(SY.normalize_md_h1(src, self.TITLE),
                         "# " + self.TITLE + "\n\n正文 # 不是标题\n")

    def test_normalize_md_h1_rejects_missing(self):
        with self.assertRaises(SystemExit):
            SY.normalize_md_h1("正文没有井号标题", self.TITLE)

    def test_import_has_no_write_side_effect(self):
        # 顶层执行已收进 main()，import 时不写标题表/out 产物
        self.assertTrue(callable(SY.main))
        self.assertFalse(hasattr(SY, "TITLE"))


if __name__ == "__main__":
    unittest.main()
