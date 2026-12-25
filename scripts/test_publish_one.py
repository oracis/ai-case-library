#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`publish_one.py` 的口径测试（离线，不碰浏览器、不联网、不写台账）。

钉住四条今天真踩过的东西：

1. **平台表不能有洞**：九平台少一个 GATES 条目，那个平台就会「一条闸都不跑」
   直接发布 —— 比报错更危险，因为看起来是成功的。
2. **游戏稿的平台产物不能张冠李戴**：游戏仓的 `platform/<平台>.md` 只能喂
   「`--file` 取稿」的五个平台。头条/小红书/B站的 `--case` 打开的是
   `out/<平台>/<case>/` 那一套二版产物，用 md 顶替会让档期以为有稿、
   发布时打空。
3. **两朵云台账缺 `tc_published_at` 不能被当成「没发过」**（2026-11-03 实撞：
   chessigma / cod-dex 只有 `tc_state`+`tc_article`，老判据漏掉 ⇒ 下一轮重发）。
4. **干跑绝不落子进程**：`--yes` 是唯一会真发的开关。

跑法：cd scripts && python -X utf8 -m unittest test_publish_one -v
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import publish_one as P      # noqa: E402
import publish_slot as S     # noqa: E402


class PlatformTable(unittest.TestCase):
    """九平台 × 四张表，一个都不能缺。"""

    def test_every_platform_complete(self):
        for key, cn in S.PLATFORMS:
            self.assertIn(key, P.GATES, "%s 没有闸表：等于裸奔发布" % cn)
            self.assertIn(key, P.TERMINAL, "%s 没标终点（草稿/发表）" % cn)
            self.assertIn(key, P.VERIFY_HINT, "%s 没写回读判据" % cn)
            self.assertIn(key, P.GAME_FILE, "%s 缺游戏仓平台稿文件名" % cn)

    def test_gate_names_exist(self):
        for key, names in P.GATES.items():
            for n in names:
                self.assertIn(n, P.GATE_FN, "%s 引用了不存在的闸 %s" % (key, n))

    def test_gates_cover_money_and_links(self):
        # 三条最容易漏的：KaTeX 平台、两朵云、所有平台的外链闸
        for key in ("csdn", "tencentcloud", "aliyun"):
            self.assertIn("katex", P.GATES[key], "%s 是 KaTeX 平台，必须过 katex 闸" % key)
        self.assertIn("link", P.GATES["toutiao"], "头条必须过外链闸（11-02 禁言根因）")
        for key in P.GATES:
            self.assertIn("link", P.GATES[key], "%s 没有外链闸" % key)

    # ---- 2026-12-14 P0-2：GATES = BASE_GATES + EXTRA_GATES，行为逐平台不变
    def test_gates_match_baseline_20261214(self):
        """重构前 10 个平台的闸清单原样冻结：顺序与内容都不许变。

        阶段 B 并入长尾三平台后，本用例继续锁住原 10 家逐平台不变；
        新三家的闸清单由 `test_longtail_stage_b.py` 单独锁。
        """
        baseline = {
            "wechat": ["dedupe", "draft", "link", "title", "template", "preflight",
                       "cover", "cover_remote"],
            "toutiao": ["dedupe", "draft", "link", "tt", "title", "template",
                        "preflight", "cover", "cover_remote"],
            "xhs": ["dedupe", "draft", "link", "title", "template", "preflight",
                    "cover", "cover_remote"],
            "bilibili": ["dedupe", "draft", "link", "title", "template", "preflight",
                         "cover", "cover_remote"],
            "bilibili2": ["dedupe", "draft", "link", "title", "template", "preflight",
                          "cover", "cover_remote"],
            "cnblogs": ["dedupe", "draft", "link", "title", "template", "preflight",
                        "cover", "cover_remote"],
            "zhihu": ["dedupe", "draft", "link", "title", "template", "preflight",
                      "cover", "cover_remote"],
            "csdn": ["dedupe", "draft", "link", "katex", "rules", "title", "template",
                     "preflight", "cover", "cover_remote"],
            "tencentcloud": ["dedupe", "draft", "link", "katex", "genre", "tcpromo",
                             "title", "template", "preflight", "cover", "cover_remote",
                             "remote"],
            "aliyun": ["dedupe", "draft", "link", "katex", "title", "template",
                       "preflight", "cover", "cover_remote", "remote"],
        }
        for key, want in baseline.items():
            self.assertEqual(P.GATES[key], want, "%s 的闸清单相对基线变了" % key)

    def test_gates_single_source_base_plus_extra(self):
        """GATES 必须是 BASE ∪ EXTRA 按 GATE_ORDER 拼出来的，且平台无洞。"""
        self.assertEqual(list(P.GATES), list(P.TERMINAL))
        base = set(P.BASE_GATES)
        for key, names in P.GATES.items():
            extra = set(P.EXTRA_GATES.get(key, ()))
            self.assertEqual(set(names), base | extra, "%s 的闸表与 BASE/EXTRA 不一致" % key)
            # BASE 的相对顺序必须原样保留
            self.assertEqual([n for n in names if n in base], list(P.BASE_GATES))
        self.assertTrue(set(P.BASE_GATES) <= set(P.GATE_ORDER))
        for extra in P.EXTRA_GATES.values():
            self.assertTrue(set(extra) <= set(P.GATE_ORDER))

    def test_build_gates_rejects_unregistered_gate_or_platform(self):
        """EXTRA 里写错闸名/平台名必须当场抛错，不许静默丢掉一道闸。"""
        with mock.patch.object(P, "EXTRA_GATES", {"toutiao": ("not_a_gate",)}):
            with self.assertRaises(ValueError):
                P._build_gates()
        with mock.patch.object(P, "EXTRA_GATES", {"no_such_platform": ("tt",)}):
            with self.assertRaises(ValueError):
                P._build_gates()


