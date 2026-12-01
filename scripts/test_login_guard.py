#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""login_guard.py 的单测（**不起浏览器、不联网**）。

钉死的是 2026-12-01 那三条教训的**判据本身**：
  ① 无头假象 —— `visible is False` 必须与 `visible is None`（判据不足）分开
  ② HttpOnly —— cookie 只能从 `Network.getAllCookies` 拿，摘要里绝不能带值
  ③ 存在 ≠ 有效 —— cookie 在但 nav 回 -101 必须判 EXPIRED，不是 OK
外加退出码语义（3 未登录 / 4 端口不通 / 5 无窗口）不能混淆。

跑法：
    python -m unittest scripts.test_login_guard
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import login_guard as G  # noqa: E402


class _FakeCDP(object):
    """够 check()/repair() 用的最小替身。"""

    def __init__(self, cookies=(), pages=None):
        self.cookies = list(cookies)
        self.pages = pages if pages is not None else []
        self.deleted = []
        self.new_targets = []
        self.connected = []
        self.brought = False
        self.ws = None
        self.bws = None

    def list_targets(self):
        return self.pages

    def new_target(self, url):
        self.new_targets.append(url)
        return {"id": "NEW1"}

    def connect_target(self, tid):
        self.connected.append(tid)
        return True

    def send(self, method, params=None):
        if method == "Network.getAllCookies":
            return {"result": {"cookies": self.cookies}}
        if method == "Network.deleteCookies":
            self.deleted.append(((params or {}).get("name"),
                                 (params or {}).get("domain")))
            return {"result": {}}
        if method == "Page.bringToFront":
            self.brought = True
        return {"result": {}}

    def close_target(self, tid):
        pass


def _cookie(name, value="x" * 20, domain=".bilibili.com", http_only=True,
            expires=None):
    return {"name": name, "value": value, "domain": domain,
            "httpOnly": http_only, "expires": expires}


class TestRegistry(unittest.TestCase):
    def test_bili2_port_points_to_its_own_profile(self):
        # ⚠ 二号和一号必须**不同 profile**，共用会互相顶掉登录态。
        s = G.spec_of(9224)
        self.assertIn("chrome-bili2-profile", s["profile"])
        self.assertIn("chrome-debug-profile", G.spec_of(9223)["profile"])
        self.assertNotEqual(G.spec_of(9224)["profile"], G.spec_of(9223)["profile"])

    def test_env_vars_are_expanded(self):
        for port in G.ACCOUNTS:
            self.assertNotIn("%", G.spec_of(port)["profile"],
                             "端口 %d 的 profile 没展开" % port)

    def test_unknown_port_refuses_instead_of_guessing(self):
        # 猜一个 profile 去看登录态 = 拿错账号 = 结论全错。
        with self.assertRaises(SystemExit):
            G.spec_of(9999)


class TestPickCookies(unittest.TestCase):
    def test_filters_by_domain_and_name(self):
        cks = [
            _cookie("SESSDATA"),
            _cookie("SESSDATA", domain=".biligame.com"),
            _cookie("buvid3"),
            _cookie("SESSDATA", domain=".example.com"),
        ]
        got = G.pick_cookies(cks, G.BILI_DOMAINS, G.BILI_LOGIN_NAMES)
        self.assertEqual(sorted(got), ["SESSDATA"])
        # 取到的是 bilibili 域里值最长的那条
        self.assertEqual(got["SESSDATA"]["domain"], ".bilibili.com")

    def test_longest_value_wins(self):
        cks = [_cookie("SESSDATA", value="short"),
               _cookie("SESSDATA", value="a-much-longer-value")]
        got = G.pick_cookies(cks, G.BILI_DOMAINS, ("SESSDATA",))
        self.assertEqual(got["SESSDATA"]["value"], "a-much-longer-value")

    def test_name_filter_alone(self):
        got = G.pick_cookies([_cookie("SESSDATA"), _cookie("buvid3")],
                             None, ("SESSDATA",))
        self.assertEqual(list(got), ["SESSDATA"])

    def test_brief_never_leaks_values(self):
        # ⚠ 摘要会进日志；cookie 值等于密码，一个字符都不许出现。
        brief = G.cookie_brief({"SESSDATA": _cookie("SESSDATA", "SECRET123")})
        self.assertNotIn("value", brief["SESSDATA"])
        self.assertNotIn("SECRET123", repr(brief))
        self.assertEqual(brief["SESSDATA"]["len"], len("SECRET123"))
        self.assertTrue(brief["SESSDATA"]["httpOnly"])


