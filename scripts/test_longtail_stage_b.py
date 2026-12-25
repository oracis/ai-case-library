#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段 B：长尾三平台（开源中国 / 思否 / 51CTO）并入主排期的单一源回归锁。

依据 `docs/LONGTAIL_EXPANSION_PLAN.md` §3。锁的是「单一源一致」而不是
「能不能连上浏览器」：任何一处平台表漏登记、lane 登记错浏览器、
发布命令没指到统一薄封装、回读/封面判据缺失，都必须在这里当场转红。

跑法：`cd scripts && python -X utf8 -m unittest test_longtail_stage_b -v`
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import cover_verify as CV                # noqa: E402
import gen_case_drafts as GCD            # noqa: E402
import gen_platform_md as GM             # noqa: E402
import longtail_publish as LP            # noqa: E402
import platform_style as PS              # noqa: E402
import platform_tone as TONE             # noqa: E402
import publish_guard as G                # noqa: E402
import publish_one as P                  # noqa: E402
import publish_parallel as PP            # noqa: E402
import publish_slot as S                 # noqa: E402

LONGTAIL = ("oschina", "segmentfault", "51cto")
ALL13 = tuple(k for k, _ in S.PLATFORMS)


class TestRegistry(unittest.TestCase):
    """档期 / 并行 / 闸表 / 回读判据四张主表必须同时覆盖 13 平台。"""

    def test_publish_slot_thirteen_platforms(self):
        self.assertEqual(len(ALL13), 13)
        self.assertEqual(len(set(ALL13)), 13)
        for p in LONGTAIL:
            self.assertIn(p, dict(S.PLATFORMS), "%s 没进档期 PLATFORMS" % p)
            self.assertEqual(S.DAILY_QUOTA[p], 1, "%s 保守配额必须是 1" % p)
            self.assertEqual(S.PACK[p], ("drafts/newbatch/%s" % p, "md"))
            self.assertIn(p, S.MD_FILE_PLATFORMS)
            self.assertIn(p, S.READERS)

    def test_parallel_lane_shares_9333_profile(self):
        """三家登录态都在 chrome-oschina-profile 9333 ⇒ 必须同 lane 串行。"""
        for p in LONGTAIL:
            self.assertEqual(PP.LANE_OF[p], "cdp:9333", "%s 没登记到 9333 lane" % p)
        self.assertIn("cdp:9333", PP.LANE_ORDER)
        self.assertIn("cdp:9333", PP.LANE_NOTE)
        groups = dict(PP.lanes_for([p for p in PP.LANE_OF]))
        self.assertEqual(groups["cdp:9333"], list(LONGTAIL))

    def test_publish_one_tables_complete(self):
        for p in LONGTAIL:
            self.assertEqual(P.TERMINAL[p], "published")
            self.assertIn(p, P.GATES, "%s 无闸表＝裸奔" % p)
            self.assertIn(p, P.VERIFY_HINT, "%s 无回读判据" % p)
            self.assertIn(p, P.GAME_FILE, "%s 缺游戏仓平台稿映射" % p)
            self.assertIn(p, P.GEN_PLATFORMS)
            for gate in ("dedupe", "draft", "link", "title", "template",
                         "preflight", "cover", "cover_remote"):
                self.assertIn(gate, P.GATES[p], "%s 缺 %s 闸" % (p, gate))
        self.assertEqual(list(P.GATES), list(P.TERMINAL))
        self.assertEqual(list(P.TERMINAL), list(ALL13))

    def test_build_cmd_points_to_unified_wrapper(self):
        path = os.path.join(ROOT, "drafts", "newbatch", "oschina", "demo.md")
        for p in LONGTAIL:
            cmd = " ".join(P.build_cmd(p, "demo-case", path, True))
            self.assertIn("longtail_publish.py", cmd, "%s 没指向统一薄封装" % p)
            self.assertIn("--platform " + p, cmd)
            self.assertIn("--case demo-case", cmd)
            self.assertIn("--file", cmd)
            self.assertIn("--yes", cmd)
            self.assertNotIn("--dry", cmd)
            dry = " ".join(P.build_cmd(p, "demo-case", path, False))
            self.assertIn("--dry", dry, "%s 干跑未带 --dry" % p)

    def test_gen_case_drafts_section_slots_complete(self):
        import gen_case_drafts as GCD
        for p in P.GEN_PLATFORMS:
            self.assertIn(p, GCD.SECTION_SLOTS,
                          "--gen 平台 %s 缺 SECTION_SLOTS（llm_sections 会 KeyError）" % p)
            self.assertGreaterEqual(GCD.SECTION_SLOTS[p], 3)
            rows = GCD.fallback_sections({"name": "Demo"}, p)
            self.assertEqual(len(rows), GCD.SECTION_SLOTS[p])

    def test_guard_tables_complete(self):
        for p in LONGTAIL:
            self.assertIn(p, G.TECH_PLATFORMS, "%s 未启用 strict 合规闸" % p)
            self.assertIn(p, G.COVER_REQUIRED)
            self.assertIn(p, G.TITLE_MAX)
            # 阶段 A 未实测到 `$` 被这三家吃成公式，不误加 KaTeX 闸
            self.assertNotIn(p, G.KATEX_PLATFORMS)


