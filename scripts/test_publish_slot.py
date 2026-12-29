#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`publish_slot.decide()` 的日配额 / 两类交替口径测试（离线，不读写台账）。

钉住一条 2026-11-06 用户指出的既有瑕疵：**腾讯云日配额 3，全库却只有两类稿**。
两类都发过之后，旧逻辑仍然固定 `want="game"` 且 reason 写「补另一类」——
理由说反（实际是又发游戏），序列也不讲交替（上一篇是游戏就成了连发两篇）。

新口径：两类都发过 ⇒ 没有「没发过的类」可补，按「上一篇的对面」接着交替
（ai→game→ai），reason 如实写「两类都发过」，不再出现「补另一类」。

跑法：cd scripts && python -X utf8 -m unittest test_publish_slot -v
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import publish_slot as S     # noqa: E402

DAY = "2026-11-06"


class QuotaAlternation(unittest.TestCase):
    """配额 > 类数（3 > 2）时怎么排第三篇。"""

    def setUp(self):
        self._records = S.records
        self._ai_pool = S.ai_pool
        self._game_pool = S.game_pool
        self._missing = S.game_missing_pack
        self._quota = dict(S.DAILY_QUOTA)
        # 两类都有稿：只测「该发哪类」，别让空池把结论拐去 need_draft / blocked
        S.ai_pool = lambda plat, ready_only=True: ["chessigma"]
        S.game_pool = lambda plat: ["ext-ep-001-x"]
        S.game_missing_pack = lambda plat: []

    def tearDown(self):
        S.records = self._records
        S.ai_pool = self._ai_pool
        S.game_pool = self._game_pool
        S.game_missing_pack = self._missing
        S.DAILY_QUOTA.clear()
        S.DAILY_QUOTA.update(self._quota)

    def _decide(self, rows, platform="tencentcloud"):
        S.records = lambda plat: sorted(rows)
        return S.decide(platform, DAY)

    # -------------------------------------------------- 两类都发过（第三篇）

    def test_third_post_follows_alternation_after_game(self):
        """今日 ai → game，第三篇该是 ai（不是再发游戏）。"""
        d = self._decide([("2026-11-06 09:00", "chessigma"),
                          ("2026-11-06 14:00", "ext-ep-001-x")])
        self.assertEqual(d["quota"], 3)
        self.assertEqual(d["kind"], "ai", "上一篇是游戏 ⇒ 第三篇应交替回 AI case")
        self.assertIn("两类都发过", d["reason"])
        self.assertNotIn("补另一类", d["reason"], "两类都发过时没有「另一类」可补")

    def test_third_post_follows_alternation_after_ai(self):
        """今日 game → ai，第三篇该是 game。"""
        d = self._decide([("2026-11-06 09:00", "ext-ep-001-x"),
                          ("2026-11-06 14:00", "chessigma")])
        self.assertEqual(d["kind"], "game")
        self.assertIn("两类都发过", d["reason"])
        self.assertNotIn("补另一类", d["reason"])

    def test_third_post_never_repeats_previous_kind(self):
        """顺序反过来也一样：第三篇永远不等于「今天最后一篇」的类。"""
        seq = [("2026-11-06 09:00", "chessigma"),
               ("2026-11-06 14:00", "ext-ep-001-x")]
        prev = S.kind_of(seq[-1][1])
        self.assertNotEqual(self._decide(seq)["kind"], prev)

    # -------------------------------------------------- 只发过一类（仍应说补）

    def test_single_kind_still_says_other(self):
        """只发过 AI ⇒ 确实还有「另一类」没发，reason 保持「补另一类」。"""
        d = self._decide([("2026-11-06 09:00", "chessigma")])
        self.assertEqual(d["kind"], "game")
        self.assertIn("补另一类", d["reason"])
        self.assertNotIn("两类都发过", d["reason"])

    def test_single_kind_game(self):
        d = self._decide([("2026-11-06 09:00", "ext-ep-001-x")])
        self.assertEqual(d["kind"], "ai")
        self.assertIn("补另一类", d["reason"])

    # -------------------------------------------------- 上限 / 配额 2 平台

    def test_quota_reached_stops(self):
        d = self._decide([("2026-11-06 09:00", "chessigma"),
                          ("2026-11-06 12:00", "ext-ep-001-x"),
                          ("2026-11-06 15:00", "cod-dex")])
        self.assertIsNone(d["kind"])
        self.assertIn("达到上限", d["reason"])

    def test_quota_two_platform_has_no_third_post(self):
        """博客园配额 2：两类发完就停，不能走到「两类都发过还继续」。"""
        d = self._decide([("2026-11-06 09:00", "chessigma"),
                          ("2026-11-06 10:00", "ext-ep-001-x")],
                         platform="cnblogs")
        self.assertIsNone(d["kind"])
        self.assertIn("达到上限", d["reason"])


