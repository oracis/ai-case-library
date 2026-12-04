# -*- coding: utf-8 -*-
"""`settle_published` / `probe_aid_state` 的回归测试（2026-12-04）。

守的是三条边界：
  ① 「草稿 47030 已失效 + 旧 aid -404」不是失败，是已提交、等列表；
  ② aid 重分配后必须按「新 id + 标题 + 不在发布前快照里」认亲；
  ③ 没有发布前快照时**不许**只凭标题记账（历史同题旧文会假绿）。

跑法::

    cd scripts && python -X utf8 -m unittest test_bili_settle -v
"""
import io
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import bilibili_publish as bp            # noqa: E402


class FakeClock(object):
    """让 time.time() 按固定步长前进，配 mock 掉 sleep，循环能瞬间跑完。"""

    def __init__(self, step=5.0):
        self.t = 0.0
        self.step = step

    def time(self):
        v = self.t
        self.t += self.step
        return v


class SettleBase(unittest.TestCase):
    def setUp(self):
        self.cdp = mock.Mock()
        self.clock = FakeClock()

    def _run(self, pages, timeout=60, title="T", before_ids=None,
             allow=False, verify=False):
        """pages: 每轮 `list_published_articles` 的返回；跑完返回 settle 结果。"""
        seq = list(pages)

        def fake_list(_cdp, max_page=None):
            return seq.pop(0) if seq else []

        patches = [
            mock.patch.object(bp.time, "time", self.clock.time),
            mock.patch.object(bp.time, "sleep", lambda *_: None),
            mock.patch.object(bp.bili_api, "list_published_articles",
                              side_effect=fake_list),
            mock.patch.object(bp, "probe_aid_state",
                              return_value=("consumed", "47030 已失效")),
            mock.patch.object(bp, "_verify_published_body",
                              return_value=verify),
        ]
        for p in patches:
            p.start()
        try:
            return bp.settle_published(
                self.cdp, "380886", title=title, before_ids=before_ids,
                timeout=timeout, allow_title_without_snapshot=allow, quiet=True)
        finally:
            for p in reversed(patches):
                p.stop()


class TestSettlePublished(SettleBase):
    def test_aid_hit_immediately(self):
        pid, how, _ = self._run([[{"id": 380886, "title": "T"}]])
        self.assertEqual(pid, "380886")
        self.assertIn("aid 命中", how)

    def test_reassigned_title_hit_with_snapshot(self):
        """发布前快照里没有 54216166 ⇒ 认作这次新发的。"""
        pages = [[], [{"id": 54216166, "title": "T"}]]
        pid, how, _ = self._run(pages, before_ids={"54200000"})
        self.assertEqual(pid, "54216166")
        self.assertIn("重分配", how)

    def test_old_same_title_not_counted(self):
        """标题相同但 id 早在快照里 —— 是历史旧文，不许冒认。"""
        pages = [[{"id": 50000000, "title": "T"}]] * 4
        pid, _how, _ = self._run(pages, before_ids={"50000000"}, timeout=30)
        self.assertIsNone(pid)

    def test_no_snapshot_does_not_claim_by_title(self):
        """快照抓失败（None）且未显式放行 ⇒ 宁可报待定，也不假绿。"""
        pages = [[{"id": 54216166, "title": "T"}]] * 3
        pid, _how, _ = self._run(pages, before_ids=None, allow=False)
        self.assertIsNone(pid)

    def test_no_snapshot_allowed_but_body_verify_fails(self):
        pages = [[{"id": 54216166, "title": "T"}]] * 3
        pid, _how, _ = self._run(pages, before_ids=None, allow=True, verify=False)
        self.assertIsNone(pid)

    def test_no_snapshot_allowed_and_body_verified(self):
        pages = [[{"id": 54216166, "title": "T"}]] * 3
        pid, how, _ = self._run(pages, before_ids=None, allow=True, verify=True)
        self.assertEqual(pid, "54216166")
        self.assertIn("重分配", how)

    def test_timeout_diag_says_consumed(self):
        """等满仍没命中时，诊断必须说出「草稿已被消费=大概率已提交」。"""
        pid, how, diag = self._run([[]] * 30, timeout=60)
        self.assertIsNone(pid)
        self.assertEqual(how, "")
        self.assertIn("47030", diag)
        self.assertIn("已提交", diag)


