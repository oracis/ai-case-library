#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`wechat_standalone_sync.py` 的离线单测（不连浏览器、不写真实台账）。

钉住 2027-01-01 的坑：旧稿被删后留痕行（deleted_appmsgid / status=deleted）
与正稿标题一字不差，对账按标题精确匹配会把正稿 id 写回旧行
（published_appmsgid/url 复活）—— 必须跳过，且不标 missing。
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import wechat_standalone_sync as WSS  # noqa: E402
import wechat_publish as WP  # noqa: E402

TITLE = "OpenTTD：用 C++ 重写运输大亨的模拟引擎"


class IsDeletedKeep(unittest.TestCase):

    def test_带deleted_appmsgid的published旧行跳过(self):
        rec = {"title": TITLE, "status": "published",
               "deleted_appmsgid": "2247485179"}
        self.assertTrue(WSS.is_deleted_keep(rec))

    def test_status为deleted跳过(self):
        self.assertTrue(WSS.is_deleted_keep({"title": TITLE, "status": "deleted"}))

    def test_正常已发行不跳过(self):
        rec = {"title": TITLE, "status": "published",
               "published_appmsgid": "2247485204"}
        self.assertFalse(WSS.is_deleted_keep(rec))

    def test_草稿行不跳过(self):
        rec = {"title": "x", "status": "draft", "appmsgid": "100001241"}
        self.assertFalse(WSS.is_deleted_keep(rec))

    def test_非dict不跳过(self):
        self.assertFalse(WSS.is_deleted_keep(None))
        self.assertFalse(WSS.is_deleted_keep("x"))


class MainSkipDeleted(unittest.TestCase):

    def _run(self, sa, published, drafts):
        tmp = tempfile.mkdtemp(prefix="wss_test_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "wechat_standalone.json")
        with open(path, "w", encoding="utf-8", newline="") as f:
            json.dump(sa, f, ensure_ascii=False)
        with mock.patch.object(WSS, "SA_PATH", path), \
                mock.patch.object(WP, "CDP", lambda port: object()), \
                mock.patch.object(WP, "_connect_mp", lambda cdp: ("tid", "tok")), \
                mock.patch.object(WSS, "_remote",
                                  lambda cdp, tok: (published, drafts, True)), \
                mock.patch.object(sys, "argv",
                                  ["wechat_standalone_sync.py", "--apply"]):
            rc = WSS.main()
        with open(path, encoding="utf-8") as f:
            return rc, json.load(f)

    def test_旧行跳过_正稿行正常对账(self):
        old_url = "https://mp.weixin.qq.com/s/Oqff5-QS3002JUaHIBosJA"
        new_url = "https://mp.weixin.qq.com/s/1JhwjvICtdwc15z5X2JOiQ"
        sa = {
            "ext-ep-007-openttd": {
                "title": TITLE, "status": "published",
                "deleted_appmsgid": "2247485179",
                "content_url": old_url, "url": old_url,
            },
            "ext-ep-007-openttd-rebuild": {
                "title": TITLE, "status": "published",
                "appmsgid": "2247485204",
                "published_appmsgid": "2247485204", "url": new_url,
            },
        }
        published = {WSS.ws.norm_title(TITLE): {
            "appmsgid": "2247485204", "url": new_url, "title": TITLE}}
        rc, out = self._run(sa, published, {"100009999"})
        self.assertEqual(rc, 0)
        old = out["ext-ep-007-openttd"]
        # 旧行：不写回正稿 id、不标 missing、deleted_appmsgid 与 url 保持原样
        self.assertNotIn("published_appmsgid", old)
        self.assertNotIn("appmsgid", old)
        self.assertEqual(old["deleted_appmsgid"], "2247485179")
        self.assertEqual(old["url"], old_url)
        self.assertEqual(old["status"], "published")
        self.assertNotIn("note", old)
        # 正稿行：正常命中远端、字段不动
        new = out["ext-ep-007-openttd-rebuild"]
        self.assertEqual(new["published_appmsgid"], "2247485204")
        self.assertEqual(new["url"], new_url)

    def test_普通已发行标题命中仍正常更新(self):
        url = "https://mp.weixin.qq.com/s/abcdefghijklmnopqrstuv"
        sa = {"some-case": {"title": "普通标题", "status": "draft",
                            "appmsgid": "100001111"}}
        published = {WSS.ws.norm_title("普通标题"): {
            "appmsgid": "2247485999", "url": url, "title": "普通标题"}}
        rc, out = self._run(sa, published, set())
        self.assertEqual(rc, 0)
        rec = out["some-case"]
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["published_appmsgid"], "2247485999")
        self.assertEqual(rec["url"], url)


if __name__ == "__main__":
    unittest.main()