class BuildCmd(unittest.TestCase):
    def test_cmd_is_wellformed(self):
        for key, cn in S.PLATFORMS:
            cmd = P.build_cmd(key, "somecase", os.path.join(HERE, "x.md"), False)
            self.assertTrue(all(isinstance(c, str) and c for c in cmd), "%s 命令有空洞" % cn)
            self.assertTrue(cmd[0] and os.path.basename(cmd[0]).lower().startswith("python"),
                            "%s 不是用当前解释器起的" % cn)
            self.assertTrue(any(c.endswith(".py") for c in cmd), "%s 没有入口脚本" % cn)
            joined = " ".join(cmd)
            self.assertTrue("--case" in joined or "--file" in joined or "--slug" in joined,
                            "%s 命令没给稿子/案例" % cn)

    def test_tencent_uses_double_gate(self):
        cmd = " ".join(P.build_cmd("tencentcloud", "x", os.path.join(HERE, "x.md"), True))
        self.assertIn("--publish", cmd)
        self.assertIn("i-said-publish", cmd, "两朵云发表必须带确认口令，否则闸形同虚设")

    def test_aliyun_must_be_headed(self):
        """阿里云必须 --headed：滑块是人机验证，无头窗口用户拖不了。

        2026-11-03 实测踩坑：build_cmd 漏传 --headed ⇒ yun_finalize 自己起了
        无头实例，用户报告「看不到滑块」，连拖 4 次全卡在验证码。
        """
        cmd = " ".join(P.build_cmd("aliyun", "x", os.path.join(HERE, "x.md"), True))
        self.assertIn("--headed", cmd, "阿里云发表漏了 --headed ⇒ 用户看不见滑块")

    def test_explicit_cloud_draft_is_passed_through(self):
        """显式 --al-draft/--tc-draft 必须进命令，否则会去新建第二份草稿。

        腾讯云此前没有任何显式入口，台账 draft_id 一落后就必然新建重复稿
        （2026-11-09 #115 补）。
        """
        al = " ".join(P.build_cmd("aliyun", "x", os.path.join(HERE, "x.md"),
                                  True, draft_override="1710840",
                                  captcha_wait=600))
        self.assertIn("--al-draft 1710840", al)
        self.assertIn("--captcha-wait 600", al, "滑块等待没透传 ⇒ 只能改源码默认值")
        tc = " ".join(P.build_cmd("tencentcloud", "x", os.path.join(HERE, "x.md"),
                                  True, draft_override="342800"))
        self.assertIn("--tc-draft 342800", tc)
        self.assertNotIn("--al-draft", tc)
        self.assertNotIn("--headed", tc, "腾讯云没有滑块，别照抄阿里云的参数")


class DraftTitleGuard(unittest.TestCase):
    """复用已有草稿时，平台标题必须与本地稿 h1 一致（2026-11-09 #119）。

    实撞：getdavid 用 `--tc-draft 338079` 复用旧草稿，闸全绿，发出去的是
    **旧标题的旧正文**，21 分钟后判「内容包含广告/引流信息」驳回；本地新写的
    技术稿只在摘要/封面上生效。根因是两朵云「导入MD」在已有草稿上不替换正文。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pack = os.path.join(self.tmp.name, "p.md")
        with open(self.pack, "w", encoding="utf-8") as f:
            f.write("# 新标题：技术向的流水线拆解\n\n正文\n")
        self._yun_row = P._yun_row

    def tearDown(self):
        P._yun_row = self._yun_row
        self.tmp.cleanup()

    def _row(self, title, state="draft", draft="343479"):
        return {"tc_draft": draft, "tc_state": state, "tc_title": title}

    def test_平台标题是旧镜像必须拦下(self):
        P._yun_row = lambda case, platform: self._row(
            "旧标题：一家给小店做网站的公司怎么用线下动作获客")
        ok, why = P._gate_remote("tencentcloud", "getdavid", self.pack,
                                 draft_override="343479")
        self.assertFalse(ok, "标题不一致还敢放行 ⇒ 平台会发出旧正文，重演 11-09 驳回")
        self.assertIn("旧镜像", why)

    def test_标题一致放行(self):
        P._yun_row = lambda case, platform: self._row("新标题：技术向的流水线拆解")
        ok, why = P._gate_remote("tencentcloud", "getdavid", self.pack,
                                 draft_override="343479")
        self.assertTrue(ok, why)

    def test_台账没标题时不误拦(self):
        """#118 对账前的老行 title 可能是空的，空就放行（不能因为缺记录拦发布）。"""
        P._yun_row = lambda case, platform: self._row("")
        ok, _ = P._gate_remote("tencentcloud", "getdavid", self.pack,
                               draft_override="343479")
        self.assertTrue(ok)

    def test_不传显式草稿不跑这道闸(self):
        """走台账 draft_id（非显式复用）时标题本就来自同一份台账，别重复拦。"""
        P._yun_row = lambda case, platform: self._row("旧标题：随便")
        ok, _ = P._gate_remote("tencentcloud", "getdavid", self.pack)
        self.assertTrue(ok)


