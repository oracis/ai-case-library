#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`sync_longtail.remember_mcp_drafts` 的台账回归测试（离线、临时库）。

钉住：CSDN 同步助手 MCP 存草稿成功后必须同步写 SQLite `platform_posts`，
否则 `publish_one` 的 remote 闸只读 SQLite 会判「没建过」⇒ 重复建稿。
同时保证草稿不覆盖已 published 的行、不写 published_at。

跑法：cd scripts && python -X utf8 -m unittest test_sync_longtail_mcp_db -v
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import db                      # noqa: E402
import sync_longtail as S      # noqa: E402


class RememberMcpDrafts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_db = os.environ.get("LEDGER_DB")
        cls.tmp = tempfile.mkdtemp(prefix="sync_longtail_mcp_db_")
        os.environ["LEDGER_DB"] = os.path.join(cls.tmp, "test.db")
        db.close_conn()

    @classmethod
    def tearDownClass(cls):
        db.close_conn()
        if cls.orig_db is None:
            os.environ.pop("LEDGER_DB", None)
        else:
            os.environ["LEDGER_DB"] = cls.orig_db
        for name in os.listdir(cls.tmp):
            os.remove(os.path.join(cls.tmp, name))
        os.rmdir(cls.tmp)

    def _row(self, case, platform):
        conn = db.get_conn()
        try:
            r = conn.execute(
                "SELECT * FROM platform_posts WHERE case_id=? AND platform=?",
                (case, platform)).fetchone()
            return dict(r) if r else None
        finally:
            db.close_conn()

    def test_success_registers_draft_and_skips_failed(self):
        ok = {
            "oschina": {"ok": True, "draftId": "3389009",
                        "url": "https://my.oschina.net/u/9772446/blog/ai-write/draft/3389009"},
            "51cto": {"ok": False, "err": "not authenticated"},
        }
        n = S.remember_mcp_drafts("ext-ep-021-veloren", "Veloren 工程拆解", ok)
        self.assertEqual(n, 1)
        row = self._row("ext-ep-021-veloren", "oschina")
        self.assertIsNotNone(row)
        self.assertEqual(row["state"], "draft")
        self.assertEqual(row["draft_id"], "3389009")
        self.assertIsNone(row["published_at"])
        self.assertIsNone(self._row("ext-ep-021-veloren", "51cto"))

    def test_draft_does_not_downgrade_published(self):
        conn = db.get_conn()
        try:
            db.upsert_post(conn, "case-a", "oschina", {
                "state": "published", "remote_id": "12345",
                "published_at": "2026-12-24 12:00",
            })
        finally:
            db.close_conn()
        S.remember_mcp_drafts("case-a", "新标题", {
            "oschina": {"ok": True, "draftId": "999", "url": "https://example.test/999"},
        })
        row = self._row("case-a", "oschina")
        self.assertEqual(row["state"], "published")
        self.assertEqual(row["remote_id"], "12345")
        self.assertEqual(row["published_at"], "2026-12-24 12:00")

    def test_all_failed_writes_nothing(self):
        n = S.remember_mcp_drafts("case-b", "标题", {
            "segmentfault": {"ok": False, "err": "not authenticated"},
        })
        self.assertEqual(n, 0)
        self.assertIsNone(self._row("case-b", "segmentfault"))


if __name__ == "__main__":
    unittest.main()