class TestToneAndCoverage(unittest.TestCase):
    """调性规范、生成器、封面能力表同步覆盖三家。"""

    def test_tone_profiles_and_generators(self):
        for p in LONGTAIL:
            self.assertIn(p, TONE.TONE, "%s 缺 TONE" % p)
            self.assertIn(p, TONE.TEXT_PLATFORMS, "%s 缺 TEXT_PLATFORMS" % p)
            self.assertIn(p, GM.BUILDERS, "gen_platform_md 未覆盖 %s" % p)
            self.assertIn(p, GCD.PLATFORMS, "gen_case_drafts 未覆盖 %s" % p)
            self.assertIn(p, GCD.TITLE_HINT, "%s 缺标题口径" % p)
            for k in ("voice", "title_style", "opening", "sections",
                      "closing", "forbid", "limit"):
                self.assertIn(k, TONE.TONE[p], "%s 缺 TONE.%s" % (p, k))
            # 技术平台标题带金额必须体检判红
            self.assertIn("技术平台标题带金额",
                          TONE.tone_issues(p, "月入 $7,306 的产品", "正文"))
        sk = TONE.skeletons()
        vals = [sk[p] for p in TONE.TEXT_PLATFORMS]
        self.assertEqual(len(set(vals)), len(vals), "文本平台骨架不能重复")

    def test_cover_cap_not_unknown(self):
        """三家无独立线上封面字段 ⇒ 明确 none，不许用 unknown 蒙混。"""
        for p in LONGTAIL:
            self.assertIn(p, CV.CAP)
            self.assertEqual(CV.CAP[p]["mode"], "none")
            self.assertIsNone(CV.CAP[p]["probe"])
            self.assertEqual(CV.verify(p, "demo")["state"], "none")

    def test_oschina_rules_linked_to_style_single_source(self):
        """OSCHINA 官方发稿规范（h2 起/代码块/零外链）单一源必须可用。"""
        bad = PS.oschina_rules_issues("标题", "## 小节\n\n只有文字没有代码块。\n")
        self.assertTrue(bad)
        self.assertEqual(PS.profile("oschina")["mode"], "markdown")