class GamePack(unittest.TestCase):
    """游戏仓产物只在「--file 取稿」的平台认账。"""

    def setUp(self):
        self._root = S.GAMES_ROOT
        self.tmp = os.path.join(HERE, "_tmp_test_publish_one")
        os.makedirs(os.path.join(self.tmp, "content", "ep-999-x", "platform"),
                    exist_ok=True)
        for plat in S.MD_FILE_PLATFORMS:
            with open(os.path.join(self.tmp, "content", "ep-999-x", "platform",
                                   "%s.md" % plat), "w", encoding="utf-8") as f:
                f.write("# t\n\n正文\n")
        S.GAMES_ROOT = self.tmp

    def tearDown(self):
        S.GAMES_ROOT = self._root
        for plat in S.MD_FILE_PLATFORMS:
            p = os.path.join(self.tmp, "content", "ep-999-x", "platform", "%s.md" % plat)
            if os.path.isfile(p):
                os.remove(p)
        os.rmdir(os.path.join(self.tmp, "content", "ep-999-x", "platform"))
        os.rmdir(os.path.join(self.tmp, "content", "ep-999-x"))
        os.rmdir(os.path.join(self.tmp, "content"))
        os.rmdir(self.tmp)

    def test_md_platforms_find_game_pack(self):
        for plat in S.MD_FILE_PLATFORMS:
            self.assertTrue(S.pack_of(plat, "ext-ep-999-x"),
                            "%s 应该能拿到游戏仓平台稿" % plat)

    def test_case_platforms_never_borrow_md(self):
        for plat in ("toutiao", "xhs", "bilibili"):
            self.assertIsNone(S.pack_of(plat, "ext-ep-999-x"),
                              "%s 用的是 out/<平台>/<case>/ 产物，md 不能顶替" % plat)

    def test_ai_case_ignores_game_repo(self):
        self.assertIsNone(S.pack_of("csdn", "ep-999-x"),
                          "非 ext- 前缀的 AI case 不该去游戏仓找")


class YunLedger(unittest.TestCase):
    """两朵云台账的「发过没有」判据。

    ⚠ 2026-11-03 切 SQLite 后：`_rows_yun` 是「db 优先 + JSON fallback」，
    本类测的是 fallback 分支的时点回退 —— mock db 返回空强制走 fallback，
    再 mock `_load` 注入 fake JSON。
    """

    def setUp(self):
        self._load = S._load
        self._get_posts = S.db.get_posts_by_platform
        S.db.get_posts_by_platform = lambda conn, platform, **kw: []

    def tearDown(self):
        S._load = self._load
        S.db.get_posts_by_platform = self._get_posts

    def test_published_without_timestamp_counts(self):
        fake = {"chessigma": {"tc_draft": "339489", "tc_article": "2774552",
                              "tc_state": "published",
                              "tc_state_at": "2026-11-03 11:20"},
                "only_draft": {"tc_draft": "339999"}}
        S._load = lambda name: fake if name == "yun_finalize.json" else {}
        rows = S._rows_yun("tencentcloud")
        ids = [cid for _, cid in rows]
        self.assertIn("chessigma", ids,
                      "有 tc_article + state=published 就是发过了，缺时点不能当没发")
        self.assertNotIn("only_draft", ids, "只有草稿 id 的不算发过")
        self.assertEqual(dict((c, a) for a, c in rows)["chessigma"], "2026-11-03 11:20",
                         "时点要按 published_at → state_at → updated 回退")


class DryRun(unittest.TestCase):
    """干跑不许落子进程。"""

    def setUp(self):
        self._call = P.subprocess.call

    def tearDown(self):
        P.subprocess.call = self._call

    def test_dry_run_never_spawns(self):
        def boom(*a, **kw):
            raise AssertionError("干跑居然真的执行了发布命令")
        P.subprocess.call = boom
        P.run("csdn", "ext-ep-001-super-mario-bros", yes=False)


