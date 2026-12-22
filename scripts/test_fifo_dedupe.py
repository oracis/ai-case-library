#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`fifo_dedupe.py` 的离线单测：临时库 + 临时台账，不碰真库真数据。

守的是 2026-11-07 两起重复稿的架构级根因（PRD #90）：
FIFO 绕过 11 闸，各入口自己用「标题」认亲 ⇒ 标题改过就认不出 ⇒ 重发。
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fifo_dedupe as FD  # noqa: E402


class _Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        self.db_path = os.path.join(self.tmp, "ledger.db")
        c = sqlite3.connect(self.db_path)
        c.execute("CREATE TABLE platform_posts (case_id TEXT, platform TEXT, "
                  "state TEXT, remote_id TEXT)")
        c.commit()
        c.close()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def add_post(self, cid, platform, state, remote_id=""):
        c = sqlite3.connect(self.db_path)
        c.execute("INSERT INTO platform_posts VALUES (?,?,?,?)",
                  (cid, platform, state, remote_id))
        c.commit()
        c.close()

    def put(self, name, obj):
        with open(os.path.join(self.data, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)

    def ids(self, platform, **kw):
        return FD.published_case_ids(
            platform, db_path=self.db_path, data_dir=self.data, **kw)


class TestNorm(_Env):
    def test_ext前缀归一到游戏仓同一期(self):
        self.assertEqual(FD.norm("ext-ep-003-freedoom"), "ep-003-freedoom")
        self.assertEqual(FD.norm("  ext-ep-001-x "), "ep-001-x")
        self.assertEqual(FD.norm(""), "")

    def test_普通id不受影响(self):
        self.assertEqual(FD.norm("divine-widgets"), "divine-widgets")


class TestUnion(_Env):
    def test_db和JSON取并集而不是只认db(self):
        self.add_post("db-only", "xhs", "published")
        self.put("xhs_published.json",
                 [{"id": "json-only"}, {"id": "divine-widgets"}])
        self.assertEqual(self.ids("xhs"),
                         {"db-only", "json-only", "divine-widgets"})

    def test_两套id归一后算同一个案例(self):
        self.add_post("ext-ep-003-freedoom", "wechat", "published")
        self.put("wechat_published.json", {"ep-003-freedoom":
                                          {"status": "published"}})
        self.assertEqual(self.ids("wechat"), {"ep-003-freedoom"})

    def test_只拦published不拦draft(self):
        self.add_post("draft-case", "xhs", "draft")
        # 草稿记录也带 remote_id（草稿 id），不许据此判「已发表」
        self.add_post("draft-with-remote", "xhs", "draft", "100001090")
        self.put("wechat_published.json",
                 {"pending": {"status": "draft"},
                  "published-one": {"status": "published"}})
        self.assertNotIn("draft-case", self.ids("xhs"))
        self.assertNotIn("draft-with-remote", self.ids("xhs"))
        self.assertEqual(self.ids("wechat"), {"published-one"})

    def test_草稿带remote_id不许误杀FIFO候选(self):
        """公众号实跑抓到：status=draft + appmsgid 非空 ⇒ 不能算已发。"""
        self.add_post("verse", "wechat", "draft", "100001090")
        self.add_post("ai-smart-decor", "wechat", "draft", "100001079")
        self.put("wechat_published.json",
                 {"verse": {"status": "draft"},
                  "ai-smart-decor": {"status": "draft"}})
        self.assertEqual(self.ids("wechat"), set())

    def test_manifest里published但db没有也算已发(self):
        self.put("publish_manifest.json",
                 {"outrank": {"bilibili": {"state": "published"}},
                  "other": {"bilibili": {"state": "draft"}}})
        self.assertEqual(self.ids("bilibili"), {"outrank"})

    def test_extra补旁证(self):
        self.assertEqual(self.ids("bilibili2", extra=["ext-ep-004-quake"]),
                         {"ep-004-quake"})

    def test_库不存在时不炸也不许凭空建表(self):
        """读函数不许写盘：库不存在时返回空集，且不能凭空造出库文件。"""
        missing = os.path.join(self.tmp, "nope.db")
        self.assertEqual(FD.published_case_ids(
            "xhs", db_path=missing, data_dir=self.data), set())
        self.assertFalse(os.path.exists(missing))

    def test_deleted也算已占用不许被自动重发(self):
        """2026-11-10：公众号 `wx-100000514`（appmsgid=2247485037）平台侧
        `is_deleted=true`（用户截图 + 接口回读双证）。

        删一篇是**人工决定**（删的是带破折号的重复稿，另建了一篇替代）。
        FIFO 不该把它当「这个 case 没发过」再自动发一次 —— 那等于替人
        撤销删除决定。所以 `deleted` 进 `OCCUPIED_STATES`。
        ⚠ 与「草稿带 remote_id 不许判已发」不冲突：那条讲的是**草稿**，
          这里讲的是 `state='deleted'` 本身。
        """
        self.add_post("wx-100000514", "wechat", "deleted", "100000514")
        self.put("wechat_published.json",
                 {"wx-100000514": {"status": "deleted"},
                  "still-draft": {"status": "draft"}})
        got = self.ids("wechat")
        self.assertIn("wx-100000514", got)
        self.assertNotIn("still-draft", got)

    def test_deleted不许污染published集合的语义(self):
        """`deleted` 只在「已占用」里；`PUBLISHED_STATES` 保持纯「已发表」。"""
        self.assertNotIn("deleted", FD.PUBLISHED_STATES)
        self.assertIn("deleted", FD.OCCUPIED_STATES)
        self.assertTrue(FD.PUBLISHED_STATES <= FD.OCCUPIED_STATES)


class TestFilterRows(_Env):
    ROWS = [
        {"title": "Divine：给站长卖网站挂件"},   # 标题改过，按 case 仍要拦
        {"title": "最久的未发稿"},
        {"title": "认不出的孤儿稿"},
    ]

    def _case_of(self, r):
        return {"Divine：给站长卖网站挂件": "divine-widgets",
                "最久的未发稿": "coral"}.get(r["title"], "")

    def test_已发案例的旧标题稿被跳过(self):
        kept, skipped = FD.filter_rows(
            self.ROWS, "xhs", self._case_of,
            case_ids={"divine-widgets"}, verbose=False)
        self.assertEqual([r["title"] for r in kept],
                         ["最久的未发稿", "认不出的孤儿稿"])
        self.assertEqual([c for c, _ in skipped], ["divine-widgets"])

    def test_孤儿稿不被拦死(self):
        kept, _ = FD.filter_rows(
            [self.ROWS[2]], "xhs", self._case_of,
            case_ids={"divine-widgets", "coral"}, verbose=False)
        self.assertEqual(len(kept), 1)

    def test_全是已发案例时返回空且不假绿(self):
        kept, skipped = FD.filter_rows(
            self.ROWS[:2], "xhs", self._case_of,
            case_ids={"divine-widgets", "coral"}, verbose=False)
        self.assertEqual(kept, [])
        self.assertEqual(len(skipped), 2)

    def test_传入case_ids时不重复读盘(self):
        with mock.patch.object(FD, "published_case_ids") as pub:
            FD.filter_rows(self.ROWS, "xhs", self._case_of,
                           case_ids={"divine-widgets"}, verbose=False)
        self.assertFalse(pub.called)

    def test_case_is_published认不出孤儿返回False(self):
        with mock.patch.object(FD, "published_case_ids",
                               return_value={"divine-widgets"}):
            self.assertTrue(FD.case_is_published("xhs", "divine-widgets"))
            self.assertFalse(FD.case_is_published("xhs", "never-heard-of"))
            self.assertFalse(FD.case_is_published("xhs", ""))

    def test_批次键台账不许被当成已发案例(self):
        """longtail_sync / yun_finalize 的键不是「已发表案例」清单。"""
        self.put("longtail_sync.json", {"shipfast-2026-11-04-1": {"ok": True}})
        self.put("yun_finalize.json",
                 {"chessigma": {"tc_state": "draft"}})
        self.assertEqual(self.ids("tencentcloud"), set())
        self.assertEqual(self.ids("aliyun"), set())


class TestXhsSameCaliber(unittest.TestCase):
    """小红书先修的并集读口与共用读口在真库上不许漂移。"""

    def test_两份读口对xhs的已发集合一致(self):
        import xhs_publish as X
        a = {FD.norm(c) for c in X._published_case_ids_union() if c}
        b = FD.published_case_ids("xhs")
        self.assertTrue(a.issubset(b),
                        "共用读口漏了 xhs 已发案例：%s" % sorted(a - b)[:5])


class TestOrphanPolicy(_Env):
    """2026-12-22 孤儿稿策略 ③④：精确补认亲 + 每轮限额 1 条 + 清单。"""

    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.tmp, "out", "articles")
        os.makedirs(self.out)
        self.put("toutiao_titles.json", {
            "ext-ep-019-vvvvvv": {"title": "VVVVVV，没有跳跃键的跳跃游戏"},
        })
        with open(os.path.join(self.out, "divine-widgets.html"),
                  "w", encoding="utf-8", newline="") as f:
            f.write("<h1>Divine：给站长卖网站挂件</h1><p>正文</p>")
        with open(os.path.join(self.out, "ep-001-super-mario-bros.md"),
                  "w", encoding="utf-8", newline="") as f:
            f.write("# 马力欧兄弟，被 JS 重写的 1985 经典\n正文")

    def _index(self):
        return FD.build_title_index(data_dir=self.data, out_dir=self.out)

    def test_标题精确唯一命中才补认亲(self):
        idx = self._index()
        cid, src = FD.resolve_orphan("VVVVVV，没有跳跃键的跳跃游戏", idx)
        self.assertEqual((cid, src), ("ep-019-vvvvvv", "toutiao_titles.json"))
        cid, src = FD.resolve_orphan("Divine：给站长卖网站挂件", idx)
        self.assertEqual((cid, src), ("divine-widgets", "out/articles"))
        self.assertEqual(FD.resolve_orphan("完全没见过的标题", idx), ("", ""))
        self.assertEqual(FD.resolve_orphan("", idx), ("", ""))

    def test_多义标题拒绝自动认亲绝不投票(self):
        self.put("cases.json", [
            {"id": "case-a", "name": "重名产品"},
            {"id": "case-b", "name": "重名产品"},
        ])
        idx = self._index()
        self.assertEqual(FD.resolve_orphan("重名产品", idx), ("", ""))

    def test_filter_rows补认亲后按已发剔除(self):
        rows = [{"title": "Divine：给站长卖网站挂件"},
                {"title": "认不出的孤儿稿"}]
        kept, skipped = FD.filter_rows(
            rows, "wechat", lambda _r: "", case_ids={"divine-widgets"},
            title_of=lambda r: r["title"], index=self._index(), verbose=False)
        self.assertEqual([r["title"] for r in kept], ["认不出的孤儿稿"])
        self.assertEqual([c for c, _ in skipped], ["divine-widgets"])

    def test_孤儿每轮最多放行1条其余暂缓(self):
        rows = [{"title": "孤儿1"}, {"title": "孤儿2"}, {"title": "孤儿3"}]
        kept, deferred, report = FD.partition_orphans(
            rows, case_of=lambda _r: "", title_of=lambda r: r["title"],
            id_of=lambda r: r["title"], index=self._index(), verbose=False)
        self.assertEqual([r["title"] for r in kept], ["孤儿1"])
        self.assertEqual([x["title"] for x in deferred], ["孤儿2", "孤儿3"])
        self.assertEqual([x["title"] for x in report["orphans"]],
                         ["孤儿1", "孤儿2", "孤儿3"])
        self.assertEqual(report["max_orphans"], 1)

    def test_补认亲转正不占孤儿限额(self):
        rows = [{"title": "Divine：给站长卖网站挂件"},
                {"title": "孤儿1"}, {"title": "孤儿2"}]
        kept, deferred, report = FD.partition_orphans(
            rows, case_of=lambda _r: "", title_of=lambda r: r["title"],
            index=self._index(), verbose=False)
        self.assertEqual([r["title"] for r in kept],
                         ["Divine：给站长卖网站挂件", "孤儿1"])
        self.assertEqual([x["title"] for x in deferred], ["孤儿2"])
        self.assertEqual(report["resolved"][0]["cid"], "divine-widgets")

    def test_write_orphan_report原子落盘且只读索引不写盘(self):
        idx = self._index()
        before = sorted(os.listdir(self.out))
        self.assertEqual(FD.resolve_orphan("孤儿", idx), ("", ""))
        self.assertEqual(sorted(os.listdir(self.out)), before)
        p = os.path.join(self.tmp, "orphan_drafts.json")
        FD.write_orphan_report({"orphans": [{"title": "孤儿1"}],
                                "deferred": []}, path=p)
        got = json.load(open(p, encoding="utf-8"))
        self.assertEqual(got["orphans"][0]["title"], "孤儿1")
        self.assertNotIn(b"\r\n", open(p, "rb").read())


class TestEntryIntegration(unittest.TestCase):
    """三入口必须接进共用孤儿策略，防止只改 fifo_dedupe 却没人调用。"""

    def test_三入口都接了补认亲与孤儿限额(self):
        import inspect
        import bilibili_publish as BP
        import wechat_fifo as WF
        import xhs_publish as XP
        for fn in (BP.send_draft, WF.pick_oldest, XP.pick_draft):
            src = inspect.getsource(fn)
            self.assertIn("FD.partition_orphans", src, fn.__name__)
            self.assertIn("title_of=", src, fn.__name__)
        for fn in (WF.pick_oldest, XP.pick_draft):
            self.assertIn("FD.resolve_orphan", inspect.getsource(fn),
                          fn.__name__)
        self.assertIn("FD.build_title_index", inspect.getsource(BP.send_draft))


if __name__ == "__main__":
    unittest.main(verbosity=2)
