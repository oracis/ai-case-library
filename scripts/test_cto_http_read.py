#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""51CTO 纯 HTTP 读路径 + auditing→published 自动判定回归测试（2027-01-02）。

钉住的边界：
  ① 只读：cookie 经一次 `Network.getAllCookies` 取，不开 tab、不落盘。
  ② `read_list` / `read_manager` 对无 cookie、挑战页、改版计数缺失都返回失败。
  ③ `judge` 纯函数：标题唯一命中 + 待审核=0 + 未通过=0 + is_hide/type 非隐藏
     ⇒ published；任一不满足 ⇒ auditing（不写 published_at）；登录/挑战 ⇒ manual。
  ④ `audit_pending_recheck` 接入 51CTO：单行 UPDATE、published_at 沿用提交时点、
     note 只追加、只推 auditing；标题可从本地 draft md 取。
  ⑤ `longtail_publish` 对 51CTO 走 HTTP 读，待审返回退出码 8（非失败、别重发）。
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import cto_http_read as C                                    # noqa: E402
import audit_pending_recheck as AR                            # noqa: E402
import longtail_publish as LP                                  # noqa: E402
import db                                                      # noqa: E402

TITLE = "Vid.AI：端到端短视频生成链路的结构设计与实现边界"


def snap(counts=None, items=None, ok=True, manual=False, err=""):
    return {"ok": ok, "manual": manual, "err": err,
            "counts": counts if counts is not None else {
                "全部": 9, "待审核": 0, "公开": 9, "私密": 0, "未通过": 0},
            "items": items if items is not None else [
                {"blog_id": 15219646, "title": TITLE, "type": 1, "is_hide": 0}]}


# --------------------------------------------------------------- 纯 HTTP 读
class TestHttpRead(unittest.TestCase):
    def test_read_list_解析列表(self):
        body = json.dumps({"status": 1, "data": {"list": [
            {"blog_id": 15219646, "title": TITLE, "type": 1, "is_hide": 0}]}})
        with mock.patch.object(C, "_read_http", return_value=(200, body)):
            r = C.read_list("k=v")
        self.assertTrue(r["ok"])
        self.assertEqual(r["items"][0]["blog_id"], 15219646)

    def test_read_list_无登录与坏JSON(self):
        with mock.patch.object(C, "_read_http",
                               return_value=(200, '{"status":0,"msg":"请先登录"}')):
            r = C.read_list("k=v")
        self.assertFalse(r["ok"])
        self.assertIn("请先登录", r["err"])
        with mock.patch.object(C, "_read_http", return_value=(200, "<html>")):
            self.assertFalse(C.read_list("k=v")["ok"])
        self.assertFalse(C.read_list("")["ok"])

    def test_read_manager_解析五类计数(self):
        html = ("<html><body>全部 (9) 待审核 (0) 公开 (9) 私密 (0) 未通过 (0)"
                "</body></html>")
        with mock.patch.object(C, "_read_http", return_value=(200, html)):
            r = C.read_manager("k=v")
        self.assertTrue(r["ok"])
        self.assertEqual(r["counts"], {"全部": 9, "待审核": 0, "公开": 9,
                                      "私密": 0, "未通过": 0})

    def test_read_manager_挑战页与改版(self):
        with mock.patch.object(C, "_read_http",
                               return_value=(200, "<html>TEOJsChallenge</html>")):
            self.assertFalse(C.read_manager("k=v")["ok"])
        with mock.patch.object(C, "_read_http",
                               return_value=(200, "<html>改版了</html>")):
            self.assertFalse(C.read_manager("k=v")["ok"])

    def test_read_登录失效归manual(self):
        with mock.patch.object(C, "harvest_cookies", return_value={"PHPSESSID": "x"}), \
             mock.patch.object(C, "read_list", return_value={
                 "ok": False, "items": [], "err": "status=0 msg='请先登录'", "status": 200}), \
             mock.patch.object(C, "read_manager", return_value={
                 "ok": False, "counts": {}, "err": "manager 未解析到五类计数"}):
            r = C.read()
        self.assertFalse(r["ok"])
        self.assertTrue(r["manual"])

    def test_harvest_cookies_只取51cto域不落盘(self):
        class FakeWS:
            def __init__(self, url):
                self.url = url
                self.sock = mock.Mock()
                self.sent = []
                self._i = 0

            def send_text(self, s):
                self.sent.append(json.loads(s))

            def recv_text(self):
                self._i += 1
                if self._i == 1:
                    return json.dumps({"id": 1, "result": {}})
                return json.dumps({"id": 2, "result": {"cookies": [
                    {"name": "PHPSESSID", "value": "SECRET", "domain": ".51cto.com"},
                    {"name": "other", "value": "NO", "domain": ".example.com"}]}})

            def close(self):
                pass

        with mock.patch.object(C, "_opener") as op, \
             mock.patch("cdp_core.WS", FakeWS):
            op.return_value.open.return_value.__enter__.return_value.read.return_value = (
                b'{"webSocketDebuggerUrl":"ws://127.0.0.1:9333/devtools/browser/x"}')
            ck = C.harvest_cookies()
        self.assertEqual(ck, {"PHPSESSID": "SECRET"})
        self.assertFalse(os.path.exists(os.path.join(HERE, "..", "tmp",
                                                     "_cto_cookies.json")))


