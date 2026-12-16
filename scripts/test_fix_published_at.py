#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 B fix_published_at 的隔离测试（临时库 + 临时 manifest，不碰真台账）。"""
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

import fix_published_at as B   # noqa: E402

SCHEMA_CASES = "CREATE TABLE cases (id TEXT PRIMARY KEY, type TEXT)"
SCHEMA_POSTS = """CREATE TABLE platform_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL, platform TEXT NOT NULL, state TEXT,
    remote_id TEXT, url TEXT, title TEXT, draft_id TEXT,
    attempt INTEGER DEFAULT 0, published_at TEXT, updated_at TEXT, note TEXT,
    UNIQUE(case_id, platform))"""

OLD = "2026-10-25 02:11"
NEW = "2026-12-15 09:17"


class _Env(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="fix_pub_at_")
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

    def _insert(self, cid, plat, state="published", pt=OLD, note="n"):
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO cases(id,type) VALUES(?,?) "
                  "ON CONFLICT(id) DO NOTHING", (cid, "ai"))
        c.execute("INSERT INTO platform_posts(case_id,platform,state,published_at,"
                  "title,note,attempt,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                  (cid, plat, state, pt, "t", note, 1, OLD))
        c.commit()
        c.close()

    def _node(self, at=OLD, pt=OLD, title="t", **extra):
        node = {"state": "published", "at": at, "published_at": pt, "title": title}
        node.update(extra)
        return node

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


class TestFixPublishedAt(_Env):
    def test_01_advance_success_and_zero_drift(self):
        """前进成功：db pt 与 manifest at/pt 同步真值，非目标字段零漂移。"""
        self._insert("verse", "toutiao")
        self._write_mf({"verse": {"toutiao": self._node()}})
        plan = self._plan([{"case_id": "verse", "platform": "toutiao",
                            "published_at": NEW, "evidence": "公开页回读"}])
        self.assertEqual(self._run(plan, apply=True), 0)
        row = self._row("verse", "toutiao")
        self.assertEqual(row["published_at"][:16], NEW)
        self.assertEqual(row["title"], "t")
        self.assertEqual(row["note"], "n")
        self.assertEqual(row["updated_at"], OLD)   # 只 SET published_at
        node = self._read_mf()["verse"]["toutiao"]
        self.assertEqual(node["published_at"][:16], NEW)
        self.assertEqual(node["at"][:16], NEW)
        self.assertEqual(node["title"], "t")

    def test_02_rewind_rejected(self):
        """回拨拒绝：输入早于 db 现值 ⇒ 整批拒绝、磁盘零变化。"""
        self._insert("back", "xhs", pt=NEW)
        self._write_mf({"back": {"xhs": self._node(at=NEW, pt=NEW)}})
        plan = self._plan([{"case_id": "back", "platform": "xhs", "published_at": OLD}])
        with open(self.db, "rb") as f:
            db_before = f.read()
        mf_before = self._read_mf()
        self.assertEqual(self._run(plan, apply=True), 1)
        with open(self.db, "rb") as f:
            self.assertEqual(f.read(), db_before)
        self.assertEqual(self._read_mf(), mf_before)

    def test_03_non_published_rows_rejected(self):
        """草稿/deleted 行拒绝（红线 #19：pt 只属 published 行）。"""
        self._insert("draft1", "xhs", state="draft")
        self._insert("gone", "xhs", state="deleted")
        self._write_mf({"draft1": {"xhs": self._node()}, "gone": {"xhs": self._node()}})
        plan = self._plan([
            {"case_id": "draft1", "platform": "xhs", "published_at": NEW},
            {"case_id": "gone", "platform": "xhs", "published_at": NEW}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("draft1", "xhs")["published_at"], OLD)
        self.assertEqual(self._row("gone", "xhs")["published_at"], OLD)

    def test_04_invalid_timestamp_rejected(self):
        """非法时点：格式错 + 非真日历日 ⇒ 整批拒绝。"""
        self._insert("bad", "xhs")
        self._write_mf({"bad": {"xhs": self._node()}})
        for bad in ("2026-12-15", "2026-02-30 10:00"):
            plan = self._plan([{"case_id": "bad", "platform": "xhs",
                                "published_at": bad}], "bad_%s.json" % bad[:10])
            self.assertEqual(self._run(plan, apply=True), 1)
            self.assertEqual(self._row("bad", "xhs")["published_at"], OLD)

    def test_05_missing_row_and_manifest_node_rejected(self):
        """db 行不存在 / manifest 条目缺失 ⇒ 拒绝，不借机新建条目。"""
        self._insert("norow", "xhs")
        self._write_mf({"norow": {"xhs": self._node()}})
        self._insert("nomani", "xhs")
        plan = self._plan([
            {"case_id": "ghost", "platform": "xhs", "published_at": NEW},
            {"case_id": "nomani", "platform": "xhs", "published_at": NEW}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(set(self._read_mf()), {"norow"})   # 没有新建 nomani 条目
        self.assertEqual(self._row("nomani", "xhs")["published_at"], OLD)

    def test_06_idempotent_skip(self):
        """db 与 manifest 都已一致 ⇒ 返回 0、不写盘。"""
        self._insert("same", "xhs", pt=NEW)
        self._write_mf({"same": {"xhs": self._node(at=NEW, pt=NEW)}})
        plan = self._plan([{"case_id": "same", "platform": "xhs", "published_at": NEW}])
        with open(self.db, "rb") as f:
            db_before = f.read()
        mf_before = self._read_mf()
        self.assertEqual(self._run(plan, apply=True), 0)
        with open(self.db, "rb") as f:
            self.assertEqual(f.read(), db_before)
        self.assertEqual(self._read_mf(), mf_before)

    def test_07_dry_run_no_write(self):
        """默认干跑：db 字节 + manifest 对象都不变，且无备份产生。"""
        self._insert("dry", "xhs")
        self._write_mf({"dry": {"xhs": self._node()}})
        plan = self._plan([{"case_id": "dry", "platform": "xhs", "published_at": NEW}])
        with open(self.db, "rb") as f:
            db_before = f.read()
        mf_before = self._read_mf()
        self.assertEqual(self._run(plan, apply=False), 0)
        with open(self.db, "rb") as f:
            self.assertEqual(f.read(), db_before)
        self.assertEqual(self._read_mf(), mf_before)
        self.assertEqual([f for f in os.listdir(self.dir) if "fix_pt" in f], [])

    def test_08_backup_created_and_original(self):
        """--apply 后备份存在且为写前原样。"""
        self._insert("bk", "xhs")
        self._write_mf({"bk": {"xhs": self._node(title="orig")}})
        plan = self._plan([{"case_id": "bk", "platform": "xhs", "published_at": NEW}])
        self.assertEqual(self._run(plan, apply=True), 0)
        baks = [f for f in os.listdir(self.dir) if f.startswith("ledger_fix_pt_")]
        mbaks = [f for f in os.listdir(self.dir) if f.startswith("publish_manifest_fix_pt_")]
        self.assertEqual((len(baks), len(mbaks)), (1, 1))
        with open(os.path.join(self.dir, mbaks[0]), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["bk"]["xhs"]["published_at"], OLD)
        bc = sqlite3.connect(os.path.join(self.dir, baks[0]))
        pt = bc.execute("SELECT published_at FROM platform_posts WHERE case_id='bk'").fetchone()[0]
        bc.close()
        self.assertEqual(pt, OLD)

    def test_09_rowcount_fail_rollback(self):
        """rowcount=0 ⇒ RuntimeError，不提交。"""
        fake_cur = mock.MagicMock()
        fake_cur.rowcount = 0
        fake_conn = mock.MagicMock()
        fake_conn.cursor.return_value = fake_cur
        with self.assertRaises(RuntimeError):
            B.apply_db(fake_conn, [{"case_id": "rb", "platform": "xhs",
                                    "published_at": NEW, "need_db": True}])
        fake_conn.commit.assert_not_called()
        fake_cur.execute.assert_called_once()

    def test_10_duplicate_in_plan(self):
        """同一 (case_id, platform) 在清单里重复 ⇒ 整批拒绝。"""
        self._insert("dup", "xhs")
        self._write_mf({"dup": {"xhs": self._node()}})
        plan = self._plan([
            {"case_id": "dup", "platform": "xhs", "published_at": NEW},
            {"case_id": "dup", "platform": "xhs", "published_at": "2026-12-16 10:00"}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("dup", "xhs")["published_at"], OLD)

    def test_11_manifest_at_note_not_rewound(self):
        """manifest at 带备注且更晚 ⇒ 只前进一步，保留备注原文。"""
        late_at = "2026-12-16 10:00 UI复核"
        self._insert("note", "xhs")
        self._write_mf({"note": {"xhs": self._node(at=late_at)}})
        plan = self._plan([{"case_id": "note", "platform": "xhs", "published_at": NEW}])
        self.assertEqual(self._run(plan, apply=True), 0)
        node = self._read_mf()["note"]["xhs"]
        self.assertEqual(node["at"], late_at)          # 更晚的 at 不被回拨
        self.assertEqual(node["published_at"][:16], NEW)
        self.assertEqual(self._row("note", "xhs")["published_at"][:16], NEW)

    def test_12_other_rows_and_cases_zero_drift(self):
        """其它 db 行、其它 manifest case 逐字段不变。"""
        self._insert("target", "xhs")
        self._insert("other", "csdn", pt="2026-11-01 08:00", note="keep")
        self._write_mf({
            "target": {"xhs": self._node()},
            "other": {"csdn": self._node(at="2026-11-01 08:00",
                                           pt="2026-11-01 08:00", title="keep")},
        })
        plan = self._plan([{"case_id": "target", "platform": "xhs", "published_at": NEW}])
        self.assertEqual(self._run(plan, apply=True), 0)
        other = self._row("other", "csdn")
        self.assertEqual((other["published_at"], other["note"], other["title"]),
                         ("2026-11-01 08:00", "keep", "t"))
        self.assertEqual(self._read_mf()["other"]["csdn"],
                         {"state": "published", "at": "2026-11-01 08:00",
                          "published_at": "2026-11-01 08:00", "title": "keep"})


if __name__ == "__main__":
    unittest.main()