class DraftMustNotCountAsPublished(unittest.TestCase):
    """2026-11-07：刚建的草稿被误算成「今日已发 1 篇」，挡住真发。

    根因：db.upsert_post 给所有行 setdefault published_at=now，而
    _rows_yun('aliyun') 判「已发」只看 `published_at or remote_id`
    （不看 state）。实测 gojiberryai / aliyun / draftId=1708661 建完草稿，
    decide() 立刻变成 today_count=1、quota=1 ⇒ 「达到上限」。
    修法：显式 state=draft 时 published_at 默认 None（其余行为不变）。
    """

    def _fresh_db(self):
        import sqlite3
        import db
        src = db.get_conn()
        schemas = src.execute(
            "select sql from sqlite_master where type='table' "
            "and name in ('cases','platform_posts')").fetchall()
        db.close_conn()
        conn = sqlite3.connect(':memory:')
        for (sql,) in schemas:
            conn.execute(sql)
        return conn, db

    def test_draft_row_has_no_published_at(self):
        conn, db = self._fresh_db()
        db.upsert_post(conn, 'probe-draft', 'aliyun',
                       {'state': 'draft', 'draft_id': '1708661'})
        row = conn.execute(
            "select state,published_at from platform_posts "
            "where case_id='probe-draft'").fetchone()
        self.assertEqual(row, ('draft', None))

    def test_published_row_still_gets_published_at(self):
        conn, db = self._fresh_db()
        db.upsert_post(conn, 'probe-pub', 'aliyun', {'state': 'published'})
        self.assertTrue(conn.execute(
            "select published_at from platform_posts "
            "where case_id='probe-pub'").fetchone()[0])

    def test_rows_yun_skips_plain_draft(self):
        from unittest.mock import patch
        import db
        conn, _ = self._fresh_db()
        db.upsert_post(conn, 'probe-draft', 'aliyun',
                       {'state': 'draft', 'draft_id': '1'})
        cur = conn.execute("select * from platform_posts")
        cols = [d[0] for d in cur.description]
        post = dict(zip(cols, cur.fetchone()))
        with patch.object(db, 'get_conn', return_value=conn), \
             patch.object(db, 'get_posts_by_platform', return_value=[post]), \
             patch.object(db, 'close_conn', return_value=None):
            self.assertEqual(S._rows_yun('aliyun'), [])