# --------------------------------------------------------------- 判据
class TestJudge(unittest.TestCase):
    def test_通过(self):
        j = C.judge(TITLE, snap=snap())
        self.assertTrue(j["ok"])
        self.assertEqual(j["state"], "published")
        self.assertEqual(j["remote_id"], "15219646")
        self.assertEqual(j["url"], "https://blog.51cto.com/u_17834927/15219646")
        self.assertIn("待审核=0", j["detail"])

    def test_待审核或末通过非零拦下(self):
        for key in ("待审核", "未通过"):
            cnt = snap()["counts"]
            cnt[key] = 1
            j = C.judge(TITLE, snap=snap(counts=cnt))
            self.assertEqual(j["state"], "auditing")
            self.assertFalse(j["ok"])

    def test_is_hide与type辅助拦下(self):
        for item in ({"blog_id": 1, "title": TITLE, "type": 1, "is_hide": 1},
                     {"blog_id": 1, "title": TITLE, "type": "pending", "is_hide": 0},
                     {"blog_id": 1, "title": TITLE, "type": 1, "is_hide": 0,
                      "status": "审核中"}):
            j = C.judge(TITLE, snap=snap(items=[item]))
            self.assertEqual(j["state"], "auditing", item)
            self.assertFalse(j["ok"])

    def test_标题非唯一与未命中(self):
        dup = snap(items=[{"blog_id": 1, "title": TITLE, "is_hide": 0},
                          {"blog_id": 2, "title": TITLE, "is_hide": 0}])
        self.assertEqual(C.judge(TITLE, snap=dup)["state"], "manual")
        self.assertEqual(C.judge("另一个标题", snap=snap())["state"], "auditing")

    def test_读失败归人工(self):
        j = C.judge(TITLE, snap=snap(ok=False, manual=True, err="请先登录"))
        self.assertEqual(j["state"], "manual")
        j2 = C.judge(TITLE, snap=snap(ok=False, manual=False, err="网络超时"))
        self.assertEqual(j2["state"], "auditing")