class FifoQueue(unittest.TestCase):
    """B站/小红书是 FIFO 队列（用户定，2026-11-03）：发最久草稿，箱空才新写。

    钉两条：① 默认走 send-draft（不选稿、不过闸、不落 --yes 之外的东西）；
    ② --new 或显式 --case 才回到「按档期新写」的老路径——否则箱里积压的稿
    会被晾着，额度拿去发新稿。
    """

    def test_default_is_send_draft(self):
        self.assertEqual(P.FIFO_PLATFORMS,
                         ("bilibili", "xhs", "bilibili2", "wechat"))

    def test_公众号FIFO走远端对账而不是新写草稿(self):
        """2026-11-07：wechat 曾仍是 publish --file ⇒ 堆出同标题重复稿。"""
        # 注入档期：今天公众号真发过 1 篇后，配额闸会把 run 提前判 rc=1，
        # 测试不能依赖真实台账（与 Bili2Fifo 那条同一个坑）。
        with mock.patch.object(P.SLOT, "decide", return_value={"kind": "ai"}), \
                mock.patch.object(P.subprocess, "call", return_value=0) as sp, \
                mock.patch.object(P, "fifo_note"):
            P.run("wechat", None, yes=False)
            cmd = sp.call_args.args[0]
            self.assertIn("wechat_fifo.py", " ".join(cmd))
            self.assertIn("--list", cmd)
            self.assertNotIn("--go", cmd)          # 干跑绝不真发
            self.assertNotIn("publish", cmd)       # 更不许新写草稿
        with mock.patch.object(P.SLOT, "decide", return_value={"kind": "ai"}), \
                mock.patch.object(P.subprocess, "call", return_value=0) as sp, \
                mock.patch.object(P, "fifo_note"):
            P.run("wechat", None, yes=True)
            self.assertIn("--go", sp.call_args.args[0])

    def test_fifo_dry_run_never_spawns_and_never_picks(self):
        def boom(*a, **kw):
            raise AssertionError("FIFO 干跑居然真的执行了 send-draft")
        P.subprocess.call = boom
        # 不该走到 pick/闸：传一个必然让 pick 报错的假 day 也照样走 FIFO
        P.run("bilibili", None, yes=False, day="1999-01-01")

    def test_轮到无稿但箱里有稿仍走FIFO(self):
        """2026-11-07：小红书箱里 48 条，被「轮到游戏无稿」误挡。

        档期轮换只管新写选稿；FIFO 发的是箱里的旧稿，与今天轮到哪类无关。
        """
        blocked = {"kind": None, "today_count": 0, "quota": 1,
                   "blocked": "轮到「游戏」无稿可发", "reason": "轮到「游戏」无稿可发"}
        with mock.patch.object(P.SLOT, "decide", return_value=blocked), \
                mock.patch.object(P.subprocess, "call", return_value=0) as sp, \
                mock.patch.object(P, "fifo_note"):
            rc = P.run("xhs", None, yes=True)
            self.assertEqual(rc, 0)
            cmd = sp.call_args.args[0]
            self.assertIn("xhs_publish.py", " ".join(cmd))
            self.assertIn("send-draft", cmd)
            self.assertNotIn("--dry", cmd)

    def test_配额已满和冻结仍是硬闸(self):
        """放行「无稿」不等于放行额度/禁言：这两条必须继续拒绝且不落子进程。"""
        def boom(*a, **kw):
            raise AssertionError("硬闸居然还起了 send-draft 子进程")
        cases = [
            {"kind": None, "today_count": 1, "quota": 1,
             "reason": "今日已发 1 篇，达到上限 1"},           # B站二 11-07
            {"kind": None, "today_count": 0, "quota": 3,
             "frozen": "2026-11-10", "reason": "禁言冻结中"},  # 头条
        ]
        orig = P.subprocess.call
        P.subprocess.call = boom
        try:
            for d in cases:
                with mock.patch.object(P.SLOT, "decide", return_value=d):
                    self.assertEqual(P.run("bilibili2", None, yes=True), 1)
        finally:
            P.subprocess.call = orig

    def test_fifo_decide_只调一次_P0_3(self):
        """P0-3（2026-12-14）：run() 曾先 decide 判二号 AI 通道、进分支又 decide。

        同一份「计划」算两次 ⇒ 判据与执行可能看到两份不一致结果。
        FIFO 四个入口默认路径 decide 必须只调一次（结果传给 _run_fifo）。
        """
        for plat in ("xhs", "bilibili", "bilibili2", "wechat"):
            with mock.patch.object(P.SLOT, "decide",
                                   return_value={"kind": "game"}) as dec, \
                    mock.patch.object(P.subprocess, "call", return_value=0), \
                    mock.patch.object(P, "fifo_note"):
                P.run(plat, None, yes=False)
            self.assertEqual(dec.call_count, 1,
                             "%s FIFO 路径 decide 只该调一次" % plat)

    def test_new_flag_bypasses_fifo(self):
        # --new 必须走到「按档期选稿」；FIFO 默认路径则绝不碰 pick
        def boom_pick(*a, **kw):
            raise AssertionError("--new 居然没走选稿")
        orig = P.pick
        P.pick = boom_pick
        try:
            self.assertRaises(AssertionError, P.run,
                              "bilibili", None, yes=False, new=True)
        finally:
            P.pick = orig


class FifoCommandContract(unittest.TestCase):
    """FIFO 两端契约：publish_one 拼的命令，目标脚本必须真的接得住。

    2026-12-19 实撞：助手把「xhs FIFO 调 `send-draft`」误判成「xhs 无此
    子命令，链路是断的」，还写进 e2e_live.json —— 真相是子命令一直在
    （448b74f 就加、test_xhs_send_draft 钉着、--help 正常）。根因不是代码
    断了，而是**两端从没有一条测试一起验过**：publish_one 这边拼字符串，
    xhs_publish 那边注册子命令，各测各的， rename 任一端都不会有人发现。

    这道测试从 publish_one 真实拼出的命令里取「脚本 + 子命令」，拿去问
    目标脚本 `--help`：`--help` 在 argparse 阶段退出，不碰浏览器、不联网、
    不写台账，纯契约校验。任一端改名/删子命令 ⇒ 这里立刻红。
    """

    # 平台 → publish_one FIFO 实际拼出的子命令（见 publish_one._run_fifo）
    SUBCMD = {
        "xhs": "send-draft",
        "bilibili": "send-draft",
        "bilibili2": "send-draft",
    }
    # wechat 走 wechat_fifo.py --list，没有子命令，单独测
    WECHAT_FLAG = "--list"

    def _captured_cmd(self, platform):
        """跑一次 FIFO 真发分支（mock 掉子进程），拿 publish_one 拼出的命令行。"""
        with mock.patch.object(P.SLOT, "decide",
                               return_value={"kind": "game"}), \
                mock.patch.object(P.subprocess, "call", return_value=0) as sp, \
                mock.patch.object(P, "fifo_note"):
            P.run(platform, None, yes=True)
            return sp.call_args.args[0]

    def _help_rc(self, cmd):
        """cmd = [PY, '-X', 'utf8', <script>, <subcmd>, ...] → 问目标脚本 --help。"""
        script = cmd[3]
        self.assertTrue(os.path.isfile(script),
                        "publish_one 拼出的脚本不存在：%s" % script)
        sub = cmd[4:]
        p = subprocess.run([sys.executable, "-X", "utf8", script] + sub
                           + ["--help"],
                           capture_output=True, text=True, cwd=HERE)
        return p.returncode, p.stdout + p.stderr

    def test_xhs_fifo拼的send_draft目标脚本真有(self):
        """2026-12-19 误判的那条：publish_one 拼 send-draft，xhs 必须有。"""
        cmd = self._captured_cmd("xhs")
        self.assertEqual(cmd[4], self.SUBCMD["xhs"])
        rc, out = self._help_rc(cmd)
        self.assertEqual(rc, 0, "xhs_publish.py send-draft 不可调用：%s" % out)
        self.assertIn("send-draft", out)
        self.assertIn("--dry", out)

    def test_bilibili两个号拼的send_draft目标脚本真有(self):
        for plat in ("bilibili", "bilibili2"):
            with self.subTest(platform=plat):
                cmd = self._captured_cmd(plat)
                self.assertEqual(cmd[4], self.SUBCMD[plat])
                rc, out = self._help_rc(cmd)
                self.assertEqual(rc, 0,
                                 "%s → bilibili_publish.py send-draft 不可调用：%s"
                                 % (plat, out))
                self.assertIn("send-draft", out)

    def test_wechat_fifo拼的list目标脚本真有(self):
        cmd = self._captured_cmd("wechat")
        self.assertIn(self.WECHAT_FLAG, cmd)
        rc, out = self._help_rc(cmd)
        self.assertEqual(rc, 0, "wechat_fifo.py --list 不可调用：%s" % out)
        self.assertIn(self.WECHAT_FLAG, out)


