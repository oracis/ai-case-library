#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审核态复核脚本单测：判据分类 / 时间戳口径 / 追加不覆盖 / 双回读。全程不联网。"""
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import db                                                       # noqa: E402
import audit_pending_recheck as AR                               # noqa: E402

SCHEMA = """
create table platform_posts(
  id integer primary key autoincrement,
  case_id text, platform text, state text, remote_id text, url text,
  title text, draft_id text, attempt integer default 0,
  published_at text, updated_at text, note text);
"""


class TestPlan(unittest.TestCase):
    def test_cloud_published_promotes(self):
        rows = [{"platform": "aliyun", "case_id": "x", "remote_id": "123",
                 "draft_id": "9", "title": "标题", "updated_at": "2026-12-01 10:00",
                 "published_at": None, "url": "", "state": "auditing"}]
        acts = AR.plan(rows, judge=lambda r: {"state": "published", "evidence": "ok"},
                       pubs={}, today="2026-12-21")
        self.assertEqual(acts[0]["action"], "promote")
        self.assertEqual(acts[0]["via"], "cloud")
        self.assertEqual(acts[0]["at"], "2026-12-01 10:00")   # 提交时点，不是 today
        self.assertEqual(acts[0]["today"], "2026-12-21")

    def test_cloud_auditing_waits(self):
        rows = [{"platform": "aliyun", "case_id": "x", "remote_id": "123",
                 "draft_id": "9", "title": "标题", "updated_at": "2026-12-01 10:00",
                 "published_at": None, "url": "", "state": "auditing"}]
        acts = AR.plan(rows, judge=lambda r: {"state": "auditing", "evidence": "404"},
                       pubs={})
        self.assertEqual(acts[0]["action"], "wait")

    def test_cloud_no_remote_is_manual(self):
        rows = [{"platform": "tencentcloud", "case_id": "x", "remote_id": "",
                 "draft_id": "9", "title": "标题", "updated_at": "2026-12-01 10:00",
                 "published_at": None, "url": "", "state": "auditing"}]
        called = []
        acts = AR.plan(rows, judge=lambda r: called.append(1), pubs={})
        self.assertEqual(acts[0]["action"], "manual")
        self.assertFalse(called)                                 # 没 id 不判据

    def test_toutiao_unique_title_promotes(self):
        rows = [{"platform": "toutiao", "case_id": "ext-x", "remote_id": "",
                 "draft_id": "", "title": "67个开源游戏引擎与框架", "updated_at": "2026-12-21 08:14",
                 "published_at": None, "url": "", "state": "auditing"}]
        acts = AR.plan(rows, judge=None,
                       pubs={"771111": "67个开源游戏引擎与框架：动手前先读源码"})
        self.assertEqual(acts[0]["action"], "promote")
        self.assertEqual(acts[0]["via"], "toutiao")
        self.assertEqual(acts[0]["remote_id"], "771111")

    def test_toutiao_ambiguous_title_is_manual(self):
        rows = [{"platform": "toutiao", "case_id": "ext-x", "remote_id": "",
                 "draft_id": "", "title": "同一个标题", "updated_at": "2026-12-21 08:14",
                 "published_at": None, "url": "", "state": "auditing"}]
        acts = AR.plan(rows, judge=None,
                       pubs={"1": "同一个标题", "2": "同一个标题：另一篇"})
        self.assertEqual(acts[0]["action"], "manual")

    def test_other_platform_is_manual_not_promoted(self):
        rows = [{"platform": "bilibili2", "case_id": "viktor", "remote_id": "350233",
                 "draft_id": "350233", "title": "Viktor", "updated_at": "2026-12-18 22:25",
                 "published_at": None, "url": "", "state": "auditing"}]
        acts = AR.plan(rows, judge=lambda r: {"state": "published"}, pubs={})
        self.assertEqual(acts[0]["action"], "manual")            # 无判据不硬推
        done, fail = AR.apply_actions(acts, do_write=True)
        self.assertEqual((done, fail), ([], []))                 # manual 从不写

    def test_dry_run_never_writes(self):
        rows = [{"platform": "aliyun", "case_id": "x", "remote_id": "123",
                 "draft_id": "9", "title": "标题", "updated_at": "2026-12-01 10:00",
                 "published_at": None, "url": "", "state": "auditing"}]
        acts = AR.plan(rows, judge=lambda r: {"state": "published"}, pubs={})
        done, fail = AR.apply_actions(acts, do_write=False)
        self.assertEqual(len(done), 1)
        self.assertFalse(done[0]["applied"])


class TestTimestamp(unittest.TestCase):
    def test_submitted_at_prefers_updated_at(self):
        self.assertEqual(
            AR.submitted_at({"updated_at": "2026-12-01 10:00",
                             "published_at": "2026-12-21 09:00"}),
            "2026-12-01 10:00")

    def test_submitted_at_falls_back(self):
        self.assertEqual(
            AR.submitted_at({"updated_at": "", "published_at": "2026-12-05 08:00"}),
            "2026-12-05 08:00")


class TestApplyAndVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.old_env = os.environ.get("LEDGER_DB")
        conn = sqlite3.connect(self.tmp.name)
        conn.executescript(SCHEMA)
        conn.execute("insert into platform_posts(case_id,platform,state,remote_id,"
                     "draft_id,title,updated_at,note) values(?,?,?,?,?,?,?,?)",
                     ("x", "aliyun", "auditing", "123", "9", "标题",
                      "2026-12-01 10:00", "[旧审计链] 别被洗掉"))
        conn.commit()
        conn.close()
        os.environ["LEDGER_DB"] = self.tmp.name
        db.close_conn()                         # 丢掉可能连着真库的线程本地连接

    def tearDown(self):
        db.close_conn()
        if self.old_env is None:
            os.environ.pop("LEDGER_DB", None)
        else:
            os.environ["LEDGER_DB"] = self.old_env
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_verify_accepts_matching_state_and_time(self):
        done = [{"platform": "aliyun", "case": "x", "at": "2026-12-01 10:00",
                 "applied": True}]
        c = db.get_conn()
        c.execute("update platform_posts set state='published', published_at=? "
                  "where case_id='x'", ("2026-12-01 10:00",))
        c.commit()
        self.assertEqual(AR.verify(done), [])

    def test_verify_catches_missing_promote(self):
        done = [{"platform": "aliyun", "case": "x", "at": "2026-12-01 10:00",
                 "applied": True}]
        bad = AR.verify(done)
        self.assertEqual(len(bad), 1)
        self.assertIn("state", bad[0]["why"])

    def test_verify_catches_time_drift(self):
        done = [{"platform": "aliyun", "case": "x", "at": "2026-12-01 10:00",
                 "applied": True}]
        c = db.get_conn()
        c.execute("update platform_posts set state='published', published_at=? "
                  "where case_id='x'", ("2026-12-21 09:00",))  # 写成 now ⇒ 吃档期
        c.commit()
        bad = AR.verify(done)
        self.assertEqual(len(bad), 1)
        self.assertIn("漂移", bad[0]["why"])

    def test_dry_run_done_is_not_verified(self):
        done = [{"platform": "aliyun", "case": "x", "at": "2026-12-01 10:00",
                 "applied": False}]
        self.assertEqual(AR.verify(done), [])                    # 没写就不用核


if __name__ == "__main__":
    unittest.main(verbosity=2)
