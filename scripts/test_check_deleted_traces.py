#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`check_deleted_traces.py` 的离线单测（临时目录 + 临时 sqlite，不碰真台账）。"""
import io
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

import check_deleted_traces as CDT  # noqa: E402


def _mk(tmp, published=None, standalone=None, manifest=None, db_rows=()):
    """写三本 JSON 台账 + 一个最小 ledger.db，返回 db 路径。"""
    def dump(name, obj):
        p = os.path.join(tmp, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            json.dump(obj if obj is not None else {}, f, ensure_ascii=False)
    dump("wechat_published.json", published)
    dump("wechat_standalone.json", standalone)
    dump("publish_manifest.json", manifest)
    db = os.path.join(tmp, "ledger.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE platform_posts "
                "(platform TEXT, case_id TEXT, remote_id TEXT, state TEXT, title TEXT)")
    for r in db_rows:
        con.execute("INSERT INTO platform_posts VALUES (?,?,?,?,?)", r)
    con.commit()
    con.close()
    return db


class Scan(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cdt_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _scan(self, **kw):
        db = _mk(self.tmp, **kw)
        return CDT.scan(self.tmp, db)

    def test_干净留痕行OK(self):
        f, s = self._scan(
            standalone={"old-case": {"title": "T", "status": "deleted",
                                     "deleted_appmsgid": "2247485001"}},
            db_rows=[("wechat", "old-case", "", "deleted", "T")])
        self.assertEqual(s["fail"], 0)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["level"], "OK")
        self.assertEqual(f[0]["deleted_ids"], ["2247485001"])

    def test_活字段还挂已删id报FAIL(self):
        f, s = self._scan(
            standalone={"old-case": {"title": "T", "status": "published",
                                     "deleted_appmsgid": "111",
                                     "appmsgid": "111"}},
            db_rows=[("wechat", "old-case", "222", "published", "T")])
        self.assertEqual(s["fail"], 1)
        self.assertEqual(f[0]["level"], "FAIL")
        self.assertTrue(any("仍挂在活字段" in r for r in f[0]["reasons"]))

    def test_同标题正稿撞车报FAIL(self):
        # 旧式 superseded_appmsgid 行：is_deleted_keep 不认（只认 deleted_appmsgid /
        # status=deleted）⇒ 同标题正稿存在时 sync --apply 会把正稿 id 写回旧行
        f, s = self._scan(
            standalone={
                "old-case": {"title": "T", "status": "published",
                             "superseded_appmsgid": "111"},
                "new-case": {"title": "T", "status": "published",
                             "appmsgid": "222"},
            },
            db_rows=[("wechat", "old-case", "222", "published", "T")])
        self.assertEqual(s["fail"], 1)
        old = [x for x in f if x["path"] == "old-case"][0]
        self.assertEqual(old["level"], "FAIL")
        self.assertTrue(any("不会被 sync 跳过" in r for r in old["reasons"]))

    def test_带deleted_appmsgid的同标题旧行OK(self):
        f, s = self._scan(
            standalone={
                "old-case": {"title": "T", "status": "published",
                             "deleted_appmsgid": "111"},
                "new-case": {"title": "T", "status": "published",
                             "appmsgid": "222"},
            },
            db_rows=[("wechat", "old-case", "222", "published", "T")])
        self.assertEqual(s["fail"], 0)
        old = [x for x in f if x["path"] == "old-case"][0]
        self.assertEqual(old["level"], "OK")

    def test_db仍指已删id报FAIL(self):
        f, s = self._scan(
            standalone={"old-case": {"title": "T", "status": "deleted",
                                     "deleted_appmsgid": "111"}},
            db_rows=[("wechat", "old-case", "111", "published", "T")])
        self.assertEqual(s["fail"], 1)
        self.assertTrue(any("仍指向已删 id" in r for r in f[0]["reasons"]))

    def test_普通已发行不进留痕清单(self):
        f, s = self._scan(
            standalone={"live-case": {"title": "T", "status": "published",
                                      "appmsgid": "222"}},
            db_rows=[("wechat", "live-case", "222", "published", "T")])
        self.assertEqual(s["traces"], 0)
        self.assertEqual(f, [])

    def test_旧式删除行给WARN不FAIL(self):
        f, s = self._scan(
            standalone={"old-case": {"title": "T", "status": "deleted",
                                     "appmsgid": "111"}},
            db_rows=[("wechat", "old-case", "111", "deleted", "T")])
        self.assertEqual(s["fail"], 0)
        self.assertEqual(s["warn"], 1)
        self.assertTrue(any("旧式删除行" in r for r in f[0]["reasons"]))

    def test_manifest嵌套解析(self):
        f, s = self._scan(
            manifest={"case-x": {"toutiao": {"state": "deleted",
                                             "remote_id": "999"}}},
            db_rows=[("toutiao", "case-x", "999", "deleted", "")])
        self.assertEqual(s["traces"], 1)
        self.assertEqual(f[0]["file"], "publish_manifest.json")
        self.assertEqual(f[0]["platform"], "toutiao")
        self.assertEqual(f[0]["level"], "WARN")

    def test_db无对应行给WARN(self):
        f, s = self._scan(
            standalone={"old-case": {"title": "T", "status": "deleted",
                                     "deleted_appmsgid": "111"}})
        self.assertEqual(s["fail"], 0)
        self.assertTrue(any("db 无对应行" in r for r in f[0]["reasons"]))


class MainExitCode(unittest.TestCase):

    def _run(self, findings, summary):
        buf = io.StringIO()
        with mock.patch.object(CDT, "scan", return_value=(findings, summary)), \
                mock.patch("sys.stdout", buf):
            rc = CDT.main([])
        return rc, buf.getvalue()

    def test_无FAIL返回0(self):
        summary = {"traces": 1, "ok": 1, "warn": 0, "fail": 0,
                   "db_deleted_rows": 1, "errors": []}
        rc, out = self._run([], summary)
        self.assertEqual(rc, 0)
        self.assertIn("无 FAIL", out)

    def test_有FAIL返回1(self):
        summary = {"traces": 1, "ok": 0, "warn": 0, "fail": 1,
                   "db_deleted_rows": 1, "errors": []}
        rc, out = self._run([], summary)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL 1 项", out)

    def test_读盘失败返回2(self):
        summary = {"traces": 0, "ok": 0, "warn": 0, "fail": 0,
                   "db_deleted_rows": 0, "errors": ["db 不存在"]}
        rc, out = self._run([], summary)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
