#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台停发闸单一源判据测试（只读，不写台账）。

两级闸：
  * PAUSED_PLATFORMS（2026-12-26 用户明确开源中国从自动排期暂缓）：只摘除
    自动排期，不删平台登记、不挡手动 `--platform oschina`。
  * RETIRED_PLATFORMS（2026-12-28 用户明确「思否已经停了，不要再发了」）：
    自动排期永不选 + 显式 `--platform segmentfault` / longtail_publish /
    segmentfault_cdp_publish / sync_longtail 一律拒绝（真正的停发）。

跑法：python -X utf8 scripts/test_paused_platforms.py
"""

import contextlib
import io
import json
import unittest

from _bootstrap import DATA, ROOT, SCRIPTS  # noqa: F401

import publish_slot as S       # noqa: E402
import publish_one as P        # noqa: E402


class PausedPlatforms(unittest.TestCase):
    def test_paused_set_and_registry_intact(self):
        self.assertIn("oschina", S.PAUSED_PLATFORMS)
        # 2026-12-28：思否永久停发，登记保留（13 入口不变）但任何路径都不许发
        self.assertIn("segmentfault", S.RETIRED_PLATFORMS)
        self.assertTrue(S.retired_reason("segmentfault"))
        all_keys = [k for k, _ in S.PLATFORMS]
        self.assertIn("oschina", all_keys)          # 登记还在，不是删平台
        self.assertIn("segmentfault", all_keys)     # 同上：停发≠从表里删
        self.assertEqual(len(all_keys), 13)         # 十三入口不变

    def test_scheduled_platforms_excludes_paused(self):
        got = [k for k, _ in S.scheduled_platforms()]
        skipped = S.PAUSED_PLATFORMS | set(S.RETIRED_PLATFORMS)
        want = [k for k, _ in S.PLATFORMS if k not in skipped]
        self.assertEqual(got, want)
        self.assertNotIn("oschina", got)
        self.assertNotIn("segmentfault", got)
        self.assertEqual(len(got), 11)

    def test_explicit_platform_still_selectable(self):
        got = [k for k, _ in S.scheduled_platforms(["oschina"])]
        self.assertEqual(got, ["oschina"])
        rows = S.report(["oschina"], "2026-12-26")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["platform"], "oschina")
        # 永久停发平台即使显式点名字，decide 也只回「不发」+ 停发原因
        rows = S.report(["segmentfault"], "2026-12-28")
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["kind"])
        self.assertIn("retired", rows[0])
        self.assertIn("永久停发", rows[0]["reason"])

    def test_default_report_and_gaps_exclude_paused(self):
        rows = S.report(day="2026-12-26")
        names = [r["platform"] for r in rows]
        self.assertNotIn("oschina", names)
        self.assertNotIn("segmentfault", names)
        gaps = S.outstanding_no_draft("2026-12-26")
        gnames = [g["platform"] for g in gaps]
        self.assertNotIn("oschina", gnames)
        self.assertNotIn("segmentfault", gnames)

    def test_publish_one_plan_and_all_exclude_paused(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            P.plan(day="2026-12-26", as_json=True)
        rows = json.loads(buf.getvalue())
        names = [r["platform"] for r in rows]
        self.assertNotIn("oschina", names)
        self.assertNotIn("segmentfault", names)

        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            P.plan(day="2026-12-26", platforms=["oschina"], as_json=True)
        explicit = json.loads(buf2.getvalue())
        self.assertEqual([r["platform"] for r in explicit], ["oschina"])

        buf3 = io.StringIO()
        with contextlib.redirect_stdout(buf3):
            P.plan(day="2026-12-26", platforms=["segmentfault"], as_json=True)
        retired = json.loads(buf3.getvalue())
        self.assertEqual([r["platform"] for r in retired], ["segmentfault"])
        self.assertIsNone(retired[0]["kind"])
        self.assertIn("永久停发", retired[0]["reason"])

    def test_manual_platform_choice_still_open(self):
        # 过审后仍可单点补发：--platform choices 取自全量 PLATFORMS
        choices = [k for k, _ in S.PLATFORMS]
        self.assertIn("oschina", choices)
        self.assertEqual(P.LONGTAIL_PLATFORMS.count("oschina"), 1)

    def test_retired_platform_refused_even_explicit(self):
        """「不要再发了」：显式 --platform segmentfault 也在 run() 入口硬拒。"""
        with self.assertRaises(SystemExit) as cm:
            P.run("segmentfault")
        self.assertIn("永久停发", str(cm.exception))
        # 命令行入口同样前置拒绝（不先跑审核复核/连浏览器）
        with self.assertRaises(SystemExit) as cm2:
            P.main(["--platform", "segmentfault", "--yes"])
        self.assertIn("永久停发", str(cm2.exception))

    def test_longtail_wrapper_and_sync_refuse_retired(self):
        import longtail_publish as LP
        with self.assertRaises(SystemExit) as cm:
            LP._publisher_cmd("segmentfault", "demo.md")
        self.assertIn("永久停发", str(cm.exception))
        with self.assertRaises(SystemExit):
            LP.main(["--case", "demo", "--platform", "segmentfault",
                     "--file", "demo.md", "--dry"])
        import sync_longtail as SY
        self.assertNotIn("segmentfault", SY.DEFAULT_PLATFORMS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
