#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CDP 抓上下文的「宽限早退」回归锁（2026-12-19 发布提速第二轮）。

背景：`CDP.eval(refresh_context=True)` 每次都重抓执行上下文，而
`_enable_and_grab_context` 在收不到 `executionContextCreated` 事件时会**等满
6s 超时**。实测（`perf/publish/probe_wechat_fetch.py`）公众号只读对账 12 次
分页 = 73.3s 纯空等，XHR 本身只要 0.6s/次。

钉死五件事：
1. 已有 context + 没有新事件 ⇒ 宽限后沿用旧 context（早退，不等满）；
2. 收到 `executionContextsCleared` ⇒ 旧 context 已死，**不许**早退；
3. 收到新的 default context ⇒ 用新的；
4. 首次抓取（还没有 context）与 `full=True` ⇒ 仍等满（行为不变）；
5. `CASE_LIB_CTX_GRACE=0` ⇒ 关闭早退，等价旧实现（A/B 与回滚开关）。
"""
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cdp_core                                                 # noqa: E402


class FakeWS(object):
    def __init__(self, frames):
        self.frames = list(frames)
        self.sock = None
        self.sent = []

    def recv_text(self):
        return self.frames.pop(0)

    def send_text(self, text):
        self.sent.append(text)


def make(frames=(), known=None, main_id="MAIN"):
    c = object.__new__(cdp_core.CDP)
    c._main_context = known
    c._id = 0
    c.ws = FakeWS(frames)
    c._ws_readable = lambda timeout=0.3: bool(c.ws.frames)
    c.send = lambda method, params=None: {"id": 1, "result": {}}
    c._fire = lambda method, params=None: c.ws.sent.append(method) or 1
    c._main_frame_id = lambda: main_id
    return c


def ctx_created(cid, is_default=True, frame="MAIN"):
    """CDP 真实形状：`params.context.{id,auxData}`（旧代码读 params.id 恒为 None）。"""
    return json.dumps({"method": "Runtime.executionContextCreated",
                       "params": {"context": {
                           "id": cid,
                           "auxData": {"isDefault": is_default,
                                       "frameId": frame}}}})


CLEARED = json.dumps({"method": "Runtime.executionContextsCleared"})


class TestCtxGrace(unittest.TestCase):
    def test_已有context无事件则早退(self):
        c = make([], known=7)
        t0 = time.time()
        got = c._enable_and_grab_context(timeout=3.0)
        dt = time.time() - t0
        self.assertEqual(got, 7)
        self.assertLess(dt, 1.5, "没有早退：等了 %.2fs" % dt)

    def test_cleared不许早退(self):
        c = make([CLEARED], known=7)
        t0 = time.time()
        got = c._enable_and_grab_context(timeout=1.0)
        dt = time.time() - t0
        self.assertIsNone(got, "上下文已清空却把旧 id 拿回来了")
        self.assertGreaterEqual(dt, 0.9)

    def test_新事件用新id(self):
        c = make([ctx_created(42)], known=7)
        got = c._enable_and_grab_context(timeout=3.0)
        self.assertEqual(got, 42)

    def test_非default上下文不算(self):
        c = make([ctx_created(99, is_default=False)], known=7)
        got = c._enable_and_grab_context(timeout=3.0)
        self.assertEqual(got, 7)          # 没有 default 新事件 ⇒ 沿用旧的

    def test_读params_context新形状(self):
        """旧代码读 `params.id` / `params.auxData` ⇒ 恒 None ⇒ 每次 eval 都重抓。"""
        c = make([ctx_created(42)], known=None)
        got = c._enable_and_grab_context(timeout=3.0)
        self.assertEqual(got, 42)

    def test_兼容旧形状(self):
        old = json.dumps({"method": "Runtime.executionContextCreated",
                          "params": {"id": 8,
                                     "auxData": {"isDefault": True,
                                                 "frameId": "MAIN"}}})
        c = make([old], known=None)
        self.assertEqual(c._enable_and_grab_context(timeout=3.0), 8)

    def test_iframe默认上下文不许当主帧(self):
        """`isDefault` 对每个 frame 都为 true，拿 iframe 的会 eval 错帧。"""
        c = make([ctx_created(77, frame="IFRAME-1")], known=7)
        got = c._enable_and_grab_context(timeout=3.0)
        self.assertEqual(got, 7)          # 没抓到主帧 ⇒ 沿用旧 context

    def test_拿不到主帧id就不猜(self):
        c = make([ctx_created(42)], known=None, main_id=None)
        got = c._enable_and_grab_context(timeout=1.0)
        self.assertIsNone(got, "主帧 id 未知却返回了 context（会 eval 错帧）")

    def test_首次抓取仍等满(self):
        c = make([], known=None)
        t0 = time.time()
        got = c._enable_and_grab_context(timeout=1.0)
        dt = time.time() - t0
        self.assertIsNone(got)
        self.assertGreaterEqual(dt, 0.9, "首次抓取被早退了")

    def test_full仍等满(self):
        c = make([], known=7)
        t0 = time.time()
        got = c._enable_and_grab_context(timeout=1.0, full=True)
        dt = time.time() - t0
        self.assertIsNone(got)
        self.assertGreaterEqual(dt, 0.9)

    def test_逃生开关关闭早退(self):
        c = make([], known=7)
        with mock.patch.dict(os.environ, {"CASE_LIB_CTX_GRACE": "0"}):
            t0 = time.time()
            got = c._enable_and_grab_context(timeout=1.0)
            dt = time.time() - t0
        self.assertIsNone(got)
        self.assertGreaterEqual(dt, 0.9, "CASE_LIB_CTX_GRACE=0 没退回旧行为")

    def test_默认宽限值(self):
        c = make([], known=7)
        self.assertAlmostEqual(c._ctx_grace(), cdp_core.CDP.CTX_GRACE)
        with mock.patch.dict(os.environ, {"CASE_LIB_CTX_GRACE": "1.5"}):
            self.assertAlmostEqual(c._ctx_grace(), 1.5)
        with mock.patch.dict(os.environ, {"CASE_LIB_CTX_GRACE": "垃圾"}):
            self.assertAlmostEqual(c._ctx_grace(), cdp_core.CDP.CTX_GRACE)

    def test_必须用fire不吞事件(self):
        """`send()` 的读循环会把响应之前推出来的事件帧吞掉 ⇒ 永远抓不到 context。"""
        c = make([ctx_created(42)], known=None)

        def boom(*a, **kw):
            raise AssertionError("还在用 send() 发 Runtime.enable（会吞事件帧）")

        c.send = boom
        got = c._enable_and_grab_context(timeout=3.0)
        self.assertEqual(got, 42)
        self.assertIn("Runtime.enable", c.ws.sent)


class TestConnectTargetResetsContext(unittest.TestCase):
    def test_换target先清旧context(self):
        """宽限早退靠「已知 context」判断，换 target 时必须先清，否则会拿
        上一个 tab 的 contextId 去 eval 本 tab。"""
        c = object.__new__(cdp_core.CDP)
        c._main_context = 7
        c._id = 0
        c.port = 9222
        c.list_targets = lambda: [{"id": "T1",
                                   "webSocketDebuggerUrl": "ws://x"}]
        seen = {}

        def fake_ws(url):
            seen["url"] = url
            return FakeWS([ctx_created(55)])

        with mock.patch.object(cdp_core, "WS", fake_ws):
            c.send = lambda method, params=None: {"id": 1, "result": {}}
            c._fire = lambda method, params=None: 1
            c._main_frame_id = lambda: "MAIN"
            c._ws_readable = lambda timeout=0.3: True
            ok = c.connect_target("T1")
        self.assertTrue(ok)
        self.assertEqual(c._main_context, 55)      # 用的是新 target 的 context


if __name__ == "__main__":
    unittest.main()
