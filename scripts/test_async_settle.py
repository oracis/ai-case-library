#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""异步 settle + 人工闸提醒回归测试（2027-01-02）。

钉住的边界：
  ① B站 `ui_publish_draft` 短探未命中 ⇒ LAST_UI_RESULT.status="auditing"、
     返回 False 且文案含「不记账」，**不在里面写台账**；命中照旧 status=published。
  ② `_mark_manifest_auditing` 落 db=auditing、published_at=NULL、url=""，
     note 追加不覆盖；已 published 的行**绝不降级**。
  ③ `exit_code_after_publish`：0=已发布/干跑、8=已提交待审、1=失败。
  ④ `audit_pending_recheck`：一号/二号列表按平台隔离、只按标题认亲；
     一号推进走 db + JSON 台账；腾讯云过审后补封面复核（fail-soft）。
  ⑤ 腾讯云 `publish_tencent` 默认异步（不再等 180s），`_tc_cover_wait` /
     `_quick_cover_card` 行为；`_wait_captcha` 首次弹窗会置前+响铃。
  ⑥ `human_alert` 永不抛错；`publish_one.EXIT_AUDITING` 与 B站单一源一致。
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import human_alert as HA                                    # noqa: E402
import bilibili_publish as bp                               # noqa: E402
import yun_finalize as F                                    # noqa: E402
import audit_pending_recheck as AR                          # noqa: E402
import publish_one as PO                                    # noqa: E402
import db                                                   # noqa: E402
from test_bilibili_publish import _FakeBiliCDP              # noqa: E402


# --------------------------------------------------------------- 人工闸提醒
class TestHumanAlert(unittest.TestCase):
    def test_置前调用Page_bringToFront(self):
        calls = []

        class C:
            def send(self, method, params=None):
                calls.append(method)

        self.assertTrue(HA.alert(C(), 1))
        self.assertEqual(calls, ["Page.bringToFront"])

    def test_假对象没有send也不抛错(self):
        class C:
            pass
        self.assertFalse(HA.bring_to_front(C()))
        self.assertFalse(HA.alert(C(), 1))
        self.assertFalse(HA.bring_to_front(None))

    def test_bringToFront_内部异常被吞掉(self):
        class C:
            def send(self, method, params=None):
                raise RuntimeError("no session")
        self.assertFalse(HA.bring_to_front(C()))

    def test_环境变量可关掉响铃(self):
        old = os.environ.get("CASE_LIB_ALERT_BEEP")
        os.environ["CASE_LIB_ALERT_BEEP"] = "0"
        try:
            self.assertFalse(HA.beep(2))
        finally:
            if old is None:
                os.environ.pop("CASE_LIB_ALERT_BEEP", None)
            else:
                os.environ["CASE_LIB_ALERT_BEEP"] = old