class TestLoginEstimate(unittest.TestCase):
    def test_expires_minus_ttl_is_login_time(self):
        # SESSDATA 是 6 个月期：expires - TTL 才是「上次登录」的大致时间。
        import time
        expires = 1700000000 + G.BILI_TTL
        want = time.strftime("%Y-%m-%d %H:%M", time.localtime(1700000000))
        self.assertEqual(G.estimate_login_at(expires), want)

    def test_session_cookie_has_no_estimate(self):
        for v in (None, 0, -1, "x"):
            self.assertIsNone(G.estimate_login_at(v))


class TestWindowState(unittest.TestCase):
    """判据 1：无头假象。"""

    def _rows(self, handle, profile=r"C:\Users\DELL\chrome-bili2-profile"):
        return [{"pid": 100, "handle": 0, "cmd": "chrome.exe --type=renderer"},
                {"pid": 200, "handle": handle,
                 "cmd": 'chrome.exe --user-data-dir=%s --remote-debugging-port=9224'
                        % profile}]

    def test_zero_handle_means_headless(self):
        # 进程在、CDP 通、但 MainWindowHandle 全 0 ⇒ 屏幕上没有窗口可扫。
        res = G.window_state(r"C:\Users\DELL\chrome-bili2-profile",
                             rows=self._rows(0))
        self.assertFalse(res["visible"])
        self.assertIn("无头", res["reason"])

    def test_visible_window(self):
        res = G.window_state(r"C:\Users\DELL\chrome-bili2-profile",
                             rows=self._rows(41234))
        self.assertTrue(res["visible"])
        self.assertEqual(res["window_pids"], [200])

    def test_unknown_profile_is_not_a_verdict(self):
        # ⚠ 没找到进程 ≠ 无头。把 None 当 False 会让人白扫一次码。
        res = G.window_state(r"C:\Users\DELL\chrome-other-profile",
                             rows=self._rows(0))
        self.assertIsNone(res["visible"])

    def test_no_process_list_is_unknown(self):
        # rows=None 表示「去问系统」；这里把系统查询本身打桩成失败。
        orig = G._ps_rows
        G._ps_rows = lambda: None
        try:
            self.assertIsNone(G.window_state(r"C:\p")["visible"])
        finally:
            G._ps_rows = orig

    def test_short_path_does_not_match_program_files(self):
        # ⚠ 单测抓到的真 bug：`C:\p` 曾命中 `C:\Program Files\...`，
        #    于是「拿错 profile」也会报「窗口可见」。
        rows = [{"pid": 1, "handle": 4321,
                 "cmd": r"chrome.exe --user-data-dir=C:\Program Files\Chrome\p"}]
        self.assertIsNone(G.window_state(r"C:\p", rows=rows)["visible"])

    def test_path_must_end_at_boundary(self):
        rows = [{"pid": 1, "handle": 4321,
                 "cmd": r'chrome.exe --user-data-dir="C:\Users\DELL\chrome-bili2-profile"'}]
        self.assertTrue(G.window_state(
            r"C:\Users\DELL\chrome-bili2-profile", rows=rows)["visible"])

    def test_forward_and_back_slashes_both_match(self):
        rows = [{"pid": 7, "handle": 99,
                 "cmd": "chrome.exe --user-data-dir=C:/Users/DELL/chrome-bili2-profile"}]
        res = G.window_state(r"C:\Users\DELL\chrome-bili2-profile", rows=rows)
        self.assertTrue(res["visible"])