class Bili2Fifo(unittest.TestCase):
    """二号进 FIFO 补齐的三件（2026-11-06 晚）。

    二号原先不进 `FIFO_PLATFORMS`：箱里积着 10-31 批量建的 8 条旧栏目稿。
    那 8 条已换技术向标题、正文对齐母版、删掉栏目标语（PRD #69/#73/#75）
    ⇒ 理由消失。进 FIFO 后 `send-draft` **不带 `--case`**，三处必须跟着改：

    1. **账号**：二号是另一个浏览器（9224 + chrome-bili2-profile），靠环境
       变量切换。漏传不是报错，而是在**一号的箱子里**找二号草稿 ⇒ 看着像「箱空」。
    2. **补账读口**：二号发完只写本仓 `platform_posts(platform='bilibili2')`，
       游戏仓那本不增加条目 ⇒ `fifo_note` 按 manifest 找永远空。
    3. **台账平台键**：见 `test_bilibili_publish.TestBili2Fifo`。
    """

    def test_二号环境指向另一个账号(self):
        self.assertEqual(P.BILI2_ENV["CDP_BILI_PORT"], "9224")
        self.assertIn("chrome-bili2-profile", P.BILI2_ENV["CDP_PLAT_PROFILE"])
        env = P._fifo_env("bilibili2")
        self.assertEqual(env["CDP_BILI_PORT"], "9224")
        self.assertIn("PATH", env, "必须在 os.environ 基础上加，别只传两项")

    def test_其他平台沿用当前环境(self):
        self.assertIsNone(P._fifo_env("bilibili"))
        self.assertIsNone(P._fifo_env("xhs"))

    def test_二号干跑不落子进程(self):
        def boom(*a, **kw):
            raise AssertionError("FIFO 干跑居然真的执行了 send-draft")
        orig = P.subprocess.call
        P.subprocess.call = boom
        try:
            # 原写死 day=2026-11-07：当天二号真发过 1 篇后，配额闸会拦成
            # rc=1 ⇒ 测试变成「依赖真实台账」。这里注入档期，只钉「干跑不落子进程」。
            with mock.patch.object(P.SLOT, "decide",
                                   return_value={"kind": "game"}):
                rc = P.run("bilibili2", None, yes=False)
            self.assertEqual(rc, 0)
        finally:
            P.subprocess.call = orig

    def test_fifo_note二号读并集台账(self):
        """二号补账不许再走 manifest（那里没有它的记录）。"""
        tmp = tempfile.mkdtemp()
        orig_data, orig_rec = P.DATA, P.SLOT.records
        P.DATA = tmp
        P.SLOT.records = lambda plat: [(P.SLOT.today() + " 10:00", "ext-ep-004-quake")]
        try:
            P.fifo_note("bilibili2")
            p = os.path.join(tmp, "publish_kind_log.json")
            d = json.load(open(p, encoding="utf-8"))
            rec = d["records"]["bilibili2"]
            self.assertEqual(rec[0]["case_id"], "ext-ep-004-quake")
            self.assertEqual(rec[0]["kind"], "game")
        finally:
            P.DATA = orig_data
            P.SLOT.records = orig_rec


