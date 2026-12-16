#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""repair_manifest_fields.py 的隔离回归锁（2026-12-16，P1）。

纯函数 merge()/lost_keys() 是修「状态机整本落盘洗掉字段」的核心判据，
此前零测试。这里用临时文件 + mock 钉死：
  · 状态真变 ⇒ 采纳新状态字段，但保留 HEAD 旧记录的多余字段（不洗掉 remote_id）；
  · 状态没变 ⇒ 保留 HEAD 原记录（不制造 at/标题的假 diff）；
  · db 只补缺失字段，绝不覆盖已有值；
  · 整条新增 / error 清理 / lost_keys 报警；
  · --go 写盘前必须有备份，且备份内容是写盘前原样。

全程不碰真 ledger.db、不碰真 publish_manifest.json、不调 git。
"""
import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import repair_manifest_fields as R  # noqa: E402


def _rec(state="draft", **kw):
    d = {"state": state, "at": "2026-01-01 00:00", "title": "t",
         "attempt": 1, "remote_id": "", "url": "", "draft_id": ""}
    d.update(kw)
    return d


class TestMerge(unittest.TestCase):
    def test_state_advanced_keeps_head_extra_fields(self):
        """状态真变：采纳新 state/at/title，旧记录的多余字段一个不丢。"""
        base = {"c": {"p": _rec(state="draft", remote_id="rid-old", note="keep")}}
        cur = {"c": {"p": _rec(state="published", at="2026-02-01 00:00",
                              title="new-title")}}
        out, advanced, added, filled = R.merge(base, cur, {})
        self.assertEqual(advanced, [("c", "p", "draft", "published")])
        self.assertEqual(added, [])
        got = out["c"]["p"]
        self.assertEqual(got["state"], "published")
        self.assertEqual(got["at"], "2026-02-01 00:00")
        self.assertEqual(got["title"], "new-title")
        self.assertEqual(got["remote_id"], "rid-old", "旧 remote_id 被洗掉了")
        self.assertEqual(got["note"], "keep", "旧 note 被洗掉了")

    def test_state_unchanged_keeps_head_record(self):
        """状态没变：完全保留 HEAD 记录，不让 cur 的 at/url 制造假 diff。"""
        base = {"c": {"p": _rec(state="published", at="2026-01-01", url="u-head")}}
        cur = {"c": {"p": _rec(state="published", at="2026-03-01", url="u-cur")}}
        out, advanced, added, _ = R.merge(base, cur, {})
        self.assertEqual((advanced, added), ([], []))
        got = out["c"]["p"]
        self.assertEqual(got["at"], "2026-01-01")
        self.assertEqual(got["url"], "u-head")

    def test_added_record_from_current(self):
        """整条新增（HEAD 无、工作区有）必须采纳。"""
        out, advanced, added, _ = R.merge({}, {"c": {"p": _rec(state="published")}}, {})
        self.assertEqual(added, [("c", "p", "published")])
        self.assertEqual(advanced, [])
        self.assertEqual(out["c"]["p"]["state"], "published")

    def test_db_fills_only_missing_fields(self):
        """db 真值只补空缺，绝不覆盖 HEAD 已有值（红线 #22 db 为真值）。"""
        row = {"remote_id": "rid", "url": "http://x", "draft_id": "did"}
        base = {"c": {"p": _rec(remote_id="", url="", draft_id="")}}
        out, _, _, filled = R.merge(base, {}, {("c", "p"): row})
        got = out["c"]["p"]
        self.assertEqual((got["remote_id"], got["url"], got["draft_id"]),
                         ("rid", "http://x", "did"))
        self.assertEqual(filled, 3)
        # 已有值不动
        base2 = {"c": {"p": _rec(remote_id="keep", url="", draft_id="")}}
        out2, _, _, filled2 = R.merge(base2, {}, {("c", "p"): row})
        self.assertEqual(out2["c"]["p"]["remote_id"], "keep")
        self.assertEqual(filled2, 2)

    def test_error_cleared_on_promote_but_kept_on_failure(self):
        """晋级成功清 error；failed/blocked 保留 error。"""
        base = {"c": {"p": _rec(state="draft", error="boom")}}
        ok, _, _, _ = R.merge(base, {"c": {"p": _rec(state="published")}}, {})
        self.assertNotIn("error", ok["c"]["p"])
        bad, _, _, _ = R.merge(base, {"c": {"p": _rec(state="failed")}}, {})
        self.assertEqual(bad["c"]["p"]["error"], "boom")

    def test_merge_does_not_mutate_inputs(self):
        """纯函数：入参不被原地改写（可重复重跑）。"""
        base = {"c": {"p": _rec(remote_id="rid", note="keep")}}
        cur = {"c": {"p": _rec(state="published")}}
        b0, c0 = copy.deepcopy(base), copy.deepcopy(cur)
        R.merge(base, cur, {})
        self.assertEqual(base, b0)
        self.assertEqual(cur, c0)


class TestLostKeys(unittest.TestCase):
    def test_detects_lost_keys(self):
        base = {"c": {"p": _rec(remote_id="rid", note="keep")}}
        out = {"c": {"p": {"state": "draft"}}}
        miss = R.lost_keys(base, out)
        self.assertIn(("c", "p", "remote_id"), miss)
        self.assertIn(("c", "p", "note"), miss)

    def test_clean_when_all_keys_present(self):
        base = {"c": {"p": _rec()}}
        self.assertEqual(R.lost_keys(base, {"c": {"p": _rec()}}), [])


class TestWriteWithBackup(unittest.TestCase):
    def test_go_creates_backup_before_write(self):
        """--go 写盘前必须留备份，且备份是写盘前的原样内容。"""
        base = {"c": {"p": _rec(state="draft")}}
        cur = {"c": {"p": _rec(state="published", at="2026-02-01 00:00")}}
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "manifest.json")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(cur, f, ensure_ascii=False)
            bak = path + ".bak-20261106-manifest"
            self.assertFalse(os.path.exists(bak))
            with mock.patch.object(R, "head_json", return_value=base), \
                 mock.patch.object(R, "db_rows", return_value={}), \
                 mock.patch.object(sys, "argv",
                                   ["repair", "--go", "--path", path]):
                rc = R.main()
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(bak), "--go 写盘前必须备份")
            with open(bak, encoding="utf-8") as f:
                self.assertEqual(json.load(f), cur, "备份必须是写盘前原样")
            with open(path, encoding="utf-8") as f:
                written = json.load(f)
            self.assertEqual(written["c"]["p"]["state"], "published")
            self.assertFalse(os.path.exists(path + ".tmp"), "tmp 应被 os.replace 消费")


if __name__ == "__main__":
    unittest.main()
