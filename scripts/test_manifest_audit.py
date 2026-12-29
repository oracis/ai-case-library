#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""manifest_audit.py 回归：只读审计 db→manifest 的 live 记录缺口。

全程临时 sqlite 库 + 临时 manifest，不碰 data/ledger.db 与真 manifest。
钉死 12-16 事故：auditing 只落 db、manifest 没条目 ⇒ 必须报出来。
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import manifest_audit as MA  # noqa: E402

ROOT = os.path.dirname(HERE)


class _AuditBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="manifest_audit_")
        self.db = os.path.join(self.dir, "ledger.db")
        self.mf = os.path.join(self.dir, "manifest.json")
        c = sqlite3.connect(self.db)
        c.execute("create table platform_posts ("
                  "case_id text, platform text, state text, "
                  "published_at text, updated_at text, "
                  "primary key(case_id, platform))")
        c.commit()
        c.close()
        self.write_manifest({})

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def add(self, cid, plat, state, published_at="", updated_at="2026-12-16 13:00"):
        c = sqlite3.connect(self.db)
        c.execute("insert or replace into platform_posts values (?,?,?,?,?)",
                  (cid, plat, state, published_at, updated_at))
        c.commit()
        c.close()

    def write_manifest(self, obj):
        with open(self.mf, "w", encoding="utf-8", newline="") as f:
            json.dump(obj, f, ensure_ascii=False)

    def run_audit(self, since=""):
        return MA.audit(self.db, self.mf, since)


class TestMissingEntry(_AuditBase):
    def test_published_without_manifest_entry_is_reported(self):
        self.add("blawgy-com", "cnblogs", "published", "2026-12-16 12:00")
        r = self.run_audit()
        self.assertEqual(r["checked"], 1)
        self.assertEqual([(m["case_id"], m["platform"]) for m in r["missing"]],
                         [("blawgy-com", "cnblogs")])

    def test_auditing_without_manifest_entry_is_reported(self):
        """12-16 真事故：3dplotter/aliyun 只落 db ⇒ 必须报。"""
        self.add("3dplotter", "aliyun", "auditing", updated_at="2026-12-16 13:03:32")
        r = self.run_audit()
        self.assertEqual(len(r["missing"]), 1)
        self.assertEqual(r["missing"][0]["state"], "auditing")

    def test_wechat_auditing_also_reported(self):
        self.add("picoo", "wechat", "published", "2026-12-16 14:00")
        r = self.run_audit()
        self.assertEqual(len(r["missing"]), 1)
        self.assertEqual(r["missing"][0]["platform"], "wechat")

    def test_draft_rows_are_ignored(self):
        self.add("draft-only", "zhihu", "draft")
        self.add("failed-one", "csdn", "failed")
        r = self.run_audit()
        self.assertEqual(r["checked"], 0)
        self.assertEqual(r["missing"], [])


class TestFieldChecks(_AuditBase):
    def test_auditing_with_published_at_in_manifest_is_flagged(self):
        self.add("blawgy-com", "aliyun", "auditing", updated_at="2026-12-16 13:03")
        self.write_manifest({"blawgy-com": {"aliyun": {
            "state": "draft_saved", "published_at": "2026-12-16 13:05"}}})
        r = self.run_audit()
        self.assertEqual(r["missing"], [])
        self.assertEqual(len(r["pt_on_auditing"]), 1)

    def test_auditing_with_published_at_in_db_is_flagged(self):
        """12-28 demopolish：auditing 行在 db 带了 published_at（红线 #19）。"""
        self.add("demopolish", "toutiao", "auditing", "2026-12-28 17:07",
                 updated_at="2026-12-28 17:07")
        self.write_manifest({"demopolish": {"toutiao": {"state": "draft_saved"}}})
        r = self.run_audit()
        self.assertEqual(r["missing"], [])
        self.assertEqual(len(r["pt_on_auditing"]), 1)
        hit = r["pt_on_auditing"][0]
        self.assertEqual(hit["db_published_at"], "2026-12-28 17:07")
        self.assertEqual(hit["manifest_published_at"], "")

    def test_published_at_drift_is_flagged(self):
        self.add("verse", "bilibili", "published", "2026-12-15 09:17")
        self.write_manifest({"verse": {"bilibili": {
            "state": "published", "published_at": "2026-10-25 02:11"}}})
        r = self.run_audit()
        self.assertEqual(len(r["pt_drift"]), 1)
        self.assertEqual(r["pt_drift"][0]["db"], "2026-12-15 09:17")

    def test_clean_report_has_all_buckets_empty(self):
        self.add("clean", "cnblogs", "published", "2026-12-16 10:00")
        self.write_manifest({"clean": {"cnblogs": {
            "state": "published", "published_at": "2026-12-16 10:00"}}})
        r = self.run_audit()
        self.assertEqual(r["checked"], 1)
        self.assertEqual(r["missing"], [])
        self.assertEqual(r["pt_on_auditing"], [])
        self.assertEqual(r["pt_drift"], [])


class TestSinceFilter(_AuditBase):
    def test_since_excludes_old_gaps(self):
        self.add("old", "aliyun", "published", "2026-11-01 09:00")
        self.add("new", "csdn", "auditing", updated_at="2026-12-16 13:00")
        all_r = self.run_audit()
        self.assertEqual(len(all_r["missing"]), 2)
        recent = self.run_audit("2026-12-16")
        self.assertEqual(recent["checked"], 1)
        self.assertEqual([m["case_id"] for m in recent["missing"]], ["new"])


if __name__ == "__main__":
    unittest.main()
