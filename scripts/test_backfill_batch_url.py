#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""backfill_batch_url_20261130 严格判据单测（纯离线，不连 9222）。"""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location(
    "B", os.path.join(ROOT, "scripts", "_oneoff", "backfill_batch_url_20261130.py"))
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

URL = "https://mp.weixin.qq.com/s/AAAA"
PID = "2247483959"


def remote(url=URL, deleted=False):
    return [{"appmsg_id": PID, "content_url": url, "is_deleted": deleted, "title": "t"}]


def pub(url=None):
    r = {"status": "published", "appmsgid": PID}
    if url is not None:
        r["url"] = url
    return {"1lookup": r}


def mf(url=None):
    node = {"state": "published"}
    if url is not None:
        node["url"] = url
    return {"1lookup": {"wechat": node}}


class TestCheck(unittest.TestCase):
    def rows(self):
        return [("1lookup", PID, URL)]

    def test_happy_path_needs_all(self):
        plan, errs = B.check(remote(), self.rows(), pub(), mf(), {})
        self.assertEqual(errs, [])
        self.assertEqual(len(plan), 1)
        self.assertTrue(all(plan[0][3:]))

    def test_url_conflict_refuse(self):
        plan, errs = B.check(remote("https://mp.weixin.qq.com/s/WRONG"),
                            self.rows(), pub(), mf(), {})
        self.assertTrue(any("content_url" in e for e in errs))

    def test_deleted_refuse(self):
        plan, errs = B.check(remote(deleted=True), self.rows(), pub(), mf(), {})
        self.assertTrue(any("is_deleted" in e for e in errs))

    def test_dup_hit_refuse(self):
        plan, errs = B.check(remote() + remote(), self.rows(), pub(), mf(), {})
        self.assertTrue(any("命中 2 条" in e for e in errs))

    def test_missing_ledger_row_refuse(self):
        plan, errs = B.check(remote(), self.rows(), {}, mf(), {})
        self.assertTrue(any("无此行" in e for e in errs))

    def test_wrong_status_refuse(self):
        p = pub(); p["1lookup"]["status"] = "draft"
        plan, errs = B.check(remote(), self.rows(), p, mf(), {})
        self.assertTrue(any("status" in e for e in errs))

    def test_id_mismatch_refuse(self):
        p = pub(); p["1lookup"]["appmsgid"] = "999"
        plan, errs = B.check(remote(), self.rows(), p, mf(), {})
        self.assertTrue(any("台账 id" in e for e in errs))

    def test_existing_conflict_refuse(self):
        # db 已有不同 url → refuse，不覆盖
        plan, errs = B.check(remote(), self.rows(), pub(), mf(),
                            {"1lookup": (PID, "https://mp.weixin.qq.com/s/OLD")})
        self.assertTrue(any("db.url" in e for e in errs))

    def test_idempotent_when_all_filled(self):
        plan, errs = B.check(remote(), self.rows(), pub(URL), mf(URL),
                            {"1lookup": (PID, URL)})
        self.assertEqual(errs, [])
        self.assertFalse(any(plan[0][3:]))

    def test_partial_need(self):
        # 只缺 manifest
        plan, errs = B.check(remote(), self.rows(), pub(URL), mf(),
                            {"1lookup": (PID, URL)})
        self.assertEqual(errs, [])
        self.assertEqual(plan[0][3:], (False, False, True))


if __name__ == "__main__":
    unittest.main()
