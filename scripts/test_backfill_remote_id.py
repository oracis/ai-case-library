#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 A backfill_remote_id 的隔离测试（临时库 + 临时 manifest，不碰真台账）。"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import backfill_remote_id as B   # noqa: E402

SCHEMA_CASES = "CREATE TABLE cases (id TEXT PRIMARY KEY, type TEXT)"
SCHEMA_POSTS = """CREATE TABLE platform_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL, platform TEXT NOT NULL, state TEXT,
    remote_id TEXT, url TEXT, title TEXT, draft_id TEXT,
    attempt INTEGER DEFAULT 0, published_at TEXT, updated_at TEXT, note TEXT,
    UNIQUE(case_id, platform))"""


class _Env(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="backfill_rid_")
        self.db = os.path.join(self.dir, "ledger.db")
        self.mf = os.path.join(self.dir, "manifest.json")
        c = sqlite3.connect(self.db)
        c.execute(SCHEMA_CASES)
        c.execute(SCHEMA_POSTS)
        c.commit()
        c.close()
        self._write_mf({})

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write_mf(self, obj):
        with open(self.mf, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=2))

    def _read_mf(self):
        with open(self.mf, encoding="utf-8") as f:
            return json.load(f)

    def _insert(self, cid, plat, state="published", rid="", title="t", note="n"):
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO cases(id,type) VALUES(?,?) "
                  "ON CONFLICT(id) DO NOTHING", (cid, "ai"))
        c.execute("INSERT INTO platform_posts(case_id,platform,state,remote_id,title,note,"
                  "attempt,published_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (cid, plat, state, rid, title, note, 1,
                   "2026-12-01 10:00", "2026-12-01 10:00"))
        c.commit()
        c.close()

    def _row(self, cid, plat):
        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        r = c.execute("SELECT * FROM platform_posts WHERE case_id=? AND platform=?",
                      (cid, plat)).fetchone()
        c.close()
        return dict(r) if r else None

    def _plan(self, items, name="plan.json"):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(items, ensure_ascii=False))
        return p

    def _run(self, plan, apply=False):
        return B.run(plan, db_path=self.db, manifest_path=self.mf, apply=apply)