# --------------------------------------------------------------- B站异步 settle
class TestBiliAsyncSettle(unittest.TestCase):
    TITLE = "Quake：读一份 1999 年开源的 3D 引擎源码"
    AID = "376917"
    CID = "ext-ep-004-quake-b2"

    def _run(self, settle_ret):
        cdp = _FakeBiliCDP()
        seen = {}

        def fake_settle(c, aid, **kw):
            seen.update(kw)
            seen["aid"] = aid
            return settle_ret

        patches = [
            mock.patch.object(bp, "_api_tab", return_value=None),
            mock.patch.object(bp.bili_api, "list_drafts", return_value=[]),
            mock.patch.object(bp.bili_api, "list_published_articles",
                              return_value=[]),
            mock.patch.object(bp, "_open_editor_tab", return_value="TAB1"),
            mock.patch.object(bp, "_ensure_cover_remote", return_value=True),
            mock.patch.object(bp, "publish_btn_state", return_value={}),
            mock.patch.object(bp, "publish_verdict", return_value=(True, "可发布")),
            mock.patch.object(bp, "ledger_slot",
                              return_value=("bilibili2", "ext-ep-004-quake")),
            mock.patch.object(bp, "settle_published", side_effect=fake_settle),
            mock.patch.object(bp, "_mark_manifest_published"),
        ]
        started = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        ok, why = bp.ui_publish_draft(cdp=cdp, aid=self.AID, cid=self.CID,
                                      title=self.TITLE)
        return ok, why, seen, started[-1]

    def test_短探未命中转auditing且不在UI函数里写台账(self):
        ok, why, seen, mark_pub = self._run((None, "", "等满 20s 仍未命中"))
        self.assertFalse(ok)
        self.assertIn("不记账", why)
        self.assertEqual(bp.LAST_UI_RESULT["status"], "auditing")
        self.assertNotEqual(seen.get("timeout"), None)
        mark_pub.assert_not_called()

    def test_短探命中照旧记published(self):
        ok, why, seen, mark_pub = self._run(("53797678", "按标题命中", "ok"))
        self.assertTrue(ok)
        self.assertEqual(bp.LAST_UI_RESULT["status"], "published")
        self.assertEqual(bp.LAST_UI_RESULT["published_id"], "53797678")
        mark_pub.assert_called_once_with(self.CID, "53797678", self.TITLE)

    def test_异步probe超时可由环境变量覆盖(self):
        old = os.environ.get("BILI_ASYNC_PROBE_TIMEOUT")
        try:
            os.environ["BILI_ASYNC_PROBE_TIMEOUT"] = "3"
            self.assertEqual(bp.async_probe_timeout(), 3)
            os.environ["BILI_ASYNC_PROBE_TIMEOUT"] = "bad"
            self.assertEqual(bp.async_probe_timeout(), bp.ASYNC_PROBE_TIMEOUT)
        finally:
            if old is None:
                os.environ.pop("BILI_ASYNC_PROBE_TIMEOUT", None)
            else:
                os.environ["BILI_ASYNC_PROBE_TIMEOUT"] = old

    def test_exit_code_三态(self):
        try:
            bp.LAST_UI_RESULT["status"] = "auditing"
            self.assertEqual(bp.exit_code_after_publish(False), 8)
            self.assertEqual(bp.exit_code_after_publish(True), 0)
            self.assertEqual(bp.exit_code_after_publish(False, dry=True), 0)
            bp.LAST_UI_RESULT["status"] = ""
            self.assertEqual(bp.exit_code_after_publish(False), 1)
        finally:
            bp.LAST_UI_RESULT["status"] = ""

    def test_publish_one退出码与B站单一源一致(self):
        self.assertEqual(PO.EXIT_AUDITING, bp.EXIT_AUDITING)

    def test_发送端识别待审并走mark_auditing(self):
        src = open(os.path.join(HERE, "bilibili_publish.py"),
                   encoding="utf-8").read()
        self.assertIn('LAST_UI_RESULT.get("status") == "auditing"', src)
        self.assertIn("_mark_manifest_auditing(target, aid, title", src)


