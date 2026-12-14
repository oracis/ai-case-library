#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：来源元叙述闸（2026-12-13 用户「碰见就改掉，做个闸」）。

钉死：
  1. meta_scrub 单一源：scan 判据 / scrub 改写；
  2. 不变量：scrub 后 scan 归零（否则闸会反复命中）；
  3. 数字保留：删元叙述不动数字；
  4. HTML 注释里的来源句保留（MEMORY #30）；
  5. 概念讲解（「快照时点」小标题）不被误删；
  6. 发布前闸 _scrub_pack_before_publish 写回 md/html/note.json；
  7. 已发布 out/ 不被批量清理脚本触碰。
"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import meta_scrub as MS           # noqa: E402
import publish_one as PO          # noqa: E402


class TestScanScrub(unittest.TestCase):
    def test_用户点名句被改掉(self):
        c, h = MS.scrub("记到这里。Demo 的数字是带时点的快照，不是现值；要引用最好回源核一遍。")
        self.assertGreater(h, 0)
        self.assertNotIn("不是现值", c)
        self.assertIn("回源", c)

    def test_快照时点枚举句被改掉(self):
        c, h = MS.scrub("到 2026-10-14 的快照时点，支付网关直读数据为：MRR $301，是快照而不是现值。")
        self.assertNotIn("快照时点", c)
        self.assertNotIn("不是现值", c)
        self.assertIn("$301", c)

    def test_verification标签被清(self):
        c, h = MS.scrub("MRR $301（verification=stripe）。")
        self.assertNotIn("verification", c)
        self.assertIn("$301", c)

    def test_scrub后scan归零_存量全库(self):
        """核心不变量：命中→改写→归零。用真实草稿全库验，防规则漂移。"""
        from pathlib import Path
        n = 0
        for fp in Path(os.path.join(ROOT, "drafts")).rglob("*.md"):
            try:
                t = fp.read_text(encoding="utf-8")
            except Exception:
                continue
            if not MS.scan(t):
                continue
            n += 1
            c, _ = MS.scrub(t)
            self.assertEqual(MS.scan(c), [], "%s scrub 后仍命中" % fp)
        self.assertGreater(n, 10, "全库一条都没命中，判据可能失效")

    def test_数字全部保留(self):
        import re
        t = "MRR $7,306（TrustMRR 从支付网关直读，2026-10-14 同步）、近 30 天收入 $19,349。"
        c, _ = MS.scrub(t)
        for num in ("$7,306", "$19,349"):
            self.assertIn(num, c)

    def test_html注释里的来源保留(self):
        t = "<!-- 核对用来源：TrustMRR（快照 2026-10-14）。 -->\n正文干净，MRR $301。"
        c, h = MS.scrub(t)
        self.assertEqual(h, 0)
        self.assertIn("核对用来源", c)

    def test_概念讲解不误删(self):
        t = "3. **快照时点**。支付数据是持续变化的，榜单数字必须标清取数时间。"
        c, h = MS.scrub(t)
        self.assertIn("快照时点", c)
        self.assertIn("标清取数时间", c)


class TestPublishGate(unittest.TestCase):
    def test_md产物写回(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "a.md")
            open(fp, "w", encoding="utf-8").write(
                "# 标题\n\nMRR $301，是快照不是现值。17 个订阅。\n")
            hits = PO._scrub_pack_before_publish(fp)
            self.assertGreater(hits, 0)
            txt = open(fp, encoding="utf-8").read()
            self.assertNotIn("不是现值", txt)
            self.assertIn("$301", txt)
            self.assertIn("17 个订阅", txt)

    def test_note_json写回只改body(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "note.json")
            d = {"title": "标题", "body": "MRR $301，是快照不是现值。",
                 "remote_id": "abc123"}
            json.dump(d, open(fp, "w", encoding="utf-8"), ensure_ascii=False)
            hits = PO._scrub_pack_before_publish(fp)
            self.assertGreater(hits, 0)
            out = json.load(open(fp, encoding="utf-8"))
            self.assertNotIn("不是现值", out["body"])
            self.assertEqual(out["remote_id"], "abc123")   # 别的字段不动

    def test_干净产物不动(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "a.md")
            body = "# 标题\n\nMRR $301 来自 17 个订阅。\n"
            open(fp, "w", encoding="utf-8").write(body)
            self.assertEqual(PO._scrub_pack_before_publish(fp), 0)
            self.assertEqual(open(fp, encoding="utf-8").read(), body)

    def test_已发布out目录不在批量清理范围(self):
        """CLI 批量脚本只扫 drafts/，不碰 out/。"""
        src = open(os.path.join(ROOT, "scripts", "meta_scrub.py"), encoding="utf-8").read()
        self.assertIn('drafts = os.path.join(root, "drafts")', src)
        self.assertNotIn('os.walk(os.path.join(root, "out"))', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
