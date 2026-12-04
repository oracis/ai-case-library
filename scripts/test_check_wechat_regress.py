#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`check_wechat_regress` 与「编辑器UI残留」判据的回归测试（CHANGELOG #297）。

为什么单独开一个文件
--------------------
12-04 那篇公众号文章的正文里，读者看到的是编辑器工具栏文案。修法有两层：
  · **判据层**：`publish_guard.editor_ui_residue()`（发布前 block + 写入前拒写）
  · **成因层**：`check_wechat_regress.py`（提交时抓「谁又在读整容器」和
              「短链被手抄少一个字符」）
两层都必须钉死，否则下次换个人换个手写脚本，坑会原样复现。

跑法（从 scripts/ 里，或 `python -m unittest scripts.test_...` 不行，scripts 非包）：
    cd scripts && python -X utf8 -m unittest test_check_wechat_regress -v
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_wechat_regress as C   # noqa: E402
import publish_guard as G          # noqa: E402


class _TmpDir(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wxreg_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def _write(self, name, text):
        p = os.path.join(self.dir, name)
        with io.open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return p


class EditorUiResidue(unittest.TestCase):
    """判据层：今天的真实脏正文必须命中，正常正文一个字都不许误伤。"""

    # 12-04 线上正文的真实开头（原文见 tmp/pm_live_body_1204.txt）
    POLLUTED = (
        "正文不能有违反公众平台协议、相关法律法规和政策内容，请重新编辑\n"
        "继续保存下一处  关闭\n"
        "当前为开放转载文章，不支持修改\n"
        "12px 14px 15px 16px\n"
        "以 $85,000 成交（TrustMRR 平台公开案例）")

    CLEAN = (
        "以 $85,000 成交（TrustMRR 平台公开案例）\n"
        "它是干什么的：帮品牌盯住 AI 回答里提不提自己。\n"
        "低价档做入口，能不能搬回国内…")

    def test_real_polluted_body_is_caught(self):
        ev = G.editor_ui_residue(self.POLLUTED)
        self.assertIsNotNone(ev, "今天线上的脏正文必须被抓住")
        self.assertIn("正文不能有违反", ev)

    def test_clean_body_is_not_caught(self):
        self.assertIsNone(G.editor_ui_residue(self.CLEAN))

    def test_each_ui_phrase_alone_is_enough(self):
        for phrase in ("暂无修改建议", "转换为公众号名片", "清除引用格式",
                       "继续保存下一处", "当前为开放转载文章"):
            self.assertIsNotNone(G.editor_ui_residue("正文\n%s\n正文" % phrase),
                                 "「%s」单独出现就该拦" % phrase)

    def test_font_toolbar_sequence(self):
        self.assertIsNotNone(G.editor_ui_residue("字号：12px 14px 15px"))
        self.assertIsNotNone(
            G.editor_ui_residue("<span>12px</span><span>14px</span><span>15px</span>"))

    def test_font_size_not_false_positive(self):
        # 正常文章里写「字号 12px」、以及 CSS 里多个 font-size，都不许误杀
        for txt in ("正文里说「字号 12px 太小」",
                    '<p style="font-size:12px;line-height:1.6">正文</p>',
                    "<style>a{font-size:12px}b{font-size:14px}</style><p>正文</p>"):
            self.assertIsNone(G.editor_ui_residue(txt), "误伤：%r" % txt)

    def test_scan_content_blocks_on_every_platform(self):
        """不跟 strict 降级：公众号不在 TECH_PLATFORMS，warn 会放它过去。"""
        for plat in ("wechat", "xhs", "bilibili", "bilibili2", "csdn",
                     "zhihu", "cnblogs", "toutiao", "aliyun", "tencentcloud"):
            fs = G.scan_content(plat, "第一段。\n暂无修改建议\n结尾。")
            lv = [f["level"] for f in fs if f["rule"] == "编辑器UI残留"]
            self.assertEqual(lv, ["block"], "%s 应 block，实际 %s" % (plat, lv))


class Antipattern(_TmpDir):
    """成因①②：整容器 innerHTML + 短链长度。"""

    def test_catches_container_innerhtml(self):
        # 下面那行是**要被扫出来的样例**，写进临时文件再喂给 scan_code；
        # 本文件自己不是反模式（与 test_allow_marker_exempts 一起证明
        # 「能抓」和「能豁免」两端都成立）。
        p = self._write("bad.py",
                        # wx-body-allow: 样例代码，本行即被测对象
                        'html = cdp.eval("document.querySelector(\'#js_editor\').innerHTML")\n')
        hits = C.scan_code([p])
        self.assertEqual(len(hits), 1, hits)
        self.assertEqual(hits[0]["line"], 1)

    def test_allow_marker_exempts(self):
        p = self._write("ok.py",
                        "# wx-body-allow: 单测验证豁免机制本身\n"
                        'html = cdp.eval("... #js_editor ... innerHTML")\n')
        self.assertEqual(C.scan_code([p]), [])

    def test_container_without_innerhtml_is_fine(self):
        p = self._write("ok2.py",
                        'tid = _open_draft_editor(cdp, appmsgid)  # #js_editor 这个 id 只用于等渲染\n')
        self.assertEqual(C.scan_code([p]), [])

    def test_skips_itself(self):
        """本文件自己就带着这两个记号，不许自杀。"""
        self.assertEqual(C.scan_code([os.path.abspath(C.__file__)]), [])

    def test_archived_oneoff_is_not_audited(self):
        """`_oneoff/` 是事故留证、不是现行代码，不许被自己的历史堵死提交。"""
        d = os.path.join(self.dir, "_oneoff")
        os.makedirs(d)
        p = os.path.join(d, "old_culprit.py")
        # wx-body-allow: 写进临时文件的反模式样例，用来验证「归档目录被跳过」
        with io.open(p, "w", encoding="utf-8", newline="") as f:
            f.write("html = el('#js_editor').innerHTML\n")
        self.assertEqual(C.scan_code([p]), [])

    def test_short_link_21_chars_fails(self):
        """今天台账里那条少一个 w 的链，必须被抓住。"""
        p = self._write("led.json", json.dumps({
            "case-a": {"url": "https://mp.weixin.qq.com/s/Xfz39M6I-Tcs-d8wFxT0G",
                       "status": "published", "appmsgid": "2247485078"}},
            ensure_ascii=False))
        bad, _ = C.scan_ledger_links([p])
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("21", bad[0]["code"])

    def test_short_link_22_chars_ok(self):
        p = self._write("led2.json", json.dumps({
            "case-a": {"url": "https://mp.weixin.qq.com/s/Nu2K0uYU9c0XIFUOeKNoVg",
                       "status": "published", "appmsgid": "2247485090"}},
            ensure_ascii=False))
        bad, warn = C.scan_ledger_links([p])
        self.assertEqual(bad, [])
        self.assertEqual(warn, [])

    def test_published_with_draft_id_warns(self):
        """今天「appmsgid 被写成草稿 id」这个坑：报 warn，不 block 存量。"""
        p = self._write("led3.json", json.dumps({
            "case-b": {"url": "https://mp.weixin.qq.com/s/Nu2K0uYU9c0XIFUOeKNoVg",
                       "status": "published", "appmsgid": "100001441"}},
            ensure_ascii=False))
        bad, warn = C.scan_ledger_links([p])
        self.assertEqual(bad, [])
        self.assertEqual(len(warn), 1, warn)
        self.assertIn("9 位草稿 id", warn[0])

    def test_nested_manifest_walked(self):
        """manifest 是 case → platform → {url} 的嵌套，遍历不能漏。"""
        p = self._write("mf.json", json.dumps({
            "case-c": {"wechat": {
                "url": "https://mp.weixin.qq.com/s/Tooshort-abc",
                "state": "published", "remote_id": "2247485000"}}},
            ensure_ascii=False))
        bad, _ = C.scan_ledger_links([p])
        self.assertEqual(len(bad), 1, bad)


class WriteChokePoint(unittest.TestCase):
    """写入前最后一道：`_set_body` 拿不到判据或命中污染时必须一个字节都不写。"""

    def test_set_body_refuses_polluted_without_touching_browser(self):
        import wechat_publish as wp
        # cdp=None：只要真的碰浏览器就会 AttributeError；返回字符串说明提前拦了
        r = wp._set_body(None, "<p>正文不能有违反公众平台协议</p>")
        self.assertTrue(r.startswith("POLLUTED:"), r)

    def test_set_body_guard_unavailable_is_explicit(self):
        """判据坏了要**说出来**，不许静默放行（那是 12-04 的形态）。"""
        import wechat_publish as wp
        orig = wp._editor_ui_residue
        wp._editor_ui_residue = lambda h: (None, "ImportError: boom")
        try:
            r = wp._set_body(None, "<p>正常正文</p>")
        finally:
            wp._editor_ui_residue = orig
        self.assertTrue(r.startswith("GUARD_UNAVAILABLE:"), r)


if __name__ == "__main__":
    unittest.main(verbosity=2)