class KindLogLocking(unittest.TestCase):
    """档期日志必须锁内读改写；坏 JSON 不能被当空表覆盖。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data = P.DATA
        P.DATA = self.tmp.name
        self.path = os.path.join(self.tmp.name, "publish_kind_log.json")

    def tearDown(self):
        P.DATA = self.old_data
        self.tmp.cleanup()

    def test_读取发生在锁内(self):
        held = {"value": False}

        @contextlib.contextmanager
        def fake_lock(*args, **kwargs):
            held["value"] = True
            try:
                yield
            finally:
                held["value"] = False

        def checked_read(*args, **kwargs):
            self.assertTrue(held["value"], "先在锁外读快照会丢并发更新")
            return {}

        with mock.patch.object(P.atomicio, "file_lock", fake_lock), \
                mock.patch.object(P.atomicio, "read_json", checked_read), \
                mock.patch.object(P.atomicio, "write_json") as write:
            self.assertTrue(P._append_kind_log("toutiao", "ext-ep-001-x"))
            write.assert_called_once()

    def test_保留已有记录并按归一键去重(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"records": {"toutiao": [
                {"case_id": "ext-ep-001-x", "at": "2026-12-02 10:00"},
                {"case_id": "other", "at": "2026-12-02 09:00"},
            ]}}, f)
        self.assertFalse(P._append_kind_log(
            "toutiao", "ep-001-x", at="2026-12-02 11:00", same_day=True))
        self.assertTrue(P._append_kind_log(
            "toutiao", "ext-ep-002-x", at="2026-12-02 11:00", same_day=True))
        with open(self.path, encoding="utf-8") as f:
            rows = json.load(f)["records"]["toutiao"]
        self.assertEqual([r["case_id"] for r in rows],
                         ["ext-ep-001-x", "other", "ext-ep-002-x"])

    def test_坏JSON拒绝覆盖(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{bad json")
        with self.assertRaises(ValueError):
            P._append_kind_log("toutiao", "ext-ep-001-x")
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{bad json")


class UploadRemote(unittest.TestCase):
    """两朵云 --upload 必须走 CDP 通道（2026-11-04）。

    踩坑：upload_remote 漏传 --via，sync_longtail 默认 mcp ⇒ 扩展 WS 没连上
    时 remote 闸永远补不上，而项目里 10-30 就有不依赖扩展的 CDP 建稿。
    钉住命令带 --via cdp，且干跑不落子进程。
    """

    def setUp(self):
        self._call = P.subprocess.call

    def tearDown(self):
        P.subprocess.call = self._call

    def test_upload_uses_cdp_channel(self):
        seen = {}

        def fake_call(cmd, **kw):
            seen["cmd"] = cmd
            return 0

        P.subprocess.call = fake_call
        self.assertEqual(P.upload_remote("aliyun", "demo", dry=False), 0)
        cmd = seen["cmd"]
        self.assertIn("--via", cmd)
        self.assertEqual(cmd[cmd.index("--via") + 1], "cdp")
        self.assertIn("sync_longtail.py", " ".join(cmd))
        self.assertIn("aliyun", cmd)

    def test_upload_passes_pack_file(self):
        """2026-12-19：建稿必须读与过闸/发表同一份 pack，别落到 drafts/wechat 老母版。"""
        seen = {}

        def fake_call(cmd, **kw):
            seen["cmd"] = cmd
            return 0

        P.subprocess.call = fake_call
        fd, p = tempfile.mkstemp(suffix=".md", prefix="pack_")
        os.close(fd)
        try:
            self.assertEqual(
                P.upload_remote("tencentcloud", "demo", dry=False, pack=p), 0)
        finally:
            try:
                os.remove(p)
            except OSError:
                pass
        cmd = seen["cmd"]
        self.assertIn("--file", cmd)
        self.assertEqual(cmd[cmd.index("--file") + 1], p)

    def test_upload_dry_never_spawns(self):
        def boom(*a, **kw):
            raise AssertionError("干跑居然真的执行了上传")
        P.subprocess.call = boom
        self.assertEqual(P.upload_remote("tencentcloud", "demo", dry=True), 0)


class MissingPack(unittest.TestCase):
    """2026-11-07：腾讯云显式 --case 指定未写稿的 AI case 时崩 TypeError。"""

    def test_缺稿时抛明确错误而不是TypeError(self):
        with self.assertRaises(SystemExit) as cm:
            P.build_cmd("tencentcloud", "no-such-case", None, True)
        self.assertIn("缺稿件", str(cm.exception))
        self.assertIn("no-such-case", str(cm.exception))

    def test_无稿时十闸逐条给结论而不是崩(self):
        rows = P.run_gates("tencentcloud", "no-such-case", None)
        self.assertEqual(len(rows), len(P.GATES["tencentcloud"]))
        self.assertFalse([r for r in rows if r["gate"] == "draft"][0]["ok"])
        self.assertTrue(all("detail" in r for r in rows))


class ContentGateReadFailure(unittest.TestCase):
    """「正文读不到」不许判成「干净」—— 2026-12-04 实证的假绿。

    改前 `_gate_link` / `_gate_template` 对不存在的路径都返回
    `(True, "干净")` / `(True, "形态干净")`：`LH.scan("")` 与
    `scan_content("")` 命中 0 条，于是「没检查过」被盖上「干净」的章。

    目录产物（头条/小红书/B站的二版）确实静态取不到正文，这条要保留；
    但它必须说「闸未生效」，不能冒充「干净」。
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_link_读不到判失败(self):
        ok, why = P._gate_link("wechat", "c", os.path.join(self.dir, "nope.md"))
        self.assertFalse(ok)
        self.assertIn("未生效", why)

    def test_template_读不到判失败(self):
        ok, why = P._gate_template("wechat", "c", os.path.join(self.dir, "nope.md"))
        self.assertFalse(ok)
        self.assertIn("未生效", why)

    def test_link_pack为空判失败(self):
        ok, _ = P._gate_link("wechat", "c", None)
        self.assertFalse(ok)

    def test_空目录产物判失败(self):
        """空目录 = 产物残缺，「没有正文」不是放行理由（2026-12-04 收紧）。"""
        ok, why = P._gate_link("toutiao", "c", self.dir)
        self.assertFalse(ok)
        self.assertIn("未生效", why)

        ok, why = P._gate_template("toutiao", "c", self.dir)
        self.assertFalse(ok)
        self.assertIn("未生效", why)

    def test_目录产物有正文就真扫(self):
        """头条 `article.html` / 小红书 `note.json` 都能读，必须真扫。

        改前 `_gate_template` 对目录整条 return「未生效」，这三个平台的内容
        形态闸从来没验过一个字；`_gate_tt` 更是 `scan("")` 命中 0 打印「干净」。
        """
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "article.html"), "w", encoding="utf-8") as f:
            f.write("<p>我去核了一遍：这条内部注记不该发出去。</p>")
        ok, why = P._gate_tt("toutiao", "c", d)
        self.assertFalse(ok)
        self.assertIn("内部核验", why)
        ok, why = P._gate_template("toutiao", "c", d)
        self.assertFalse(ok)
        self.assertIn("内部核验", why)

        d2 = tempfile.mkdtemp()
        with open(os.path.join(d2, "note.json"), "w", encoding="utf-8") as f:
            f.write('{"title": "干净标题", "body": "正文一段，没有推广痕迹。"}')
        self.assertTrue(P._gate_link("xhs", "c", d2)[0])
        self.assertTrue(P._gate_template("xhs", "c", d2)[0])

    def test_正常md仍然判干净(self):
        p = os.path.join(self.dir, "a.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# 标题\n正文一段，没有推广痕迹。\n")
        self.assertTrue(P._gate_link("wechat", "c", p)[0])
        self.assertTrue(P._gate_template("wechat", "c", p)[0])

    def test_读到正文后照常走扫描(self):
        """防线不能把「读到了」也拦掉：读成功就照旧交给扫描器。"""
        p = os.path.join(self.dir, "b.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# 标题\n正文。\n")
        with mock.patch.object(P.LH, "scan", return_value=[("某推广痕迹", 1)]) as m:
            ok, why = P._gate_link("wechat", "c", p)
        self.assertFalse(ok)
        self.assertIn("推广痕迹", why)
        m.assert_called_once()