class TestCheck(unittest.TestCase):
    """判据 2 + 3 的组合，以及三态不能混。"""

    def setUp(self):
        self._orig = (G.port_alive, G.connect, G.window_state, G.bili_nav)

    def tearDown(self):
        G.port_alive, G.connect, G.window_state, G.bili_nav = self._orig

    def _patch(self, cookies, nav=None, alive=True, win=True):
        G.port_alive = lambda port, timeout=2: alive
        G.window_state = lambda profile, rows=None: {
            "visible": win, "pids": [], "window_pids": [], "reason": "test"}
        G.connect = lambda port: _FakeCDP(
            cookies, pages=[{"type": "page", "id": "T1",
                             "url": "https://member.bilibili.com/platform/home"}]
            if alive else [])
        if nav is not None:
            G.bili_nav = lambda cks: nav

    def test_nav_ok_is_the_only_ok(self):
        self._patch([_cookie("SESSDATA")],
                    {"code": 0, "data": {"isLogin": True, "uname": "国会图书馆",
                                         "mid": 409825959}})
        res = G.check(9224, deep=True)
        self.assertEqual(res["state"], "OK")
        self.assertEqual(res["nav"]["code"], 0)
        self.assertIn("国会图书馆", res["reason"])

    def test_cookie_present_but_nav_minus_101_is_expired(self):
        # ⚠ 这是本文件存在的核心理由：cookie 在、expires 还很远，服务端不认。
        self._patch([_cookie("SESSDATA", expires=1900000000)],
                    {"code": -101, "message": "账号未登录"})
        res = G.check(9224, deep=True)
        self.assertEqual(res["state"], "EXPIRED")
        self.assertIn("-101", res["reason"])

    def test_no_sessdata_is_no_cookie(self):
        self._patch([_cookie("buvid3")], {"code": 0, "data": {"isLogin": True}})
        res = G.check(9224, deep=True)
        self.assertEqual(res["state"], "NO_COOKIE")

    def test_headless_short_circuits_before_any_io(self):
        # 无窗口时连 cookie 都不用查 —— 反正人没法扫码。
        self._patch([_cookie("SESSDATA")], {"code": 0}, win=False)
        called = []
        G.connect = lambda port: called.append(1)
        res = G.check(9224, deep=True)
        self.assertEqual(res["state"], "NO_WINDOW")
        self.assertEqual(called, [], "无窗口还去连了 CDP")

    def test_dead_port_is_no_cdp(self):
        self._patch([], alive=False)
        res = G.check(9224, deep=True)
        self.assertEqual(res["state"], "NO_CDP")

    def test_shallow_skips_nav(self):
        self._patch([_cookie("SESSDATA")],
                    {"code": -101, "message": "x"})
        res = G.check(9224, deep=False, with_window=False)
        self.assertNotEqual(res["state"], "OK")
        self.assertNotEqual(res["state"], "EXPIRED")


class TestRepair(unittest.TestCase):
    def test_clears_four_domains_times_six_names(self):
        cdp = _FakeCDP([])
        n, fails = G.clear_login_cookies(cdp, G.spec_of(9224))
        self.assertEqual(n, len(G.BILI_DOMAINS) * len(G.BILI_LOGIN_NAMES))
        self.assertEqual(fails, [])
        # 四个域都得清：只清 .bilibili.com 会留下 .biligame.com 的残留
        domains = set(d for _, d in cdp.deleted)
        self.assertEqual(domains, set(G.BILI_DOMAINS))

    def test_refuses_when_window_missing(self):
        import contextlib
        import io
        orig = G.window_state
        G.window_state = lambda profile, rows=None: {
            "visible": False, "pids": [], "window_pids": [],
            "reason": "无头"}
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = G.repair(9224, go=True)
        finally:
            G.window_state = orig
        self.assertEqual(rc, 5)


class TestExitCodes(unittest.TestCase):
    def test_codes_are_distinct_where_it_matters(self):
        self.assertEqual(G.RC["OK"], 0)
        self.assertEqual(G.RC["EXPIRED"], G.RC["NO_COOKIE"])
        # ⚠ 无窗口必须与「未登录」不同：修法完全不同
        self.assertNotEqual(G.RC["NO_WINDOW"], G.RC["EXPIRED"])
        self.assertNotEqual(G.RC["NO_CDP"], G.RC["EXPIRED"])


class TestCli(unittest.TestCase):
    def test_every_subcommand_accepts_port(self):
        ap = G.build_parser()
        for action in ("check", "window", "repair", "wait", "preflight"):
            # 重复加 --port 会让 argparse 直接抛 ArgumentError
            a = ap.parse_args([action, "--port", "9224"])
            self.assertEqual(a.port, 9224)
            self.assertEqual(a.action, action)

    def test_default_port_is_the_three_platform_one(self):
        self.assertEqual(G.build_parser().parse_args(["check"]).port, 9223)


if __name__ == "__main__":
    unittest.main()