class PlatformTopicBlock(unittest.TestCase):
    """平台级题材黑名单（2026-11-25 公众号群发博彩稿被风控后立）。

    要点：① 名单是**分平台**的，同一 case 在技术向平台照常可发；
          ② 在 `ai_pool` 入池处就剔除（档期/池量跟着池走）；
          ③ 名单里的 id 必须真的存在于 cases.json（防拼写错导致静默失效）。
    """

    GAMBLING = ("betting-tips", "jarvis-bet", "bettrbot", "alphascope")

    def test_wechat_blocks_gambling(self):
        for cid in self.GAMBLING:
            self.assertTrue(S.topic_block("wechat", cid),
                            "公众号应拒发 %s" % cid)

    def test_block_is_per_platform(self):
        # 同一个 case 换技术向平台不受影响（黑名单不是全平台封杀）
        for plat in ("csdn", "zhihu", "tencentcloud", "aliyun", "cnblogs"):
            self.assertEqual(S.topic_block(plat, "betting-tips"), "",
                             "%s 不该被公众号的黑名单连坐" % plat)

    def test_unknown_case_not_blocked(self):
        self.assertEqual(S.topic_block("wechat", "verse"), "")
        self.assertEqual(S.topic_block("wechat", ""), "")
        self.assertEqual(S.topic_block("wechat", None), "")

    def test_ai_pool_drops_blocked(self):
        pool = S.ai_pool("wechat", ready_only=False)
        for cid in S.TOPIC_BLOCK["wechat"]:
            self.assertNotIn(cid, pool, "%s 仍在公众号候选池里" % cid)

    def test_blocked_ids_exist_in_cases(self):
        ids = {c.get("id") for c in (S._load("cases.json") or [])}
        for cid in S.TOPIC_BLOCK["wechat"]:
            self.assertIn(cid, ids,
                          "黑名单里的 %s 在 cases.json 里不存在（拼写错？）" % cid)

    def test_content_ban_applies_on_every_platform(self):
        """#32/#33：用户全平台硬禁令叠加进 topic_block，所有平台都拦。"""
        for plat in ("wechat", "csdn", "zhihu", "tencentcloud", "aliyun",
                     "cnblogs", "toutiao", "xhs", "bilibili", "bilibili2"):
            self.assertTrue(S.topic_block(plat, "quran-unlock"),
                            "%s 没拦下用户否决稿 quran-unlock" % plat)
        # 宗教词 case id 即使不在 VETOED_CASES 也拦
        self.assertTrue(S.topic_block("bilibili2", "ext-quran-app"))

    def test_platform_block_still_per_platform(self):
        """叠加 content_ban 不能破坏平台黑名单的「分平台」语义。"""
        self.assertTrue(S.topic_block("wechat", "betting-tips"))
        self.assertEqual(S.topic_block("csdn", "betting-tips"), "")


class NoDraftMustNotBeSkipped(unittest.TestCase):
    """2026-12-09 用户裁定：无稿不是停发理由，是补稿再发的信号（红线 #6）。

    旧版「游戏期全部发完」→ blocked + kind=None → publish_one 见 kind=None
    就打印「今天不发」收工，12-06/12-07/12-09 三次静默轮空。现在必须显式
    need_new_draft，且汇总闸 outstanding_no_draft 把「该发却没发」判红。
    """

    def setUp(self):
        self._saves = {}
        for name in ("records", "game_pool", "game_missing_pack", "ai_pool",
                     "frozen_until", "_waivers", "decide"):
            self._saves[name] = getattr(S, name)

    def tearDown(self):
        for name, val in self._saves.items():
            setattr(S, name, val)

    def _exhausted_game(self, allow_same_kind=False):
        # 上次发 AI ⇒ 今天轮到 game；game 源发完、缺产物也空；ai 有稿
        S.records = lambda plat: [("2026-12-08 10:00", "chessigma")]
        S.game_pool = lambda plat: []
        S.game_missing_pack = lambda plat: []
        S.ai_pool = lambda plat, ready_only=True: ["foo"]
        S.frozen_until = lambda plat, day=None: None
        return S.decide("bilibili2", "2026-12-09",
                        allow_same_kind=allow_same_kind)

    def test_exhausted_game_is_need_new_draft_not_blocked(self):
        d = self._exhausted_game()
        self.assertEqual(d.get("kind"), "game", "仍轮到游戏类，不是『不发』")
        self.assertTrue(d.get("need_new_draft"), "须显式标记需新写稿")
        self.assertIsNone(d.get("blocked"), "不许再静默 blocked 轮空")

    def test_allow_same_kind_still_legal(self):
        d = self._exhausted_game(allow_same_kind=True)
        self.assertEqual(d.get("kind"), "ai", "显式回退仍是合法出口")
        self.assertTrue(d.get("fallback"))
        self.assertFalse(d.get("need_new_draft"))

    def test_gap_reported_when_not_refilled(self):
        # 沿用 _exhausted_game 的历史记录（12-08 发 AI ⇒ 今天轮到 game、
        # game 源耗尽），当日 12-09 无真发记录 ⇒ 该发却没补稿。
        self._exhausted_game()
        S._waivers = lambda: {}
        gaps = S.outstanding_no_draft("2026-12-09", ["bilibili2"])
        self.assertEqual(len(gaps), 1, "该发却没补稿 ⇒ 缺口")
        self.assertEqual(gaps[0]["platform"], "bilibili2")

    def test_gap_cleared_after_refill(self):
        S.decide = lambda *a, **k: {
            "kind": "game", "need_new_draft": True, "reason": "源耗尽"}
        S.records = lambda plat: [("2026-12-09 13:00", "ep-016-new")]
        S._waivers = lambda: {}
        self.assertEqual(S.outstanding_no_draft("2026-12-09", ["bilibili2"]), [])

    def test_gap_cleared_by_user_waiver(self):
        S.decide = lambda *a, **k: {
            "kind": "game", "need_new_draft": True, "reason": "源耗尽"}
        S.records = lambda plat: []
        S._waivers = lambda: {"2026-12-09": ["bilibili2"]}
        self.assertEqual(S.outstanding_no_draft("2026-12-09", ["bilibili2"]), [],
                         "用户明确否决（waiver）才允许豁免")


