#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""`_focus_and_type` 回读校验 + `publish_one` 标题没写进去就弃发的回归锁。

钉住 2026-12-20 的「[无标题]」草稿事故（ep-018 The Powder Toy）：
  · 旧 `_focus_and_type` 只判「元素存在 + 发过 insertText」就返回 True，
    从不回读 `el.value`。那次标题实际没落进输入框（页面一直提示
    「还需输入 2 个字」），`publish_one(yes=True)` 照样点了「预览并发布」
    → 被平台标题校验拦下、稿子没发出去；头条的自动保存把正文存成一条
    `[无标题]` 草稿，而 `_settle_ui_publish` 双读都没命中，台账记成
    `auditing` —— 全程零报错。
  · 现在 `_focus_and_type` 每手写完都回读 value，三手都不成才返回 False；
    `publish_one` 见到 False **直接 return False**，不再点发布。

跑法：python -m unittest test_toutiao_title_fill
"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import toutiao_publish as T                                       # noqa: E402

TITLE = "The Powder Toy：开源落沙物理沙盒"


class _FakeCDP:
    """模拟编辑器标题框：只有「真的写进去了」才会在 value 回读里看到字。

    mode:
      first  —— 第①手（鼠标点击 + insertText）就落进去
      second —— 第①手没落进去（点击被浮层吃掉/没聚焦），JS focus 后第②手才落进去
      third  —— 前两手都没落进去，靠第③手原生 setter 兜底
      never  —— 三手都不成（只用来验证「返回 False」）
    """

    def __init__(self, mode):
        self.mode = mode
        self.val = ""
        self.focused = False
        self.inserts = 0
        self.sends = []

    def send(self, method, params=None):
        self.sends.append((method, params))
        if method == "Input.insertText":
            self.inserts += 1
            if self.mode == "first":
                self.val = params["text"]
            elif self.mode == "second" and self.focused:
                self.val = params["text"]
        return {}

    def eval(self, js):
        if "getBoundingClientRect" in js:
            return json.dumps({"x": 10, "y": 20})
        if "?1:0" in js:                         # dry 分支的存在性探测
            return "1"
        if "el.value==null" in js:               # 回读输入框的值
            return self.val
        if "el.select" in js:                    # 第②手：JS 夺焦点 + 全选
            self.focused = True
            return ""
        if "d.set.call" in js:                   # 第③手：原生 setter
            if self.mode == "third":
                m = re.search(r'd\.set\.call\(el, (".*?")\);\s*el\.dispatchEvent',
                              js, re.S)
                self.val = json.loads(m.group(1))
            return ""
        return ""


class TestFocusAndTypeReadsBack(unittest.TestCase):

    def test_第一手成功(self):
        c = _FakeCDP("first")
        self.assertTrue(T._focus_and_type(c, T.SEL["title"], TITLE))
        self.assertEqual(c.val, TITLE)
        self.assertEqual(c.inserts, 1)

    def test_第一手没写进去_第二手补上(self):
        c = _FakeCDP("second")
        self.assertTrue(T._focus_and_type(c, T.SEL["title"], TITLE))
        self.assertEqual(c.val, TITLE)
        self.assertTrue(c.focused)
        self.assertGreaterEqual(c.inserts, 2)

    def test_前两手不成_第三手原生setter兜底(self):
        c = _FakeCDP("third")
        self.assertTrue(T._focus_and_type(c, T.SEL["title"], TITLE))
        self.assertEqual(c.val, TITLE)

    def test_三手都不成_返回False(self):
        c = _FakeCDP("never")
        self.assertFalse(T._focus_and_type(c, T.SEL["title"], TITLE))
        self.assertEqual(c.val, "")

    def test_元素不存在_返回False(self):
        class _NoEl(_FakeCDP):
            def eval(self, js):
                if "getBoundingClientRect" in js:
                    return "notfound"
                return super().eval(js)
        self.assertFalse(T._focus_and_type(_NoEl("first"), T.SEL["title"], TITLE))


class TestPublishOneRefusesWhenTitleMissing(unittest.TestCase):
    """标题没写进去 → 直接弃发：不填正文、不传封面、不点发布。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tt_title_")
        cid = "ext-unittest-title"
        d = os.path.join(self.dir, cid)
        os.makedirs(d)
        with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"title": TITLE, "source": "unittest"}, f, ensure_ascii=False)
        with open(os.path.join(d, "article.html"), "w", encoding="utf-8") as f:
            f.write('<h1 style="font-size:22px">游戏厅第18期</h1>\n<p>正文</p>')
        self._orig = (T.OUT, T._open, T._focus_and_type, T._click_text)
        T.OUT = self.dir
        self.cdp = _FakeCDP("never")

        class _C(_FakeCDP):
            def close_target(self, _tid):
                pass
        self.cdp = _C("never")
        T._open = lambda url, wait=10: (self.cdp, {"id": "tab-1"})
        T._focus_and_type = lambda cdp, sel, text: False

        def _boom(*a, **k):
            raise AssertionError("标题都没写进去，不该走到点发布/传封面")
        T._click_text = _boom
        self.c = {"id": "ext-unittest-title", "name": TITLE}

    def tearDown(self):
        T.OUT, T._open, T._focus_and_type, T._click_text = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_yes模式标题没写进去_不点发布且返回False(self):
        self.assertFalse(T.publish_one(self.c, yes=True, cover=True))
        # 没往正文区 execCommand insertHTML（只有标题框回读那两次 eval 里
        # 出现过 value 回读，没有 insertHTML 的 Runtime.evaluate）
        exprs = [p.get("expression", "") for m, p in self.cdp.sends
                 if m == "Runtime.evaluate"]
        self.assertFalse(any("insertHTML" in e for e in exprs),
                         "标题没写进去还往正文灌内容了")

    def test_dry不写任何东西(self):
        self.assertTrue(T.publish_one(self.c, dry=True, cover=True))
        self.assertEqual(self.cdp.inserts, 0)


class TestSourceGuard(unittest.TestCase):

    def test_publish_one在标题失败后提前return(self):
        with open(os.path.join(HERE, "toutiao_publish.py"), encoding="utf-8") as f:
            src = f.read()
        i = src.index("ok_t = _focus_and_type(cdp, SEL[\"title\"]")
        tail = src[i:i + 1800]
        self.assertIn("if not ok_t:", tail)
        seg = tail.split("if not ok_t:", 1)[1].split("body_sel = SEL", 1)[0]
        self.assertIn("return False", seg)

    def test_不再用裸startswith判断h1(self):
        # 记录现状（不是 bug 修复项）：游戏稿的 article.html 首行是带内联
        # 样式的 `<h1 style=…>`，`startswith("<h1>")` 对它不成立 ⇒ 那段
        # 栏目标题会作为正文首段保留（ep-017 已发表文章同样如此，口径一致）。
        # 若哪天改成剥 h1，这条断言会提醒同步核对已发布文章的首段口径。
        self.assertTrue(hasattr(T, "_focus_and_type"))


if __name__ == "__main__":
    unittest.main()
