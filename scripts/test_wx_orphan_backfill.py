#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wx_orphan_backfill 编排测试：只验调用顺序/参数/停止条件，不碰真实台账。"""
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wx_orphan_backfill as W  # noqa: E402


class TestWxOrphanBackfill(unittest.TestCase):
    def _argv(self, *extra):
        return ["wx_orphan_backfill.py"] + list(extra)

    @patch("wx_orphan_backfill.subprocess.call")
    def test_默认两步干跑(self, call):
        call.return_value = 0
        with patch.object(sys, "argv", self._argv()):
            self.assertEqual(W.main(), 0)
        self.assertEqual(call.call_count, 2)
        for c, path in zip(call.call_args_list, W.STEPS):
            cmd = c.args[0]
            self.assertEqual(cmd[1], path)
            self.assertNotIn("--apply", cmd)

    @patch("wx_orphan_backfill.subprocess.call")
    def test_apply后默认干跑复验(self, call):
        call.return_value = 0
        with patch.object(sys, "argv", self._argv("--apply")):
            self.assertEqual(W.main(), 0)
        self.assertEqual(call.call_count, 4)
        for i, c in enumerate(call.call_args_list):
            has = "--apply" in c.args[0]
            self.assertEqual(has, i < 2)
            self.assertEqual(c.args[0][1], W.STEPS[i % 2])

    @patch("wx_orphan_backfill.subprocess.call")
    def test_no_verify只跑两步apply(self, call):
        call.return_value = 0
        with patch.object(sys, "argv", self._argv("--apply", "--no-verify")):
            self.assertEqual(W.main(), 0)
        self.assertEqual(call.call_count, 2)
        self.assertTrue(all("--apply" in c.args[0]
                            for c in call.call_args_list))

    @patch("wx_orphan_backfill.subprocess.call")
    def test_第一步失败立即停下(self, call):
        call.return_value = 1
        with patch.object(sys, "argv", self._argv("--apply")):
            self.assertEqual(W.main(), 1)
        self.assertEqual(call.call_count, 1)

    @patch("wx_orphan_backfill.os.path.isfile")
    @patch("wx_orphan_backfill.subprocess.call")
    def test_子步骤缺失直接拒绝(self, call, isfile):
        isfile.return_value = False
        with patch.object(sys, "argv", self._argv("--apply")):
            self.assertEqual(W.main(), 2)
        call.assert_not_called()