class TestUnifiedWrapper(unittest.TestCase):
    """统一薄封装 `longtail_publish.py` 的离线契约。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ltb_")
        self.md = os.path.join(self.dir, "demo.md")
        para = ("客户端与服务器共享同一套状态结构时，协议字段一旦增加，"
                "两侧的反序列化边界就会同时漂移；把世界状态拆成独立 crate 后，"
                "可以由构建顺序显式约束依赖关系。") * 30
        with open(self.md, "w", encoding="utf-8", newline="\n") as f:
            f.write("# 用 Rust 拆分客户端与服务器的职责边界\n\n"
                    "## 问题怎么复现\n\n" + para +
                    "\n\n```rust\nfn main() {}\n```\n")

    def tearDown(self):
        for f in os.listdir(self.dir):
            os.remove(os.path.join(self.dir, f))
        os.rmdir(self.dir)

    def test_wrapper_contract(self):
        self.assertEqual(LP.PLATFORMS, LONGTAIL)
        self.assertEqual(LP.PORT, 9333)
        # 干跑不碰浏览器、不写台账
        self.assertEqual(LP.main(["--case", "demo", "--platform", "oschina",
                                  "--file", self.md, "--dry"]), 0)
        # 红线 #14：未 --yes 不许真发
        with self.assertRaises(SystemExit):
            LP.main(["--case", "demo", "--platform", "oschina", "--file", self.md])

    def test_readback_rejects_shell_and_review_banner(self):
        url = "https://my.oschina.net/u/9772446/blog/19852185"
        title = "用 Rust 拆分客户端与服务器的职责边界"
        probe = "客户端与服务器共享同一套状态结构时"
        with mock.patch.object(LP, "_post_row", return_value={}):
            # 壳页：标题命中＋导航超过 300 字，但正文探针不命中
            shell = "<html><title>%s</title><body>%s</body></html>" % (
                title, "导航 关于 登录 注册 " * 60)
            with mock.patch.object(LP, "_fetch_public", return_value=shell):
                v = LP.readback("oschina", "demo", title, url, probe=probe)
                self.assertEqual(v["state"], "auditing")
                self.assertFalse(v["ok"])
            # 驳回横幅
            banner = "<html><title>%s</title><body>%s 未通过 疑似违规或敏感信息</body></html>" % (
                title, probe + "工程细节" * 60)
            with mock.patch.object(LP, "_fetch_public", return_value=banner):
                v = LP.readback("oschina", "demo", title, url, probe=probe)
                self.assertEqual(v["state"], "auditing")
            # 真正公开页
            good = "<html><title>%s</title><body>%s %s</body></html>" % (
                title, probe, "工程细节" * 80)
            with mock.patch.object(LP, "_fetch_public", return_value=good):
                v = LP.readback("oschina", "demo", title, url, probe=probe)
                self.assertTrue(v["ok"])
                self.assertEqual(v["state"], "published")
                self.assertEqual(v["remote_id"], "19852185")

    def test_auditing_never_writes_published_at(self):
        """红线 #19：auditing 行不得带 published_at（upsert 会自动补 now）。"""
        import sqlite3
        import db
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE cases (id TEXT PRIMARY KEY, type TEXT, status TEXT, "
                     "updated_at TEXT, created_at TEXT)")
        conn.execute("CREATE TABLE platform_posts (case_id TEXT, platform TEXT, state TEXT, "
                     "title TEXT, remote_id TEXT, url TEXT, published_at TEXT, note TEXT, "
                     "updated_at TEXT)")
        with mock.patch.object(db, "get_conn", return_value=conn), \
             mock.patch.object(db, "close_conn", side_effect=lambda: None), \
             mock.patch.object(LP.db, "_now", return_value="2026-12-25 14:00:00"), \
             mock.patch.object(LP, "_post_row", return_value={}), \
             mock.patch.object(LP, "port_alive", return_value=True), \
             mock.patch.object(LP.subprocess, "call", return_value=0), \
             mock.patch.object(LP, "readback", return_value={
                 "ok": False, "state": "auditing", "url": "", "remote_id": "",
                 "detail": "待审核"}):
            # 回读未过 ⇒ 返回 1（不宣称成功），但台账已 safely 落 auditing
            self.assertEqual(LP.main(["--case", "demo", "--platform", "51cto",
                                      "--file", self.md, "--yes"]), 1)
        row = dict(conn.execute("SELECT * FROM platform_posts").fetchone())
        self.assertEqual(row["state"], "auditing")
        self.assertIsNone(row["published_at"], "auditing 行不许写 published_at")


if __name__ == "__main__":
    unittest.main(verbosity=2)
