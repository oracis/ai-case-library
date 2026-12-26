#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""yun_finalize 回归测试（2026-11-03 新建）。

钉死两个当天踩到的坑：
1. 阿里云发表必须**有头**（--headed）——滑块验证码是人机验证，
   无头窗口用户看不见 ⇒ 拖不了 ⇒ 永远差一步。
2. 弹滑块时必须**原地轮询等待**，不能 SystemExit 让用户重跑
   ——重跑会重新点一次「发布」，验证码刷新，用户上一次拖的成果作废，
   陷入「永远拖不赢」的死循环（当天实际重跑 4 次全卡同一处）。

检查方式：静态断言源码结构（不依赖浏览器，跑得快、可进 CI）。
"""
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import yun_finalize as F                                       # noqa: E402


def _src():
    with open(os.path.join(HERE, "yun_finalize.py"), encoding="utf-8") as f:
        return f.read()


class CaptchaWait(unittest.TestCase):
    def test_publish_aliyun_has_captcha_wait_param(self):
        import inspect
        sig = inspect.signature(F.publish_aliyun)
        self.assertIn("captcha_wait", sig.parameters,
                      "publish_aliyun 少了 captcha_wait 参数")
        self.assertGreater(sig.parameters["captcha_wait"].default, 0,
                           "captcha_wait 默认必须是正秒数（0 = 不等 = 死循环重现）")

    def test_captcha_branch_waits_instead_of_exiting(self):
        src = _src()
        # 滑块分支里必须出现轮询等待，且不得再是「弹滑块就 SystemExit」
        i = src.find("aliyunCaptcha-top")
        self.assertGreater(i, 0, "找不到滑块检测代码")
        seg = src[i:i + 2500]
        self.assertIn("deadline", seg, "滑块分支没有轮询截止时间")
        self.assertIn("time.sleep(3)", seg, "滑块分支没有轮询等待")
        self.assertIn("captcha_wait", seg, "滑块分支没用 captcha_wait")
        self.assertNotIn(
            "请在 9228 窗口人工拖一次滑块，通过后再重跑本命令",
            seg,
            "还在用「退出让人重跑」的旧文案——那会刷新验证码，死循环")

    def test_cli_passes_headed_for_aliyun(self):
        src = _src()
        # rindex：最后一次出现才是 CLI 里的真调用（前面还有函数定义）
        i = src.rfind("publish_aliyun(cdp")
        self.assertGreater(i, 0, "CLI 里找不到 publish_aliyun 调用")
        seg = src[max(0, i - 1200):i]
        self.assertIn("_connect(headed=a.headed)", seg,
                      "阿里云 CLI 没用 _connect(headed=a.headed) ⇒ 滑块在无头窗口里")

    def test_captcha_wait_happens_before_publish_click(self):
        """顺序铁律：先过滑块，再点「发布文章」。

        2026-11-03 实测根因：滑块在**开草稿页时**就弹，且挡在草稿读取之前
        ⇒ 必须开页面 → 过验证 → 草稿回填 → 再点发布。
        """
        src = _src()
        fn = src[src.find("def publish_aliyun"):]
        fn = fn[:fn.find("\ndef ")]
        i_captcha = fn.find("_wait_captcha(cdp")
        i_click = fn.find("_click_real(cdp, pos)")   # 点「发布文章」
        self.assertGreater(i_captcha, 0, "publish_aliyun 里没有等滑块")
        self.assertGreater(i_click, 0, "publish_aliyun 里没点发布")
        self.assertLess(i_captcha, i_click,
                        "等滑块必须排在点「发布文章」之前（否则又变死循环）")

    def test_content_backfill_check_exists(self):
        """过验证后必须检查草稿有没有回填（空的话用本地稿注入）。"""
        src = _src()
        fn = src[src.find("def publish_aliyun"):]
        fn = fn[:fn.find("\ndef ")]
        self.assertIn("_aliyun_content_state", fn,
                      "publish_aliyun 没检查草稿回填状态")
        self.assertIn("_aliyun_fill_content", fn,
                      "publish_aliyun 没有草稿没回填时的注入兜底")


class ProbeScript(unittest.TestCase):
    def test_probe_exists_and_is_readonly(self):
        p = os.path.join(HERE, "aliyun_probe.py")
        self.assertTrue(os.path.exists(p), "缺 aliyun_probe.py（滑块状态探针）")
        with open(p, encoding="utf-8") as f:
            src = f.read()
        for bad in ("Input.dispatch", "Runtime.evaluate("):
            # 探针只允许 Runtime.evaluate（只读），不许派发输入事件
            if bad == "Input.dispatch":
                self.assertNotIn(bad, src, "探针不该派发输入事件（只读）")
        self.assertIn("aliyunCaptcha-top", src, "探针没查滑块容器")


class DraftLedgerBridge(unittest.TestCase):
    """建稿台账必须同时落 JSON 与 SQLite（2026-11-04 补）。

    为什么钉死：`publish_one.py` 的 `remote` 闸**只读 SQLite**
    （`db.get_post` 取 `draft_id`），`tc_manage`/`yun_finalize` 读 SQLite。
    而 `yun_draft_cdp` 原先只写 `longtail_sync.json` ⇒ 建完草稿后闸仍报
    「台账没有远端草稿 id」，照提示再跑一次 `--upload` 就**建出第二份草稿**，
    两份都可能被发表 —— 这是重复稿的源头，不是显示问题。
    """

    def test_bridge_exists_and_writes_sqlite(self):
        with open(os.path.join(HERE, "yun_draft_cdp.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("def _remember_db(", src, "缺 _remember_db（SQLite 落账）")
        self.assertIn("db.upsert_post(", src, "没写 platform_posts")
        self.assertRegex(src, r"_remember\(key,\s*\{", "JSON 台账被删了？")
        # 两个台账必须都在 main 里被调用，只调一个就是这次的事故形态
        self.assertIn("_remember_db(case, results", src,
                      "main 没有调用 _remember_db ⇒ SQLite 又空了")

    def test_draft_state_does_not_beat_published(self):
        """state=draft 写回不得覆盖已 published（db 的状态排序兜底）。"""
        import db                                          # noqa: PLC0415
        self.assertLessEqual(db._STATE_RANK.get("draft", 9),
                             db._STATE_RANK.get("published", 9),
                             "draft 的排位不能高于 published")


class SubmitIsNotPublished(unittest.TestCase):
    """2026-11-07：跳转到 /article/<id> 不等于已公开。

    阿里云新文发布后先「内容审核中」：带登录态能看到全文与横幅，
    无登录态 /article/<id> 直接 404（实测 gojiberryai → 1780408）。
    旧代码把跳转写成「✅ 已发表」并落 published/published_at ⇒ 假绿。
    检查方式沿用本文件的静态源码断言，不依赖浏览器。
    """

    def _jump_segment(self):
        src = _src()
        fn = src[src.find("def publish_aliyun"):]
        i = fn.find('re.search(r"/article/')
        self.assertGreater(i, 0, "找不到 /article/<id> 跳转判据")
        return fn[i:i + 1500]

    def test_jump_branch_checks_auditing_banner(self):
        seg = self._jump_segment()
        self.assertIn("内容审核中", seg, "跳转分支没检测审核中横幅")
        self.assertIn('state="auditing"', seg, "审核中没落 auditing 台账")

    def test_auditing_branch_writes_no_published_fields(self):
        seg = self._jump_segment()
        self.assertIn("published=None", seg, "审核中分支没清掉旧的 published")
        self.assertIn("published_at=None", seg, "审核中分支仍写了 published_at")
        self.assertIn("不算真发", seg, "审核中提示文案没写清「不算真发」")


class TencentNoDuplicateSubmit(unittest.TestCase):
    """2026-11-22：腾讯云同一 draftId 被重复提交 5 篇（连号 id）。

    根因：submit 后封面复核超时 → 返回 False → 上层/人工重跑 → 同一草稿
    再次点「确认发布」，平台无幂等每次生成新文章。修复 = 提交前查创作中心
    同标题文章命中即拒；提交后失败信息标明「已提交、禁止重跑」。
    """

    def test_idempotency_helper_exists(self):
        src = _src()
        i = src.find("def _tc_existing_article")
        self.assertGreater(i, 0, "缺 _tc_existing_article 幂等检查函数")
        seg = src[i:i + 1800]
        self.assertIn("fetch_list", seg, "幂等检查没读创作中心列表")
        self.assertIn("title", seg, "幂等检查没按标题比对")
        self.assertIn("state", seg, "幂等检查没读文章状态")

    def test_publish_tencent_calls_idempotency_before_submit(self):
        src = _src()
        fn = src[src.find("def publish_tencent"):]
        i_gate = fn.find("_tc_existing_article(")
        i_drawer = fn.find("_open_publish_drawer(")
        self.assertGreater(i_gate, 0, "publish_tencent 没调幂等检查")
        self.assertLess(i_gate, i_drawer,
                        "幂等检查必须在开发布抽屉/提交之前")

    def test_failure_messages_forbid_retry(self):
        src = _src()
        fn = src[src.find("def publish_tencent"):]
        self.assertIn("禁止重跑", fn, "封面复核失败没标「禁止重跑」")
        self.assertIn("会产生第二篇", fn, "静默失败没警示会重复提交")
        self.assertIn("幂等闸", fn, "幂等命中日志缺标记")


class VerifyCoverAfterSubmit(unittest.TestCase):
    """2026-12-19 真发 `tool-site-teardown`（199s）实测：
    新文提交后卡片恒为「审核中」无缩略图 ⇒ `verify_cover_online` 必等满 180s；
    新顺序「卡片快读 → 审核中立刻抽屉判据 → 卡片轮询兜底」把这段空等去掉。
    """

    def setUp(self):
        self._orig = (F._card_of, F.verify_cover_in_drawer,
                      F.verify_cover_online)
        self.cdp = type("Cdp", (), {"open": lambda s, url: None})()

    def tearDown(self):
        (F._card_of, F.verify_cover_in_drawer,
         F.verify_cover_online) = self._orig

    def test_审核中立刻走抽屉不再等卡片(self):
        F._card_of = lambda cdp, aid: ("", "审核中")
        seen = {}

        def fake_drawer(cdp, aid, timeout=90):
            seen["t"] = timeout
            return True, "抽屉封面：https://x/cover.jpeg"

        def boom(*a, **kw):
            raise AssertionError("抽屉命中后不该再走 180s 卡片轮询")
        F.verify_cover_in_drawer = fake_drawer
        F.verify_cover_online = boom
        t0 = time.time()
        ok, info = F.verify_cover_after_submit(self.cdp, "2815352",
                                               timeout=180)
        self.assertTrue(ok)
        self.assertIn("抽屉封面", info)
        self.assertLessEqual(seen["t"], 40.0, "抽屉预算应封顶 40s")
        self.assertLess(time.time() - t0, 2.0)

    def test_已发布带封面直接返回(self):
        F._card_of = lambda cdp, aid: ("https://cdn/cover.jpg", "已发布")

        def boom(*a, **kw):
            raise AssertionError("卡片已给出已发布+封面，不该再走抽屉/轮询")
        F.verify_cover_in_drawer = boom
        F.verify_cover_online = boom
        ok, info = F.verify_cover_after_submit(self.cdp, "1", timeout=180)
        self.assertTrue(ok)
        self.assertEqual(info, "https://cdn/cover.jpg")

    def test_抽屉未过再用卡片轮询兜底(self):
        F._card_of = lambda cdp, aid: ("", "审核中")
        F.verify_cover_in_drawer = lambda cdp, aid, timeout=90: (False, "无")
        seen = {}

        def fake_online(cdp, aid, timeout=360, **kw):
            seen["t"] = timeout
            return False, "封面仍是改前那张"
        F.verify_cover_online = fake_online
        ok, info = F.verify_cover_after_submit(self.cdp, "1", timeout=180)
        self.assertFalse(ok)
        self.assertIn("封面仍是改前那张", info)
        self.assertGreater(seen.get("t", 0), 1.0)
        self.assertLessEqual(seen.get("t", 0), 180.0)



class TencentCodeMirrorDrawerRace(unittest.TestCase):
    """2026-12-26：CodeMirror 改版后腾讯云发表抽屉的三处竞态修复。

    ① 标题真身变成 textarea.cdc-article-editor__title-input，#title 已不存在 ⇒
       幂等闸读不到标题、抽屉就绪判据恒 False；
    ② 幂等闸会导航去创作中心 ⇒ 必须回到 draft_url 再点「去发布」；
    ③ 后台 tab 收不到真实鼠标事件，且 hydration 时「去发布」会短暂消失 ⇒
       bringToFront + 轮询重试。
    """

    def test_title_loaded_accepts_codemirror_selector(self):
        self.assertIn("cdc-article-editor__title-input", F._JS_TC_TITLE_LOADED)
        fn = _src()[_src().find("def publish_tencent"):]
        self.assertIn("cdc-article-editor__title-input", fn[:fn.find("\ndef ")])

    def test_idempotency_restores_draft_page(self):
        fn = _src()[_src().find("def publish_tencent"):]
        fn = fn[:fn.find("\ndef ")]
        i_check = fn.find("_tc_existing_article(")
        i_back = fn.find("cdp.open(draft_url)", i_check)
        i_drawer = fn.find("_open_publish_drawer(", i_check)
        self.assertGreater(i_back, i_check, "幂等检查后没回草稿页")
        self.assertLess(i_back, i_drawer, "回草稿页必须早于点「去发布」")

    def test_open_drawer_brings_to_front_and_retries(self):
        fn = _src()[_src().find("def _open_publish_drawer"):]
        fn = fn[:fn.find("\ndef ")]
        self.assertIn("Page.bringToFront", fn)
        self.assertIn("wait_value", fn)
        self.assertIn("range(3)", fn)


if __name__ == "__main__":
    unittest.main(verbosity=2)