class TestDiscoverCandidates(unittest.TestCase):
    """发现模式：纯函数 + 只读入口，不碰真实台账/网络。"""

    def _fixture(self):
        local = {
            "wx-a": {"title": "甲", "published_appmsgid": "2247485001",
                     "appmsgid": "100000001"},
        }
        remote = [
            {"appmsg_id": "2247485001", "title": "甲", "content_url": "u1",
             "publish_type": 101, "is_deleted": False},
            {"appmsg_id": "2247485099", "title": "陌生新文",
             "content_url": "https://mp.weixin.qq.com/s/x", "publish_type": 1,
             "is_deleted": False, "batch_msgid": 2247485099},
        ]
        standalone = {
            "orphan-b": {"title": "陌生新文", "appmsgid": "100000099",
                         "file": "b.html"},
        }
        cases = [{"id": "wx-a", "name": "甲"}]
        return local, remote, standalone, cases

    def test_按standalone标题推出key并带出草稿镜像(self):
        local, remote, standalone, cases = self._fixture()
        cands, dup = W.discover_candidates(
            remote, local, standalone, {c["id"]: c for c in cases},
            title_matcher=lambda cid, c: (local.get(cid) or {}).get("title"))
        self.assertEqual(dup, set())
        self.assertEqual(len(cands), 1)
        c = cands[0]
        self.assertEqual(c["appmsg_id"], "2247485099")
        self.assertEqual(c["suggested_key"], "orphan-b")
        self.assertEqual(c["status"], "suggested")
        self.assertEqual(c["draft_id"], "100000099")
        self.assertEqual(c["file"], "b.html")
        self.assertIn("standalone 标题唯一命中", c["evidence"])

    def test_无旁证时标unresolved不猜key(self):
        local, remote, _sa, cases = self._fixture()
        cands, _dup = W.discover_candidates(
            remote, local, {}, {c["id"]: c for c in cases},
            title_matcher=lambda cid, c: (local.get(cid) or {}).get("title"))
        self.assertEqual(len(cands), 1)
        self.assertIsNone(cands[0]["suggested_key"])
        self.assertEqual(cands[0]["status"], "unresolved")
        self.assertIn("需人工裁定", cands[0]["evidence"])

    def test_id旁证优先且排除群发真id当草稿镜像(self):
        rec = {"published_appmsgid": "2247485001", "appmsgid": "100000001",
               "file": "a.html", "title": "陌生新文"}
        key, evidence, draft, file_ = W.suggest_key(
            "2247485001", "陌生新文", {"orphan-a": rec}, {}, {},
            title_matcher=None)
        self.assertEqual(key, "orphan-a")
        self.assertIn("published_appmsgid=2247485001", evidence)
        self.assertEqual(draft, "100000001")
        self.assertEqual(file_, "a.html")

    def test_多条id命中判歧义不瞎认(self):
        sa = {
            "a": {"appmsgid": "100000009"},
            "b": {"draft_appmsgid": "100000009"},
        }
        key, evidence, _d, _f = W.suggest_key(
            "100000009", "无关标题", sa, {}, {}, title_matcher=None)
        self.assertIsNone(key)
        self.assertIn("歧义", evidence)

    def test_发现模式只读且未发现孤儿返回0(self):
        local, remote, standalone, cases = self._fixture()
        remote = remote[:1]  # 唯一一条已被真 id 认亲
        buf = io.StringIO()
        with patch.object(W, "live_published", return_value=remote), \
                patch.object(W.ws, "load_local", return_value=local), \
                patch.object(W.atomicio, "read_json", return_value=standalone), \
                patch.object(W.wp, "load_cases", return_value=cases), \
                patch("wx_orphan_backfill.subprocess.call") as call:
            rc = W.run_discover(out=buf)
        self.assertEqual(rc, 0)
        self.assertIn("未发现新孤儿", buf.getvalue())
        call.assert_not_called()

    def test_发现孤儿返回1且输出关键证据(self):
        local, remote, standalone, cases = self._fixture()
        buf = io.StringIO()
        with patch.object(W, "live_published", return_value=remote), \
                patch.object(W.ws, "load_local", return_value=local), \
                patch.object(W.atomicio, "read_json", return_value=standalone), \
                patch.object(W.wp, "load_cases", return_value=cases), \
                patch("wx_orphan_backfill.subprocess.call") as call:
            rc = W.run_discover(out=buf)
        text = buf.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("2247485099", text)
        self.assertIn("orphan-b", text)
        self.assertIn("未写任何台账", text)
        self.assertIn("published_at 不要抄 standalone", text)
        call.assert_not_called()

    def test_现场拉取失败返回2不读台账(self):
        buf = io.StringIO()
        with patch.object(W, "live_published",
                          side_effect=RuntimeError("9222 未登录")), \
                patch.object(W.ws, "load_local") as load_local:
            rc = W.run_discover(out=buf)
        self.assertEqual(rc, 2)
        self.assertIn("9222 未登录", buf.getvalue())
        load_local.assert_not_called()

    def test_json模式输出可解析候选(self):
        local, remote, standalone, cases = self._fixture()
        buf = io.StringIO()
        with patch.object(W, "live_published", return_value=remote), \
                patch.object(W.ws, "load_local", return_value=local), \
                patch.object(W.atomicio, "read_json", return_value=standalone), \
                patch.object(W.wp, "load_cases", return_value=cases):
            rc = W.run_discover(as_json=True, out=buf)
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["remote"], 2)
        self.assertEqual(len(data["candidates"]), 1)
        self.assertEqual(data["candidates"][0]["suggested_key"], "orphan-b")

    def test_discover与apply互斥(self):
        with patch.object(sys, "argv", ["wx_orphan_backfill.py",
                                        "--discover", "--apply"]):
            with self.assertRaises(SystemExit) as ctx:
                W.main()
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