class ObservedGatesTightened(unittest.TestCase):
    """#308 列为「观察项」的几条，2026-12-04 按用户要求一起收紧。

    共同的错误形状：**闸没生效 / 没取到判据 → 返回 True**，日志里是绿色 ✓。
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    # ---- ② 产物不是 md：公式闸 / CSDN 规范闸
    def test_katex_非md判失败(self):
        p = os.path.join(self.dir, "a.html")
        with open(p, "w", encoding="utf-8") as f:
            f.write("<p>x</p>")
        ok, why = P._gate_katex("csdn", "c", p)
        self.assertFalse(ok, "产物换 html 时「跳过」= 这道闸消失")
        self.assertIn("无法生效", why)

    def test_katex_没有产物判失败(self):
        self.assertFalse(P._gate_katex("csdn", "c", None)[0])
        self.assertFalse(P._gate_rules("csdn", "c", None)[0])

    def test_rules_非md判失败(self):
        p = os.path.join(self.dir, "a.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("x")
        ok, why = P._gate_rules("csdn", "c", p)
        self.assertFalse(ok)
        self.assertIn("无法生效", why)

    # ---- ③ 目录产物取不到标题
    def test_title_目录无标题判失败(self):
        ok, why = P._gate_title("toutiao", "c", self.dir)
        self.assertFalse(ok)
        self.assertIn("取不到标题", why)

    def test_title_目录读note_json标题(self):
        """小红书/ B站二版的标题在 note.json；改前只认 meta.json ⇒ 整批放行。"""
        with open(os.path.join(self.dir, "note.json"), "w", encoding="utf-8") as f:
            f.write('{"title": "1Lookup：一个 API 查电话邮箱"}')
        ok, why = P._gate_title("xhs", "c", self.dir)
        self.assertTrue(ok, why)
        self.assertIn("干净", why)

    def test_title_目录超上限仍然拦(self):
        with open(os.path.join(self.dir, "note.json"), "w", encoding="utf-8") as f:
            f.write('{"title": "%s"}' % ("长" * 80))
        self.assertFalse(P._gate_title("xhs", "c", self.dir)[0])

    # ---- ④ 体裁闸不许拿 case id 顶替
    def test_genre_正文读不到判失败(self):
        ok, why = P._gate_genre("tencentcloud", "some-money-case", None)
        self.assertFalse(ok)
        self.assertIn("无法生效", why)

    def test_genre_读得到h1照常判(self):
        p = os.path.join(self.dir, "a.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# 用 Go 重写调度器\n正文。\n")
        self.assertTrue(P._gate_genre("tencentcloud", "c", p)[0])

    # ---- ① 封面回读
    def test_cover_remote_模块不可用判失败(self):
        real = P.__dict__.get("_gate_cover_remote")
        with mock.patch.dict("sys.modules", {"cover_verify": None}):
            ok, why = real("wechat", "c", None)
        self.assertFalse(ok)
        self.assertIn("无法判", why)

    def test_cover_remote_有记录但证据失效判失败(self):
        fake = mock.MagicMock()
        fake.verify.return_value = {"state": "unknown", "evidence": "",
                                    "detail": "回读记录已 40 天 ⇒ 降级"}
        fake.get_record.return_value = {"state": "ok", "at": "2026-10-01"}
        with mock.patch.dict("sys.modules", {"cover_verify": fake}):
            ok, why = P._gate_cover_remote("csdn", "c", None)
        self.assertFalse(ok, "「以前读过、现在证据失效」不是首发")
        self.assertIn("旧证据", why)

    def test_cover_remote_从没读过只告警(self):
        fake = mock.MagicMock()
        fake.verify.return_value = {"state": "unknown", "evidence": "",
                                    "detail": "台账没有回读记录"}
        fake.get_record.return_value = {}
        with mock.patch.dict("sys.modules", {"cover_verify": fake}):
            ok, why = P._gate_cover_remote("csdn", "c", None)
        self.assertTrue(ok, "新稿首发本来就没有记录，不能拦")
        self.assertIn("首发", why)

    def test_cover_remote_不适用平台放行(self):
        fake = mock.MagicMock()
        fake.verify.return_value = {"state": "none", "evidence": "",
                                    "detail": "脚本不上封面"}
        with mock.patch.dict("sys.modules", {"cover_verify": fake}):
            ok, why = P._gate_cover_remote("wechat", "c", None)
        self.assertTrue(ok)
        self.assertIn("不适用", why)

    # ---- ⑧ 空闸表
    def test_空闸表不算通过(self):
        self.assertFalse(P._all_ok([]))
        self.assertTrue(P._all_ok([{"ok": True}]))

    def test_run_gates_闸表为空返回失败行(self):
        with mock.patch.dict(P.GATES, {"weird": []}):
            rows = P.run_gates("weird", "c", None)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["ok"])
        self.assertIn("空的", rows[0]["detail"])

    # ---- ⑤ 台账读不到：check_dupe 放行但标记，发布闸收紧
    def test_台账读不到时发布闸收紧(self):
        fake = {"ok": True, "level": "db-unknown", "hits": [],
                "detail": "台账打不开 ⇒ 判重只剩兜底"}
        with mock.patch.object(P.G, "check_dupe", return_value=fake):
            ok, why = P._gate_dedupe("wechat", "c", None)
        self.assertFalse(ok, "发布闸不能把「判重不完整」当通过")
        self.assertIn("--force", why)

    def test_台账读不到时force可放行(self):
        fake = {"ok": True, "level": "db-unknown", "hits": [],
                "detail": "台账打不开 ⇒ 判重只剩兜底"}
        with mock.patch.object(P.G, "check_dupe", return_value=fake):
            ok, why = P._gate_dedupe("wechat", "c", None, force=True)
        self.assertTrue(ok)
        self.assertIn("--force", why)


class SingleEntryContract(unittest.TestCase):
    """P1-2（2026-12-14）：唯一发布主线 = publish_one.py；runner/adapters 软退役。

    钉两件事：
    1. 除白名单外，任何 `scripts/*.py` 不得再 import `multiplatform.runner` /
       `multiplatform.adapters` —— 防止又长出一个批量编排入口；
    2. 三个退役文件头部都写着「唯一发布主线 / publish_one.py / 软退役」，
       不许悄悄删掉声明（真要删功能，先改这里）。
    """

    ALLOW = {
        "publish_multi.py",       # 遗留批量入口本身
        "test_multiplatform.py",  # 它的回归测试
        "_t_bili_parse.py",       # 2026-09 一次性探针，只读 adapters.get
    }
    RETIRED_FILES = ("publish_multi.py", "multiplatform/runner.py",
                     "multiplatform/adapters/__init__.py")

    def _imports(self, path):
        """AST 取所有 import 的模块名（含函数内延迟 import；相对 import 跳过）。"""
        import ast
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    mods.add(a.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
                for a in node.names:
                    mods.add(node.module + "." + a.name)
        return mods

    def test_只有白名单能引_runner_adapters(self):
        bad = []
        for fn in sorted(os.listdir(HERE)):
            if not fn.endswith(".py") or fn in self.ALLOW:
                continue
            mods = self._imports(os.path.join(HERE, fn))
            hit = sorted(m for m in mods
                         if m in ("multiplatform.runner", "multiplatform.adapters")
                         or m.startswith(("multiplatform.runner.",
                                          "multiplatform.adapters.")))
            if hit:
                bad.append("%s → %s" % (fn, ", ".join(hit)))
        self.assertEqual(bad, [],
                         "新代码不许再依赖软退役的 runner/adapters：%s" % bad)

    def test_退役声明在三个文件头部(self):
        for rel in self.RETIRED_FILES:
            with open(os.path.join(HERE, rel), encoding="utf-8") as f:
                head = f.read(4000)
            self.assertIn("唯一发布主线", head, "%s 缺退役声明" % rel)
            self.assertIn("publish_one.py", head, "%s 没指向唯一主线" % rel)
            self.assertIn("软退役", head, "%s 没标软退役" % rel)


class PostPublishMirrorGate(unittest.TestCase):
    """发表后自动拦截：与 pre-commit 第 6/7 道真值闸共用同一口径。"""

    def setUp(self):
        import ledger_mirror_check as MC
        self.MC = MC
        self._run = MC.run

    def tearDown(self):
        self.MC.run = self._run

    def test_零差异放行(self):
        self.MC.run = lambda *a, **kw: (0, [], [])
        self.assertEqual(P._check_mirror_after_publish("tencentcloud", "cod-dex"), 0)

    def test_漂移拦截返回失败且给修法(self):
        diffs = [{"scope": "yun_finalize", "case": "cod-dex",
                  "field": "tc_state", "old": "draft", "new": "published"}]
        self.MC.run = lambda *a, **kw: (1, diffs, [])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(
                P._check_mirror_after_publish("tencentcloud", "cod-dex"), 1)
        out = buf.getvalue()
        self.assertIn("文章可能已上线", out)
        self.assertIn("ledger_mirror_check.py --apply", out)

    def test_对账异常也拦截不许静默放行(self):
        def boom(*a, **kw):
            raise OSError("db 读不到")
        self.MC.run = boom
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(
                P._check_mirror_after_publish("tencentcloud", "cod-dex"), 1)
        self.assertIn("异常", buf.getvalue())

    def test_钩子与依赖清单已挂接(self):
        hook = open(os.path.join(HERE, "..", ".githooks", "pre-commit"),
                    encoding="utf-8").read()
        self.assertIn("scripts/ledger_mirror_check.py --check", hook)
        self.assertIn("闸 6/7 未过：腾讯云 JSON 镜像", hook)
        ih = open(os.path.join(HERE, "install_hooks.py"),
                  encoding="utf-8").read()
        self.assertIn('"ledger_mirror_check.py"', ih)


if __name__ == "__main__":
    unittest.main(verbosity=2)
