#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""cdp_core.py 纯协议回归锁（不联网、不连 Chrome、不碰 data）。

WS/CDP 从 wechat_publish.py 搬出前，这部分协议逻辑只能靠真机验证。
这里用假 socket / 假 WS 锁住最容易出错的几处：
  · WS 帧收发：126/127 长度扩展、分片帧、客户端掩码、断连；
  · CDP.send/eval：消息编号递增、事件帧过滤、result 两层解包；
  · new_target / click / close_browser / connect_target 的消息形状；
  · re-export：wp.CDP 必须与 cdp_core.CDP 是同一个类（52 个调用方零改动的依据）。
"""
import json
import os
import socket
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cdp_core as C  # noqa: E402


# ---- 测试替身 --------------------------------------------------------

class FakeSock:
    """只实现 WS 用到的 recv / sendall / close。"""

    def __init__(self, incoming=b""):
        self.incoming = incoming
        self.pos = 0
        self.sent = []
        self.closed = False

    def recv(self, n):
        chunk = self.incoming[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk

    def sendall(self, data):
        self.sent.append(bytes(data))

    def close(self):
        self.closed = True


class FakeWS:
    """只实现 CDP 用到的 send_text / recv_text。"""

    def __init__(self, replies=None):
        self.replies = list(replies or [])
        self.sent = []

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self):
        if not self.replies:
            raise AssertionError("FakeWS recv 队列空了")
        return self.replies.pop(0)


def _frame(payload, opcode=0x1, fin=True):
    """构造服务端 -> 客户端的 WebSocket 帧（服务端帧按协议不掩码）。"""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    n = len(payload)
    b0 = (0x80 if fin else 0) | opcode
    if n < 126:
        head = bytes([b0, n])
    elif n < 65536:
        head = bytes([b0, 126]) + struct.pack(">H", n)
    else:
        head = bytes([b0, 127]) + struct.pack(">Q", n)
    return head + payload


def _exc_reply(msg_id, description):
    """真实形状的 Runtime.evaluate 响应：exceptionDetails 嵌在 result 里。"""
    return json.dumps({
        "id": msg_id,
        "result": {
            "result": {"type": "undefined"},
            "exceptionDetails": {
                "text": "Uncaught",
                "exception": {"description": description},
            },
        },
    })


# ---- WS 帧收发 --------------------------------------------------------

class TestWSFrames(unittest.TestCase):
    def _ws(self, incoming=b""):
        ws = C.WS.__new__(C.WS)      # 跳过 __init__，不建真 socket
        ws.sock = FakeSock(incoming)
        ws._buf = b""
        return ws

    def test_recv_simple_text(self):
        ws = self._ws(_frame('{"id":1,"ok":true}'))
        self.assertEqual(ws.recv_text(), '{"id":1,"ok":true}')

    def test_recv_126_length(self):
        text = "x" * 200              # 200 >= 126 -> 走 2 字节长度扩展
        self.assertEqual(self._ws(_frame(text)).recv_text(), text)

    def test_recv_127_length(self):
        text = "长" * 70000           # > 65535 -> 走 8 字节长度扩展
        self.assertEqual(self._ws(_frame(text)).recv_text(), text)

    def test_recv_fragmented(self):
        raw = _frame("hello", opcode=0x1, fin=False) + _frame(" world", opcode=0x0)
        self.assertEqual(self._ws(raw).recv_text(), "hello world")

    def test_recv_empty_raises_connection_error(self):
        with self.assertRaises(ConnectionError):
            self._ws().recv_text()

    def test_send_text_is_masked_and_decodable(self):
        ws = self._ws()
        ws.send_text("中文 hello")
        raw = ws.sock.sent[0]
        self.assertEqual(raw[0], 0x81)          # FIN + text opcode
        self.assertTrue(raw[1] & 0x80)          # 客户端帧必须掩码
        mask = raw[2:6]
        body = raw[6:]
        decoded = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
        self.assertEqual(decoded.decode("utf-8"), "中文 hello")

    def test_close(self):
        ws = self._ws()
        ws.close()
        self.assertTrue(ws.sock.closed)


# ---- CDP 协议 ---------------------------------------------------------

class TestCDPProtocol(unittest.TestCase):
    def _cdp(self, replies=None):
        cdp = C.CDP.__new__(C.CDP)   # 跳过 __init__，不连 Chrome
        cdp.ws = FakeWS(replies)
        cdp.bws = FakeWS()
        cdp.port = 9222
        cdp._id = 0
        cdp.debug = False
        cdp.tid = "T1"
        cdp._main_context = 7
        return cdp

    def test_send_increments_id_and_filters_events(self):
        replies = [
            json.dumps({"method": "Runtime.consoleAPICalled", "params": {}}),
            json.dumps({"id": 1, "result": {"ok": True}}),
        ]
        cdp = self._cdp(replies)
        self.assertEqual(cdp.send("Runtime.enable"), {"id": 1, "result": {"ok": True}})
        self.assertEqual(json.loads(cdp.ws.sent[0]),
                         {"id": 1, "method": "Runtime.enable", "params": {}})
        cdp.ws.replies.append(json.dumps({"id": 2, "result": {}}))
        cdp.send("Page.enable")
        self.assertEqual(json.loads(cdp.ws.sent[1])["id"], 2)

    def test_send_without_target_raises(self):
        cdp = self._cdp()
        cdp.ws = None
        with self.assertRaises(RuntimeError):
            cdp.send("Runtime.evaluate")

    def test_eval_unwraps_nested_result(self):
        cdp = self._cdp()
        cdp.ws.replies.append(json.dumps(
            {"id": 1, "result": {"result": {"value": 42}}}))
        self.assertEqual(cdp.eval("1+1"), 42)
        msg = json.loads(cdp.ws.sent[0])
        self.assertEqual(msg["method"], "Runtime.evaluate")
        self.assertEqual(msg["params"]["contextId"], 7)
        self.assertTrue(msg["params"]["returnByValue"])

    def test_eval_uses_explicit_context_id(self):
        cdp = self._cdp()
        cdp.ws.replies.append(json.dumps(
            {"id": 1, "result": {"result": {"value": "iframe"}}}))
        self.assertEqual(cdp.eval("document.title", context_id=3), "iframe")
        self.assertEqual(json.loads(cdp.ws.sent[0])["params"]["contextId"], 3)

    def test_eval_raises_on_protocol_error(self):
        cdp = self._cdp()
        cdp.ws.replies.append(json.dumps(
            {"id": 1, "error": {"code": -32601, "message": "nope"}}))
        with self.assertRaises(RuntimeError) as ctx:
            cdp.eval("x")
        self.assertIn("CDP 协议错误", str(ctx.exception))

    def test_eval_raises_on_js_exception_in_result(self):
        """真实 CDP：exceptionDetails 藏在 result 里，不在响应顶层。"""
        # send() 按 id 匹配响应，故每条回复的 id 必须与递增的 _id 对齐
        cdp = self._cdp([_exc_reply(i, "ReferenceError: boom is not defined")
                         for i in range(1, 9)])
        with mock.patch.object(C.time, "sleep"):  # 别为重试等 6 秒
            with self.assertRaises(RuntimeError) as ctx:
                cdp.eval("boom")
        self.assertIn("JS 执行异常", str(ctx.exception))
        self.assertIn("ReferenceError: boom", str(ctx.exception))

    def test_eval_fallback_also_raises_on_js_exception(self):
        """兜底分支（不带 contextId 重试）同样要抓 result 里的异常详情。"""
        empty = [json.dumps({"id": i, "result": {"result": {"type": "undefined"}}})
                 for i in range(1, 7)]
        cdp = self._cdp(empty + [_exc_reply(7, "TypeError: bad")])
        with mock.patch.object(C.time, "sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                cdp.eval("bad")
        self.assertIn("JS 执行异常: TypeError: bad", str(ctx.exception))

    def test_list_targets_delegates_http(self):
        cdp = self._cdp()
        seen = []
        cdp._http = lambda p: seen.append(p) or [{"id": "T1"}]
        self.assertEqual(cdp.list_targets(), [{"id": "T1"}])
        self.assertEqual(seen, ["/json"])

    def test_new_target_shape_and_error(self):
        cdp = self._cdp()
        cdp.list_targets = lambda: []
        cdp.send_browser = lambda m, p=None: {"result": {"targetId": "NEW"}}
        self.assertEqual(cdp.new_target("about:blank"),
                         {"id": "NEW", "targetId": "NEW"})
        cdp.send_browser = lambda m, p=None: {"error": {"message": "denied"}}
        with self.assertRaises(RuntimeError):
            cdp.new_target("about:blank")

    def test_new_target_reuses_exact_url_only(self):
        cdp = self._cdp()
        cdp.list_targets = lambda: [
            {"id": "SAME", "type": "page", "url": "https://cloud.tencent.com/developer/creator/article",
             "webSocketDebuggerUrl": "ws://127.0.0.1:9228/devtools/page/SAME"},
            {"id": "OTHER", "type": "page", "url": "https://cloud.tencent.com/developer/article/write-new/1",
             "webSocketDebuggerUrl": "ws://127.0.0.1:9228/devtools/page/OTHER"},
        ]
        created = []
        cdp.send_browser = lambda m, p=None: created.append(m) or {"result": {"targetId": "NEW"}}
        self.assertEqual(cdp.new_target("https://cloud.tencent.com/developer/creator/article"),
                         {"id": "SAME", "targetId": "SAME"})
        self.assertEqual(created, [])
        # 同站点不同 URL 仍新建，保证列表页 + 编辑页可并存
        self.assertEqual(cdp.new_target("https://cloud.tencent.com/developer/article/write-new/2"),
                         {"id": "NEW", "targetId": "NEW"})
        self.assertEqual(created, ["Target.createTarget"])
        # 显式 reuse=False 强制新建
        self.assertEqual(cdp.new_target("https://cloud.tencent.com/developer/creator/article",
                                        reuse=False), {"id": "NEW", "targetId": "NEW"})

    def test_open_reuses_same_origin_tab_and_navigates(self):
        cdp = self._cdp()
        cdp.list_targets = lambda: [
            {"id": "TC", "type": "page", "url": "https://cloud.tencent.com/developer/creator/article",
             "webSocketDebuggerUrl": "ws://127.0.0.1:9228/devtools/page/TC"},
        ]
        calls = []
        cdp.connect_target = lambda tid: calls.append(("connect", tid)) or True
        cdp.send = lambda m, p=None: calls.append((m, p)) or {}
        cdp.eval = lambda js: "https://cloud.tencent.com/developer/article/2826708"
        self.assertEqual(cdp.open("https://cloud.tencent.com/developer/article/2826708"),
                         {"id": "TC", "targetId": "TC"})
        self.assertEqual(calls[0], ("connect", "TC"))
        cmds = [m for m, _ in calls if isinstance(m, str)]
        self.assertIn("Page.navigate", cmds)
        self.assertNotIn("Target.createTarget", cmds)

    def test_send_browser_uses_browser_ws(self):
        cdp = self._cdp()
        cdp.bws = FakeWS([json.dumps({"id": 1, "result": {"ok": 1}})])
        out = cdp.send_browser("Target.createTarget", {"url": "u"})
        self.assertEqual(out["result"], {"ok": 1})
        self.assertEqual(json.loads(cdp.bws.sent[0])["method"], "Target.createTarget")

    def test_click_dispatches_two_mouse_events(self):
        cdp = self._cdp()
        calls = []
        cdp.send = lambda m, p=None: calls.append((m, p))
        self.assertTrue(cdp.click(10, 20))
        self.assertEqual([m for m, _ in calls], ["Input.dispatchMouseEvent"] * 2)
        self.assertEqual([p["type"] for _, p in calls],
                         ["mousePressed", "mouseReleased"])
        self.assertEqual(calls[0][1]["x"], 10)

    def test_close_browser_uses_fixed_id(self):
        cdp = self._cdp()
        cdp.bws = FakeWS()
        cdp.close_browser()
        msg = json.loads(cdp.bws.sent[0])
        self.assertEqual(msg["method"], "Browser.close")
        self.assertEqual(msg["id"], 9999)

    def test_connect_target_sets_tid_and_context(self):
        cdp = self._cdp()
        cdp.list_targets = lambda: [{"id": "T1", "webSocketDebuggerUrl": "ws://x/y"}]
        made = []

        def fake_ws(url):
            made.append(url)
            return FakeWS()

        old_ws = C.WS
        C.WS = fake_ws
        cdp._enable_and_grab_context = lambda: 99
        try:
            self.assertTrue(cdp.connect_target("T1"))
        finally:
            C.WS = old_ws
        self.assertEqual(cdp.tid, "T1")
        self.assertEqual(cdp._main_context, 99)
        self.assertEqual(made, ["ws://x/y"])


# ---- re-export 兼容性（52 个调用方零改动的依据）------------------------

class TestReExport(unittest.TestCase):
    def test_wechat_publish_reexports_same_classes(self):
        import wechat_publish as wp
        self.assertIs(wp.CDP, C.CDP)
        self.assertIs(wp.WS, C.WS)
        self.assertEqual(wp.CDP.__module__, "cdp_core")


# ---- _CDP.open 标签页复用（2026-12-31「不要不停打开新的 tab 页」）------

class TestCDPOpenReuse(unittest.TestCase):
    """锁住 _CDP.open 的同 origin 复用：纯 mock，不连 Chrome。"""

    def _cdp(self, targets):
        import juejin_publish as J
        cdp = J._CDP.__new__(J._CDP)
        cdp.port = 9228
        cdp._id = 0
        cdp.ws = None
        cdp.tid = None
        cdp.bws = mock.Mock()
        cdp._http = mock.Mock(return_value=list(targets))
        cdp.send_browser = mock.Mock(return_value={"result": {"targetId": "NEW"}})
        return cdp, J

    @staticmethod
    def _target(tid, url):
        return {"id": tid, "type": "page", "url": url,
                "webSocketDebuggerUrl": "ws://127.0.0.1:9228/devtools/page/" + tid}

    def _allow_create(self, cdp, url):
        def create(method, params=None):
            cdp._http.return_value.append(self._target("NEW", url))
            return {"result": {"targetId": "NEW"}}
        cdp.send_browser.side_effect = create

    def test_same_origin_reuses_one_tab_and_navigates(self):
        cdp, J = self._cdp([self._target("TC",
            "https://cloud.tencent.com/developer/creator/article")])
        with mock.patch.object(J, "_WS") as ws_cls:
            ws = ws_cls.return_value
            ws.send_text.side_effect = lambda text: None
            ws.recv_text.side_effect = [json.dumps(r) for r in [
                {"id": 1, "result": {}},
                {"id": 2, "result": {}},
                {"id": 3, "result": {"result": {"value":
                    "https://cloud.tencent.com/developer/article/2826708"}}},
            ]]
            self.assertEqual(cdp.open("https://cloud.tencent.com/developer/article/2826708"),
                             "TC")
            self.assertEqual(cdp.tid, "TC")
            cdp.send_browser.assert_not_called()
            sent = [json.loads(c[0][0]) for c in ws.send_text.call_args_list]
            self.assertEqual([m["method"] for m in sent],
                             ["Page.enable", "Page.navigate", "Runtime.evaluate"])

    def test_exact_url_reuses_without_navigation(self):
        url = "https://cloud.tencent.com/developer/creator/article"
        cdp, J = self._cdp([self._target("TC", url)])
        with mock.patch.object(J, "_WS") as ws_cls:
            self.assertEqual(cdp.open(url), "TC")
            ws_cls.return_value.send_text.assert_not_called()
            cdp.send_browser.assert_not_called()

    def test_different_origin_does_not_hijack_tab(self):
        url = "https://mp.csdn.net/mp_blog/manage/article"
        cdp, J = self._cdp([self._target("TC",
            "https://cloud.tencent.com/developer/creator/article")])
        self._allow_create(cdp, url)
        with mock.patch.object(J, "_WS"):
            self.assertEqual(cdp.open(url), "NEW")
            cdp.send_browser.assert_called_once_with("Target.createTarget", {"url": url})

    def test_reuse_false_forces_new_tab(self):
        url = "https://cloud.tencent.com/developer/creator/article"
        cdp, J = self._cdp([self._target("TC", url)])
        self._allow_create(cdp, url)
        with mock.patch.object(J, "_WS"):
            self.assertEqual(cdp.open(url, reuse=False), "NEW")
            cdp.send_browser.assert_called_once()


# ---- tc_manage.py 不抢端口（2026-12-31「别让它再抢端口」）------

class TestTCManageNoPortGrab(unittest.TestCase):
    """锁住 tc_manage 只连常驻 9228：不冷启、不 remove_lock；finally 先关 tab 再关 WS。"""

    def test_main_refuses_when_port_down(self):
        import tc_manage as T
        with mock.patch.object(T, "port_up", return_value=False), \
             mock.patch.object(T, "_CDP") as cdp_cls, \
             mock.patch.object(sys, "argv", ["tc_manage.py", "status"]):
            with self.assertRaises(SystemExit) as cm:
                T.main()
            self.assertIn("9228", str(cm.exception))
            self.assertIn("_launch_cdp.py", str(cm.exception))
            cdp_cls.assert_not_called()

    def test_main_closes_tab_then_ws(self):
        import tc_manage as T
        cdp = mock.Mock()
        cdp.open.return_value = "TAB1"
        order = []
        cdp.send_browser.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(T, "port_up", return_value=True), \
             mock.patch.object(T, "_CDP", return_value=cdp) as cdp_cls, \
             mock.patch.object(T.W, "wait_js", return_value=(True, "ok")), \
             mock.patch.object(T, "cmd_status", return_value=0) as fn, \
             mock.patch.object(sys, "argv", ["tc_manage.py", "status"]):
            self.assertEqual(T.main(), 0)
        cdp_cls.assert_called_once_with(9228)
        cdp.open.assert_called_once_with(T.LIST_URL)
        cdp.send_browser.assert_called_once_with("Target.closeTarget",
                                                 {"targetId": "TAB1"})
        cdp.close.assert_called_once_with()
        self.assertEqual(order, ["closeTarget", "closeWS"])
        fn.assert_called_once()


# ---- csdn_list_drafts.py 不抢端口（2026-12-31「也查下有没有端口冲突」）------

class TestCSDNListDraftsPortGuard(unittest.TestCase):
    """锁住 CSDN 列表脚本：端口占用即拒绝，绝不 remove_lock + 冷启抢端口。"""

    def test_port_in_use_detects_listener(self):
        import csdn_list_drafts as D
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        try:
            self.assertTrue(D.port_in_use(port))
        finally:
            s.close()
        self.assertFalse(D.port_in_use(port))

    def test_foreign_port_refused(self):
        import csdn_list_drafts as D
        with mock.patch.object(D, "PORT", 9228), \
             mock.patch.object(D.L, "wait_cdp") as wait, \
             mock.patch.object(D.L, "remove_lock") as rm, \
             mock.patch.object(D.subprocess, "Popen") as popen:
            with self.assertRaises(SystemExit):
                D.list_status()
            wait.assert_not_called()
            rm.assert_not_called()
            popen.assert_not_called()

    def test_port_occupied_without_cdp_refused(self):
        import csdn_list_drafts as D
        with mock.patch.object(D, "PORT", 9226), \
             mock.patch.object(D.L, "clear_proxy"), \
             mock.patch.object(D.L, "wait_cdp", return_value=False), \
             mock.patch.object(D, "port_in_use", return_value=True), \
             mock.patch.object(D.L, "remove_lock") as rm, \
             mock.patch.object(D.subprocess, "Popen") as popen:
            with self.assertRaises(SystemExit) as cm:
                D.list_status()
            self.assertIn("9226", str(cm.exception))
            rm.assert_not_called()
            popen.assert_not_called()


# ---- 查询/运维脚本 finally 顺序：先关 tab 再关 WS（2026-12-31）------

class TestFinallyCloseTabThenWS(unittest.TestCase):
    """锁住四支活跃脚本：finally 先 Target.closeTarget，再关 WebSocket。"""

    def test_aliyun_retitle(self):
        import aliyun_retitle as M
        cdp = mock.Mock()
        cdp.open.return_value = "TAB1"
        order = []
        cdp.send_browser.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(M.F, "_connect", return_value=(None, cdp)), \
             mock.patch.object(M.time, "sleep", side_effect=RuntimeError("stop")), \
             mock.patch.object(sys, "argv", ["aliyun_retitle.py", "--aid", "1",
                                             "--title", "X", "--dry"]):
            with self.assertRaises(RuntimeError):
                M.main()
        cdp.send_browser.assert_called_once_with("Target.closeTarget",
                                                 {"targetId": "TAB1"})
        self.assertEqual(order, ["closeTarget", "closeWS"])

    def test_aliyun_set_abstract(self):
        import aliyun_set_abstract as M
        cdp = mock.Mock()
        cdp.open.return_value = "TAB1"
        order = []
        cdp.send_browser.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(M.F, "_connect", return_value=(None, cdp)), \
             mock.patch.object(M.time, "sleep", side_effect=RuntimeError("stop")), \
             mock.patch.object(sys, "argv", ["aliyun_set_abstract.py", "--aid", "1",
                                             "--abstract", "摘要", "--dry"]):
            with self.assertRaises(RuntimeError):
                M.main()
        cdp.send_browser.assert_called_once_with("Target.closeTarget",
                                                 {"targetId": "TAB1"})
        self.assertEqual(order, ["closeTarget", "closeWS"])

    def test_tc_ledger_reconcile(self):
        import tc_ledger_reconcile as M
        cdp = mock.Mock()
        cdp.open.return_value = "TAB1"
        order = []
        cdp.send_browser.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.bws.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(M.Y, "_connect", return_value=(None, cdp)), \
             mock.patch.object(M.time, "sleep", side_effect=RuntimeError("stop")), \
             mock.patch.object(sys, "argv", ["tc_ledger_reconcile.py"]):
            with self.assertRaises(RuntimeError):
                M.main()
        cdp.send_browser.assert_called_once_with("Target.closeTarget",
                                                 {"targetId": "TAB1"})
        self.assertEqual(order, ["closeTarget", "closeWS"])

    def test_probe_aliyun_render(self):
        import probe_aliyun_render as M
        cdp = mock.Mock()
        cdp.open.return_value = "TAB1"
        order = []
        cdp.send_browser.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(M, "_CDP", return_value=cdp), \
             mock.patch.object(M.io, "open", mock.mock_open(read_data="md")), \
             mock.patch.object(M.time, "sleep", side_effect=RuntimeError("stop")), \
             mock.patch.object(sys, "argv", ["probe_aliyun_render.py"]):
            with self.assertRaises(RuntimeError):
                M.main()
        cdp.send_browser.assert_called_once_with("Target.closeTarget",
                                                 {"targetId": "TAB1"})
        self.assertEqual(order, ["closeTarget", "closeWS"])


# ---- close_tab 单一源 + 发布链/自起 Chrome finally 顺序（2026-12-31）------

class TestCloseTabHelper(unittest.TestCase):
    """close_tab 兼容两套 CDP 客户端；发布链 finally 先关 tab 再关 WS。"""

    def test_cdp_core_uses_close_target(self):
        import cdp_core as C
        cdp = mock.Mock(spec=["tid", "close_target"])
        cdp.tid = "TAB1"
        self.assertTrue(C.close_tab(cdp))
        cdp.close_target.assert_called_once_with("TAB1")

    def test_juejin_cdp_uses_send_browser(self):
        import cdp_core as C
        cdp = mock.Mock()
        del cdp.close_target
        cdp.tid = "TAB1"
        self.assertTrue(C.close_tab(cdp))
        cdp.send_browser.assert_called_once_with(
            "Target.closeTarget", {"targetId": "TAB1"})

    def test_no_tid_is_noop(self):
        import cdp_core as C
        cdp = mock.Mock()
        cdp.tid = None
        self.assertFalse(C.close_tab(cdp))
        cdp.send_browser.assert_not_called()

    def test_bilibili_cmd_settle_order(self):
        import bilibili_publish as M
        cdp = mock.Mock()
        cdp.tid = "TAB1"
        order = []
        cdp.close_target.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(M.wp, "CDP", return_value=cdp), \
             mock.patch.object(M, "_api_tab", return_value="TAB1"), \
             mock.patch.object(M, "settle_published",
                               side_effect=RuntimeError("stop")), \
             mock.patch.object(sys, "argv", ["bilibili_publish.py", "settle",
                                             "--aid", "1"]):
            with self.assertRaises(RuntimeError):
                M.cmd_settle(mock.Mock(aid="1", title=""))
        cdp.close_target.assert_called_once_with("TAB1")
        self.assertEqual(order, ["closeTarget", "closeWS"])

    def test_yun_cdp_cmd_cookies_order(self):
        import yun_cdp as M
        cdp = mock.Mock()
        del cdp.close_target          # _CDP 只有 send_browser，没有 close_target
        cdp.tid = "TAB1"
        order = []
        cdp.send_browser.side_effect = lambda *a, **k: order.append("closeTarget")
        cdp.bws.close.side_effect = lambda *a, **k: order.append("closeWS")
        with mock.patch.object(M, "_CDP", return_value=cdp), \
             mock.patch.object(M, "cookie_names",
                               side_effect=RuntimeError("stop")), \
             mock.patch.object(sys, "argv", ["yun_cdp.py", "cookies"]):
            with self.assertRaises(RuntimeError):
                M.cmd_cookies(mock.Mock())
        cdp.send_browser.assert_called_once_with("Target.closeTarget",
                                                 {"targetId": "TAB1"})
        self.assertEqual(order, ["closeTarget", "closeWS"])


if __name__ == "__main__":
    unittest.main()
