#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""trustmrr 双 URL 补账判据测试：纯函数，不联网、不写盘。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "_oneoff"))
import backfill_trustmrr_url_20261130 as T  # noqa: E402


def remote(main_url="https://mp.weixin.qq.com/s/AAA",
           extra_url="https://mp.weixin.qq.com/s/BBB",
           deleted=False):
    out = []
    for pid, url in ((T.MAIN_ID, main_url), (T.EXTRA_ID, extra_url)):
        out.append({"appmsg_id": pid, "title": T.EXPECT_TITLE,
                    "content_url": url, "is_deleted": deleted,
                    "publish_type": 1})
    return out


def pub(url=None, extra=None, status="published"):
    rec = {"title": T.EXPECT_TITLE, "status": status,
           "appmsgid": T.MAIN_ID, "file": ""}
    if url is not None:
        rec["url"] = url
    if extra is not None:
        rec["extra_urls"] = extra
    return {T.KEY: rec, "other": {"status": "published"}}


class TestBackfillTrustmrrUrl(unittest.TestCase):
    def test_正常干跑_主url空时补两项(self):
        m, e, errors = T.check(remote(), pub())
        self.assertEqual(errors, [])
        self.assertEqual(m, "https://mp.weixin.qq.com/s/AAA")
        self.assertEqual(e, "https://mp.weixin.qq.com/s/BBB")

    def test_主url已一致时只补extra(self):
        _m, _e, errors = T.check(
            remote(), pub(url="https://mp.weixin.qq.com/s/AAA"))
        self.assertEqual(errors, [])

    def test_幂等已有extra_urls(self):
        _m, _e, errors = T.check(
            remote(), pub(url="https://mp.weixin.qq.com/s/AAA",
                          extra=["https://mp.weixin.qq.com/s/BBB"]))
        self.assertEqual(errors, [])

    def test_主url冲突refuse(self):
        _m, _e, errors = T.check(
            remote(), pub(url="https://mp.weixin.qq.com/s/WRONG"))
        self.assertTrue(any("主 url" in x for x in errors))

    def test_extra_urls冲突refuse(self):
        _m, _e, errors = T.check(
            remote(), pub(extra=["https://mp.weixin.qq.com/s/WRONG"]))
        self.assertTrue(any("extra_urls" in x for x in errors))

    def test_线上删稿refuse(self):
        _m, _e, errors = T.check(remote(deleted=True), pub())
        self.assertTrue(any("is_deleted" in x for x in errors))

    def test_标题不符refuse(self):
        r = remote()
        r[1]["title"] = "别的标题"
        _m, _e, errors = T.check(r, pub())
        self.assertTrue(any("标题" in x for x in errors))

    def test_线上appmsg_id重复refuse(self):
        r = remote()
        r.append(dict(r[0]))
        _m, _e, errors = T.check(r, pub())
        self.assertTrue(any("命中 2 条" in x for x in errors))

    def test_台账缺行refuse(self):
        _m, _e, errors = T.check(remote(), {})
        self.assertTrue(any("无 trustmrr 行" in x for x in errors))

    def test_非published态refuse(self):
        _m, _e, errors = T.check(remote(), pub(status="deleted"))
        self.assertTrue(any("status" in x for x in errors))


if __name__ == "__main__":
    unittest.main()