class TestProbeAidState(unittest.TestCase):
    def setUp(self):
        self.cdp = mock.Mock()

    def _probe(self, draft_exc=None, article_ok=False, article_exc=None):
        def fake_view_draft(_cdp, _aid):
            if draft_exc:
                raise RuntimeError(draft_exc)
            return {"content": "正文" * 10, "title": "T"}

        def fake_article_view(_cdp, _aid):
            if article_exc:
                raise RuntimeError(article_exc)
            return {"title": "T", "content": "正文"} if article_ok else None

        import bili_edit_published as bep
        with mock.patch.object(bp.bili_api, "view_draft", side_effect=fake_view_draft), \
                mock.patch.object(bep, "article_view", side_effect=fake_article_view):
            return bp.probe_aid_state(self.cdp, "380886")

    def test_draft_still_there(self):
        state, _ = self._probe()
        self.assertEqual(state, "draft")

    def test_consumed_by_47030(self):
        state, detail = self._probe(
            draft_exc='draft/view 失败：{"code": 47030, "message": "该草稿已失效"}',
            article_exc='article/view 失败：{"code": -404}')
        self.assertEqual(state, "consumed")
        self.assertIn("47030", detail)

    def test_article_side_readable(self):
        state, _ = self._probe(draft_exc="boom", article_ok=True)
        self.assertEqual(state, "article")

    def test_unknown_when_both_unreadable(self):
        state, _ = self._probe(draft_exc="network down", article_exc="-404")
        self.assertEqual(state, "unknown")


class TestTitleLike(unittest.TestCase):
    """列表接口把标题截到 30 字，精确比较会永远认不出（12-04 实测）。"""

    FULL = "Cooldock 是一款让 Mac 程序坞支持深度个性化的桌面增强工具"
    CUT = "Cooldock 是一款让 Mac 程序坞支持深度个性化的桌"

    def test_exact_same(self):
        self.assertTrue(bp._title_like(self.FULL, self.FULL))

    def test_truncated_prefix_matches(self):
        self.assertTrue(bp._title_like(self.CUT, self.FULL))
        self.assertTrue(bp._title_like(self.FULL, self.CUT))

    def test_different_title_not_match(self):
        self.assertFalse(bp._title_like(
            "Cooldock 是一款让 Mac 程序坞支持深度个性化的桌",
            "Roblox 里的 AI 代码与模型协作工具形态拆解"))

    def test_too_short_prefix_rejected(self):
        """极短标题不许靠前缀认亲，否则「AI」会把一堆文章认下来。"""
        self.assertFalse(bp._title_like("AI", "AI 工具合集"))


class TestNoRegressOnOldWindow(unittest.TestCase):
    """`ui_publish_draft` 的失败文案必须把 settle 命令写出来，别只说「查列表」。"""

    def test_source_mentions_settle_hint(self):
        src = io.open(os.path.join(HERE, "bilibili_publish.py"),
                      encoding="utf-8").read()
        self.assertIn("settle --aid", src)
        self.assertIn("别原地重发", src)
        # 发布后回读必须走 settle_published，旧的成功/失败二分文案不该再回来。
        # （文件里另有一处 `time.time() + 40` 是等封面裁剪弹窗，与回读无关，
        #  所以不按那个字符串断言。）
        self.assertIn("settle_published(\n            cdp, aid", src)
        self.assertNotIn("点了发布但已发表列表里既没有 aid", src)


if __name__ == "__main__":
    unittest.main()