class TestBackfillRemoteId(_Env):
    def test_01_fill_empty_and_zero_drift(self):
        """补空成功：db 与 manifest 的 rid 写入，非目标字段零漂移。"""
        self._insert("viktor", "xhs")
        self._write_mf({"viktor": {"xhs": {"state": "published", "title": "t"}}})
        plan = self._plan([{"case_id": "viktor", "platform": "xhs",
                            "remote_id": "RID-1", "draft_id": "D-1", "url": "http://u"}])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(self._row("viktor", "xhs")["remote_id"], "RID-1")
        self.assertEqual(self._row("viktor", "xhs")["title"], "t")
        self.assertEqual(self._row("viktor", "xhs")["note"], "n")
        node = self._read_mf()["viktor"]["xhs"]
        self.assertEqual(node["remote_id"], "RID-1")
        self.assertEqual(node["title"], "t")   # 非目标字段未动

    def test_02_existing_value_not_overwritten(self):
        """已有值不覆盖：db rid 非空且不同 ⇒ 整批拒绝。"""
        self._insert("vid", "xhs", rid="OLD")
        plan = self._plan([{"case_id": "vid", "platform": "xhs", "remote_id": "NEW"}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("vid", "xhs")["remote_id"], "OLD")

    def test_03_same_value_only_patch_manifest(self):
        """db 已有同值：不写 db，只补 manifest（不触发 rowcount=0）。"""
        self._insert("same", "xhs", rid="RID-S")
        self._write_mf({"same": {"xhs": {"state": "published"}}})
        plan = self._plan([{"case_id": "same", "platform": "xhs", "remote_id": "RID-S"}])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(self._row("same", "xhs")["remote_id"], "RID-S")
        self.assertEqual(self._read_mf()["same"]["xhs"]["remote_id"], "RID-S")

    def test_04_id_collision_rejected(self):
        """串号检测：同一 rid 被别的 case 占用 ⇒ 整批拒绝，不部分写。"""
        self._insert("owner", "xhs", rid="TAKEN")
        self._insert("other", "xhs")
        plan = self._plan([{"case_id": "other", "platform": "xhs", "remote_id": "TAKEN"}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("other", "xhs")["remote_id"], "")

    def test_05_state_precondition(self):
        """state 前置：草稿/deleted 行拒绝。"""
        self._insert("draft1", "xhs", state="draft")
        self._insert("gone", "xhs", state="deleted")
        plan = self._plan([
            {"case_id": "draft1", "platform": "xhs", "remote_id": "R1"},
            {"case_id": "gone", "platform": "xhs", "remote_id": "R2"}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("draft1", "xhs")["remote_id"], "")
        self.assertEqual(self._row("gone", "xhs")["remote_id"], "")

    def test_06_backup_created_and_original(self):
        """--apply 后备份存在且为写前原样。"""
        self._insert("bk", "xhs")
        self._write_mf({"bk": {"xhs": {"state": "published", "title": "orig"}}})
        plan = self._plan([{"case_id": "bk", "platform": "xhs", "remote_id": "RID-B"}])
        self.assertEqual(self._run(plan, apply=True), 0)
        baks = [f for f in os.listdir(self.dir) if f.startswith("ledger_backfill_rid_")]
        mbaks = [f for f in os.listdir(self.dir) if f.startswith("publish_manifest_backfill_rid_")]
        self.assertEqual(len(baks), 1)
        self.assertEqual(len(mbaks), 1)
        with open(os.path.join(self.dir, mbaks[0]), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["bk"]["xhs"]["title"], "orig")
        bc = sqlite3.connect(os.path.join(self.dir, baks[0]))
        rid = bc.execute("SELECT remote_id FROM platform_posts WHERE case_id='bk'").fetchone()[0]
        bc.close()
        self.assertEqual(rid, "")   # 备份是写前状态

    def test_07_dry_run_no_write(self):
        """默认干跑：磁盘零变化。"""
        self._insert("dry", "xhs")
        self._write_mf({"dry": {"xhs": {"state": "published"}}})
        plan = self._plan([{"case_id": "dry", "platform": "xhs", "remote_id": "RID-D"}])
        db_before = open(self.db, "rb").read()
        mf_before = self._read_mf()
        self.assertEqual(self._run(plan, apply=False), 0)
        self.assertEqual(open(self.db, "rb").read(), db_before)
        self.assertEqual(self._read_mf(), mf_before)

    def test_08_rowcount_fail_rollback(self):
        """rowcount 失败抛异常：假 conn 的 cursor.rowcount=0 ⇒ RuntimeError。"""
        fake_cur = mock.MagicMock()
        fake_cur.rowcount = 0
        fake_conn = mock.MagicMock()
        fake_conn.cursor.return_value = fake_cur
        with self.assertRaises(RuntimeError):
            B.apply_db(fake_conn, [{"case_id": "rb", "platform": "xhs",
                                    "remote_id": "RID-R", "need_db": True}])
        fake_conn.commit.assert_not_called()   # 失败不提交
        fake_cur.execute.assert_called_once()  # 只尝试一条

    def test_09_duplicate_in_plan(self):
        """清单内同 rid 重复给不同 case ⇒ 整批拒绝。"""
        self._insert("a", "xhs")
        self._insert("b", "xhs")
        plan = self._plan([
            {"case_id": "a", "platform": "xhs", "remote_id": "DUP"},
            {"case_id": "b", "platform": "xhs", "remote_id": "DUP"}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("a", "xhs")["remote_id"], "")
        self.assertEqual(self._row("b", "xhs")["remote_id"], "")


if __name__ == "__main__":
    unittest.main()