class WechatRowsUnion(unittest.TestCase):
    """`_rows_wechat` 必须三源并集：DB ∪ wechat_published.json ∪ wechat_standalone.json。

    2026-12-28 事故：12-25 的 ep-010 扫码成功后补账只写了
    `wechat_standalone.json`，DB 非空时旧实现「有记录就 return」看不见
    这本 ⇒ 档期选稿把已发的 ep-010 又列成候选、重发了一篇。
    """
    def setUp(self):
        self._load = S._load
        self._kind = S._kind_log
        self._db = S.db
        mp = {
            "wechat_published.json": {
                "wx-a": {"status": "published", "published_at": "2026-12-01 10:00"}},
            "wechat_standalone.json": {
                "ep-010-cataclysm-dark-days-ahead":
                    {"status": "published", "published_at": "2026-12-25 12:51"},
                "ep-011-x": {"status": "draft"},
                "ep-012-y": {"status": "deleted", "published_at": "2026-12-03 10:00"}},
        }
        S._load = lambda name: mp.get(name, {})
        S._kind_log = lambda: {}

        class _FakeDB(object):
            def get_conn(self):
                return object()

            def get_posts_by_platform(self, conn, plat, state=None):
                # DB 有已发记录（旧实现到这里就 return，漏掉两本 JSON）
                return [{"case_id": "wx-b", "published_at": "2026-12-02 10:00"}]

            def close_conn(self):
                pass

        S.db = _FakeDB()

    def tearDown(self):
        S._load = self._load
        S._kind_log = self._kind
        S.db = self._db

    def test_union_reads_db_and_both_json_ledgers(self):
        ids = [c for _, c in S.records("wechat")]
        self.assertIn("wx-b", ids)      # DB
        self.assertIn("wx-a", ids)      # wechat_published.json
        self.assertIn("ep-010-cataclysm-dark-days-ahead", ids)  # standalone
        self.assertNotIn("ep-011-x", ids, "draft 不算发过这一类")
        self.assertNotIn("ep-012-y", ids, "deleted 不算发过这一类")

    def test_sent_set_normalised_includes_standalone_game(self):
        """game_pool 的排除集按归一算 —— standalone 的 ep-010 也在里面。"""
        sent = {S._norm_id(c) for _, c in S.records("wechat")}
        self.assertIn(S._norm_id("ep-010-cataclysm-dark-days-ahead"), sent)
        self.assertEqual(S.kind_of("ep-010-cataclysm-dark-days-ahead"), "game")


if __name__ == "__main__":
    unittest.main()
