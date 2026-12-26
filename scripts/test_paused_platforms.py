#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动排期暂缓平台单一源判据测试（只读，不写台账）。

2026-12-26 用户明确「开源中国从自动排期暂缓」：账号级风控、人工复审中。
暂缓只作用于**自动排期**（report / outstanding_no_draft / publish_one.plan /
publish_one --all），不删平台登记、不挡手动 `--platform oschina` 查询与补发。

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
        all_keys = [k for k, _ in S.PLATFORMS]
        self.assertIn("oschina", all_keys)          # 登记还在，不是删平台
        self.assertEqual(len(all_keys), 13)         # 十三入口不变

    def test_scheduled_platforms_excludes_paused(self):
        got = [k for k, _ in S.scheduled_platforms()]
        want = [k for k, _ in S.PLATFORMS if k not in S.PAUSED_PLATFORMS]
        self.assertEqual(got, want)
        self.assertNotIn("oschina", got)
        self.assertEqual(len(got), 12)

    def test_explicit_platform_still_selectable(self):
        got = [k for k, _ in S.scheduled_platforms(["oschina"])]
        self.assertEqual(got, ["oschina"])
        rows = S.report(["oschina"], "2026-12-26")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["platform"], "oschina")

    def test_default_report_and_gaps_exclude_paused(self):
        rows = S.report(day="2026-12-26")
        self.assertNotIn("oschina", [r["platform"] for r in rows])
        gaps = S.outstanding_no_draft("2026-12-26")
        self.assertNotIn("oschina", [g["platform"] for g in gaps])

    def test_publish_one_plan_and_all_exclude_paused(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            P.plan(day="2026-12-26", as_json=True)
        rows = json.loads(buf.getvalue())
        self.assertNotIn("oschina", [r["platform"] for r in rows])

        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            P.plan(day="2026-12-26", platforms=["oschina"], as_json=True)
        explicit = json.loads(buf2.getvalue())
        self.assertEqual([r["platform"] for r in explicit], ["oschina"])

    def test_manual_platform_choice_still_open(self):
        # 过审后仍可单点补发：--platform choices 取自全量 PLATFORMS
        choices = [k for k, _ in S.PLATFORMS]
        self.assertIn("oschina", choices)
        self.assertEqual(P.LONGTAIL_PLATFORMS.count("oschina"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