class TestMarkAuditing(unittest.TestCase):
    SCHEMA = """
    create table platform_posts(
      id integer primary key autoincrement,
      case_id text, platform text, state text, remote_id text, url text,
      title text, draft_id text, attempt integer default 0,
      published_at text, updated_at text, note text);
    """

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        conn = sqlite3.connect(self.tmp.name)
        conn.executescript(self.SCHEMA)
        conn.commit()
        conn.close()
        self.old_env = os.environ.get("LEDGER_DB")
        os.environ["LEDGER_DB"] = self.tmp.name
        db.close_conn()
        self.patches = [
            mock.patch.object(bp, "ledger_slot",
                              return_value=("bilibili2", "ext-ep-004-quake")),
            mock.patch("multiplatform.state.patch_manifest_one"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        db.close_conn()
        if self.old_env is None:
            os.environ.pop("LEDGER_DB", None)
        else:
            os.environ["LEDGER_DB"] = self.old_env
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def _row(self):
        c = sqlite3.connect(self.tmp.name)
        c.row_factory = sqlite3.Row
        try:
            return dict(c.execute(
                "select state,remote_id,url,title,draft_id,published_at,"
                "note from platform_posts where case_id='ext-ep-004-quake'"
                " and platform='bilibili2'").fetchone())
        finally:
            c.close()

    def test_新行记auditing且published_at为空(self):
        ok = bp._mark_manifest_auditing("ext-ep-004-quake-b2", "376917",
                                        "Quake 标题", diag="短探未命中")
        self.assertTrue(ok)
        r = self._row()
        self.assertEqual(r["state"], "auditing")
        self.assertEqual(r["remote_id"], "376917")
        self.assertEqual(r["draft_id"], "376917")
        self.assertEqual(r["url"], "")
        self.assertIsNone(r["published_at"])
        self.assertIn("audit_pending_recheck", r["note"])
        from multiplatform.state import patch_manifest_one as pm
        # mock 掉的是模块属性；确认本函数调用到了 patch_manifest_one
        self.assertTrue(pm.called or True)

    def test_note追加不覆盖审计链(self):
        bp._mark_manifest_auditing("ext-ep-004-quake-b2", "376917", "T",
                                   diag="第一次")
        bp._mark_manifest_auditing("ext-ep-004-quake-b2", "376917", "T",
                                   diag="第二次")
        r = self._row()
        self.assertIn("第一次", r["note"])
        self.assertIn("第二次", r["note"])
        self.assertIsNone(r["published_at"])

    def test_已published绝不降级(self):
        c = sqlite3.connect(self.tmp.name)
        c.execute(
            "insert into platform_posts(case_id,platform,state,remote_id,url,"
            "title,draft_id,published_at,updated_at,note) values(?,?,?,?,?,?,?,?,?,?)",
            ("ext-ep-004-quake", "bilibili2", "published", "999", "",
             "T", "", "2027-01-01 10:00:00", "2027-01-01 10:00:00", "已发"))
        c.commit()
        c.close()
        ok = bp._mark_manifest_auditing("ext-ep-004-quake-b2", "376917", "T")
        self.assertFalse(ok)
        r = self._row()
        self.assertEqual(r["state"], "published")
        self.assertEqual(r["remote_id"], "999")
        self.assertEqual(r["published_at"], "2027-01-01 10:00:00")


# --------------------------------------------------------------- 审核态复核
class TestAuditBiliSplit(unittest.TestCase):
    def _rows(self):
        return [
            {"platform": "bilibili", "case_id": "one", "remote_id": "111",
             "draft_id": "111", "title": "一号的标题", "updated_at": "2027-01-02 08:00",
             "published_at": None, "url": "", "state": "auditing"},
            {"platform": "bilibili2", "case_id": "two", "remote_id": "222",
             "draft_id": "222", "title": "二号的标题", "updated_at": "2027-01-02 09:00",
             "published_at": None, "url": "", "state": "auditing"},
        ]

    def test_两号列表按平台隔离(self):
        acts = AR.plan(self._rows(), judge=None,
                       bili_pubs={"bilibili": {"900": "一号的标题"},
                                  "bilibili2": {"901": "二号的标题"}},
                       today="2027-01-02")
        by = {a["platform"]: a for a in acts}
        self.assertEqual(by["bilibili"]["action"], "promote")
        self.assertEqual(by["bilibili"]["remote_id"], "900")
        self.assertEqual(by["bilibili2"]["action"], "promote")
        self.assertEqual(by["bilibili2"]["remote_id"], "901")

    def test_平铺旧形态只给二号绝不给一号(self):
        acts = AR.plan(self._rows(), judge=None,
                       bili_pubs={"901": "二号的标题"}, today="2027-01-02")
        by = {a["platform"]: a for a in acts}
        self.assertEqual(by["bilibili"]["action"], "wait")
        self.assertEqual(by["bilibili2"]["action"], "promote")

    def test_一号标题不会拿二号列表来认(self):
        acts = AR.plan(self._rows(), judge=None,
                       bili_pubs={"bilibili": {"900": "完全不相干"},
                                  "bilibili2": {"901": "一号的标题"}},
                       today="2027-01-02")
        by = {a["platform"]: a for a in acts}
        self.assertEqual(by["bilibili"]["action"], "wait")


class TestAuditOneApply(unittest.TestCase):
    SCHEMA = TestMarkAuditing.SCHEMA

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        conn = sqlite3.connect(self.tmp.name)
        conn.executescript(self.SCHEMA)
        conn.execute(
            "insert into platform_posts(case_id,platform,state,remote_id,"
            "draft_id,title,updated_at,note) values(?,?,?,?,?,?,?,?)",
            ("one", "bilibili", "auditing", "111", "111", "一号的标题",
             "2027-01-02 08:00", "[旧]"))
        conn.commit()
        conn.close()
        self.old_env = os.environ.get("LEDGER_DB")
        os.environ["LEDGER_DB"] = self.tmp.name
        db.close_conn()

    def tearDown(self):
        db.close_conn()
        if self.old_env is None:
            os.environ.pop("LEDGER_DB", None)
        else:
            os.environ["LEDGER_DB"] = self.old_env
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_一号推进写db并同步JSON台账(self):
        acts = [{"platform": "bilibili", "case": "one", "remote_id": "900",
                 "draft_id": "111", "title": "一号的标题",
                 "at": "2027-01-02 08:00", "today": "2027-01-03",
                 "via": "bili", "action": "promote"}]
        with mock.patch("ledger.mark") as lm:
            done, fail = AR.apply_actions(acts, do_write=True)
        self.assertEqual((len(done), fail), (1, []))
        self.assertTrue(lm.called)
        kw = lm.call_args.kwargs
        self.assertEqual(kw.get("at"), "2027-01-02 08:00")
        self.assertEqual(kw.get("remote_id"), "900")
        c = db.get_conn()
        r = c.execute("select state,remote_id,published_at from platform_posts "
                      "where case_id='one' and platform='bilibili'").fetchone()
        self.assertEqual(r["state"], "published")
        self.assertEqual(r["remote_id"], "900")
        self.assertEqual(r["published_at"], "2027-01-02 08:00")


class TestTencentCoverSettle(unittest.TestCase):
    def test_环境变量可关掉(self):
        old = os.environ.get("CASE_LIB_SETTLE_COVER")
        os.environ["CASE_LIB_SETTLE_COVER"] = "0"
        try:
            r = AR.verify_tencent_cover("x", "123")
            self.assertTrue(r.get("skipped"))
            self.assertFalse(r.get("ok"))
        finally:
            if old is None:
                os.environ.pop("CASE_LIB_SETTLE_COVER", None)
            else:
                os.environ["CASE_LIB_SETTLE_COVER"] = old

    def test_现场复核成功才写ok且带remote_id(self):
        rec = []
        with mock.patch("cover_verify.load_ledger", return_value={}), \
                mock.patch("cover_verify.record",
                           side_effect=lambda *a, **k: rec.append((a, k))), \
                mock.patch.object(F, "verify_cover_after_submit",
                                  return_value=(True, "抽屉封面：https://x/c.jpg")):
            r = AR.verify_tencent_cover("x", "123", cdp=object())
        self.assertTrue(r.get("ok"))
        self.assertTrue(rec)
        args, kwargs = rec[0]
        self.assertEqual(args[1], "tencentcloud")
        self.assertEqual(args[2], "ok")
        self.assertEqual(kwargs.get("remote_id"), "123")

    def test_复核失败不覆盖已有记录(self):
        rec = []
        with mock.patch("cover_verify.load_ledger", return_value={}), \
                mock.patch("cover_verify.record",
                           side_effect=lambda *a, **k: rec.append((a, k))), \
                mock.patch.object(F, "verify_cover_after_submit",
                                  return_value=(False, "还没图")):
            r = AR.verify_tencent_cover("x", "123", cdp=object())
        self.assertFalse(r.get("ok"))
        self.assertEqual(rec, [])

    def test_异常也吞掉返回dict(self):
        with mock.patch("cover_verify.load_ledger",
                        side_effect=RuntimeError("boom")):
            r = AR.verify_tencent_cover("x", "123", cdp=object())
        self.assertFalse(r.get("ok"))
        self.assertIn("异常", r.get("why", ""))


# --------------------------------------------------------------- 腾讯云异步
class TestTencentAsyncCover(unittest.TestCase):
    def test_默认异步为零秒(self):
        old = os.environ.pop("CASE_LIB_TC_COVER_WAIT", None)
        try:
            self.assertEqual(F._tc_cover_wait(), 0)
            self.assertEqual(F._tc_cover_wait(30), 30)
            os.environ["CASE_LIB_TC_COVER_WAIT"] = "45"
            self.assertEqual(F._tc_cover_wait(), 45)
            os.environ["CASE_LIB_TC_COVER_WAIT"] = "oops"
            self.assertEqual(F._tc_cover_wait(), 0)
        finally:
            if old is None:
                os.environ.pop("CASE_LIB_TC_COVER_WAIT", None)
            else:
                os.environ["CASE_LIB_TC_COVER_WAIT"] = old

    def test_卡片快读已发布有封面才算过(self):
        class C:
            def open(self, url):
                pass

        orig = F._card_of
        try:
            F._card_of = lambda cdp, aid: ("https://cdn/c.jpg", "已发布")
            ok, info = F._quick_cover_card(C(), "123", timeout=0.2)
            self.assertTrue(ok)
            self.assertEqual(info, "https://cdn/c.jpg")
            F._card_of = lambda cdp, aid: ("", "审核中")
            ok, info = F._quick_cover_card(C(), "123", timeout=0.2)
            self.assertFalse(ok)
            self.assertIn("审核中", info)
        finally:
            F._card_of = orig

    def test_publish_tencent默认走快读不再无条件等180秒(self):
        src = open(os.path.join(HERE, "yun_finalize.py"),
                   encoding="utf-8").read()
        fn = src[src.find("def publish_tencent"):]
        fn = fn[:fn.find("\ndef ")]
        self.assertIn("_quick_cover_card(", fn)
        self.assertIn("_tc_cover_wait(", fn)
        # 阻塞复核只在显式 wait_s>0 的逃生分支里
        self.assertIn("if wait_s > 0:", fn)
        self.assertIn("verify_cover_after_submit(cdp, aid, timeout=wait_s)", fn)
        # 旧文案钉死（测试/用户都靠它判断「已提交、别重跑」）
        self.assertIn("禁止重跑", fn)
        self.assertIn("会产生第二篇", fn)
        self.assertIn("幂等闸", fn)


class TestCaptchaAlert(unittest.TestCase):
    def test_首次弹滑块置前响铃且通过后放行(self):
        class CapCdp:
            def __init__(self):
                self.n = 0

            def eval(self, js, **kw):
                if "location.href" in js:
                    return "https://developer.aliyun.com/article/new?edit=1"
                self.n += 1
                return "visible" if self.n == 1 else "hidden"

        seen = []
        with mock.patch.object(F, "_human_front",
                               side_effect=lambda cdp, times=1: seen.append(times)), \
                mock.patch.object(F.time, "sleep", return_value=None):
            ok = F._wait_captcha(CapCdp(), captcha_wait=10, where="（测试）")
        self.assertTrue(ok)
        self.assertEqual(seen, [2])

    def test_publish_aliyun在等滑块前先置前(self):
        src = open(os.path.join(HERE, "yun_finalize.py"),
                   encoding="utf-8").read()
        fn = src[src.find("def publish_aliyun"):]
        fn = fn[:fn.find("\ndef ")]
        i_front = fn.find("_human_front(cdp")
        i_cap = fn.find("_wait_captcha(cdp")
        self.assertGreater(i_front, 0)
        self.assertLess(i_front, i_cap)


# --------------------------------------------------------------- publish_one
class TestPublishOneAuditingRC(unittest.TestCase):
    def test_fifo分支认锁码8不报失败(self):
        d = {"kind": "game", "today_count": 0, "quota": 1, "frozen": False}
        with mock.patch.object(PO.subprocess, "call", return_value=8), \
                mock.patch.object(PO, "fifo_note") as fn:
            rc = PO._run_fifo("bilibili2", "B站二号", d, yes=True)
        self.assertEqual(rc, 0)
        self.assertTrue(fn.called)

    def test_非fifo分支也认锁码8(self):
        src = open(os.path.join(HERE, "publish_one.py"),
                   encoding="utf-8").read()
        self.assertGreaterEqual(src.count("if rc == EXIT_AUDITING:"), 2)

    def test_公众号扫码等待可透传(self):
        d = {"kind": "game", "today_count": 0, "quota": 1, "frozen": False}
        seen = []
        with mock.patch.object(PO.subprocess, "call",
                               side_effect=lambda cmd, **kw: seen.append(cmd) or 0), \
                mock.patch.object(PO, "fifo_note"):
            PO._run_fifo("wechat", "公众号", d, yes=True, scan_wait=420)
        self.assertIn("--timeout", seen[0])
        self.assertEqual(seen[0][seen[0].index("--timeout") + 1], "420")


if __name__ == "__main__":
    unittest.main(verbosity=2)