# --------------------------------------------------------------- 批量复核接入
class TestRecheckIntegration(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE platform_posts (case_id TEXT, platform TEXT, state TEXT, "
            "title TEXT, remote_id TEXT, url TEXT, published_at TEXT, note TEXT, "
            "updated_at TEXT, draft_id TEXT)")
        self.conn.execute(
            "INSERT INTO platform_posts VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("vid-ai", "51cto", "auditing", TITLE, "15219646", "", None,
             "longtail_publish: 待审核", "2026-12-31 11:53:00", ""))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def _row(self):
        return dict(self.conn.execute("SELECT * FROM platform_posts").fetchone())

    def test_plan与推进沿用提交时点(self):
        rows = AR.load_auditing(conn=self.conn)
        acts = AR.plan(rows, cto_snap=snap(), today="2027-01-02")
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["action"], "promote")
        self.assertEqual(acts[0]["via"], "cto")
        with mock.patch.object(db, "get_conn", return_value=self.conn), \
             mock.patch.object(db, "close_conn", side_effect=lambda: None):
            done, fail = AR.apply_actions(acts, do_write=True)
        self.assertFalse(fail)
        self.assertEqual(len(done), 1)
        r = self._row()
        self.assertEqual(r["state"], "published")
        self.assertEqual(r["published_at"], "2026-12-31 11:53:00")
        self.assertEqual(r["url"], "https://blog.51cto.com/u_17834927/15219646")
        self.assertIn("longtail_publish", r["note"])
        self.assertIn("51CTO 后台纯 HTTP 读", r["note"])

    def test_仍审核归wait不写盘(self):
        cnt = snap()["counts"]
        cnt["待审核"] = 1
        acts = AR.plan(AR.load_auditing(conn=self.conn),
                       cto_snap=snap(counts=cnt))
        self.assertEqual(acts[0]["action"], "wait")
        self.assertEqual(self._row()["state"], "auditing")
        self.assertIsNone(self._row()["published_at"])

    def test_title_of_读本地51cto草稿(self):
        d = tempfile.mkdtemp(prefix="cto_title_")
        try:
            folder = os.path.join(d, "drafts", "newbatch", "51cto")
            os.makedirs(folder)
            p = os.path.join(folder, "vid-ai.md")
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write("<!-- 调性体检：ok -->\n# %s\n\n正文\n" % TITLE)
            with mock.patch.object(AR, "ROOT", d):
                t = AR.title_of({"case_id": "vid-ai", "platform": "51cto",
                                 "title": ""})
            self.assertEqual(t, TITLE)
        finally:
            import shutil
            shutil.rmtree(d)


# --------------------------------------------------------------- 长尾发布接入
class TestLongtailReadback(unittest.TestCase):
    def test_51cto走HTTP读待审退出码8(self):
        j = {"ok": False, "state": "auditing", "detail": "待审核=1",
             "remote_id": "", "url": ""}
        with mock.patch("cto_http_read.judge", return_value=j), \
             mock.patch.object(LP, "_post_row", return_value={}):
            v = LP.readback("51cto", "vid-ai", TITLE)
        self.assertTrue(v["async_settle"])
        self.assertIsNone(v["url"] or None)

    def test_main_把待审当退出码8(self):
        md = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False,
                                         encoding="utf-8", newline="\n")
        try:
            md.write("# %s\n\n%s\n" % (TITLE, "正文内容" * 600))
            md.close()
            v = {"ok": False, "state": "auditing", "detail": "待审核=1",
                 "async_settle": True, "url": "", "remote_id": ""}
            conn = sqlite3.connect(":memory:")
            conn.row_factory = sqlite3.Row
            conn.execute("CREATE TABLE cases (id TEXT PRIMARY KEY, type TEXT, "
                         "status TEXT, updated_at TEXT, created_at TEXT)")
            conn.execute(
                "CREATE TABLE platform_posts (case_id TEXT, platform TEXT, state TEXT, "
                "title TEXT, remote_id TEXT, url TEXT, published_at TEXT, note TEXT, "
                "updated_at TEXT, draft_id TEXT)")
            conn.commit()
            try:
                with mock.patch.object(LP, "port_alive", return_value=True), \
                     mock.patch.object(LP, "_post_row", return_value={}), \
                     mock.patch.object(LP.subprocess, "call", return_value=0), \
                     mock.patch.object(LP, "readback", return_value=v), \
                     mock.patch.object(db, "get_conn", return_value=conn), \
                     mock.patch.object(db, "close_conn", side_effect=lambda: None):
                    self.assertEqual(LP.main(["--case", "vid-ai",
                                              "--platform", "51cto",
                                              "--file", md.name, "--yes"]), 8)
                row = dict(conn.execute("SELECT * FROM platform_posts").fetchone())
                self.assertEqual(row["state"], "auditing")
                self.assertIsNone(row["published_at"])
            finally:
                conn.close()
        finally:
            os.unlink(md.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
