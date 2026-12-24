#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`ledger_mirror_check.py` 契约回归：全字段一次扫完、幂等、不碰历史留证。"""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest

import ledger_mirror_check as M


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mirror_check_")
        self.db = os.path.join(self.dir, "ledger.db")
        self.yun = os.path.join(self.dir, "yun_finalize.json")
        self.pm = os.path.join(self.dir, "publish_manifest.json")
        con = sqlite3.connect(self.db)
        con.execute("""CREATE TABLE platform_posts (
            case_id TEXT, platform TEXT, state TEXT, remote_id TEXT,
            draft_id TEXT, published_at TEXT, updated_at TEXT)""")
        con.commit()
        con.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def add_row(self, cid, state="published", remote="", draft="",
                pub="2026-12-23 16:45:31", upd="2026-12-23 16:50:00"):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO platform_posts VALUES (?,?,?,?,?,?,?)",
                    (cid, "tencentcloud", state, remote, draft, pub, upd))
        con.commit()
        con.close()

    def write_json(self, path, obj, indent=2, newline="\n"):
        text = json.dumps(obj, ensure_ascii=False, indent=indent) + "\n"
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text.replace("\n", newline))

    def read_json(self, path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)


class TestContract(_Fixture):
    def test_零差异幂等且不写盘(self):
        self.add_row("cod-dex", remote="2819109", draft="368223")
        self.write_json(self.yun, {"cod-dex": {
            "tc_state": "published", "tc_state_at": "2026-12-23 16:45:31",
            "tc_article": "2819109", "tc_draft": "368223"}})
        self.write_json(self.pm, {"cod-dex": {"tencentcloud": {
            "state": "published", "remote_id": "2819109",
            "draft_id": "368223"}}})
        mtime = os.path.getmtime(self.yun)
        self.assertEqual(M.run(self.db, self.yun, self.pm)[0], 0)
        self.assertEqual(M.run(self.db, self.yun, self.pm, apply=True)[0], 0)
        self.assertEqual(mtime, os.path.getmtime(self.yun))

    def test_六字段漂移一次修完且幂等(self):
        self.add_row("cod-dex", remote="2819109", draft="368223",
                     pub="2026-12-23 16:45:31")
        self.write_json(self.yun, {"cod-dex": {
            "tc_state": "draft", "tc_state_at": "2026-12-23 16:40",
            "tc_article": "2774554", "tc_draft": "338752"}})
        self.write_json(self.pm, {"cod-dex": {"tencentcloud": {
            "state": "draft_saved", "remote_id": "2774554",
            "draft_id": "338752"}}})
        rc, diffs, _ = M.run(self.db, self.yun, self.pm)
        self.assertEqual(rc, 1)
        self.assertEqual(len(diffs), 6)
        self.assertEqual(M.run(self.db, self.yun, self.pm, apply=True)[0], 0)
        y = self.read_json(self.yun)["cod-dex"]
        p = self.read_json(self.pm)["cod-dex"]["tencentcloud"]
        self.assertEqual(y["tc_state"], "published")
        self.assertEqual(y["tc_article"], "2819109")
        self.assertEqual(y["tc_draft"], "368223")
        self.assertEqual(y["tc_state_at"], "2026-12-23 16:40")  # 历史值不动
        self.assertEqual(p["state"], "published")
        self.assertEqual(p["remote_id"], "2819109")
        self.assertEqual(p["draft_id"], "368223")
        self.assertEqual(M.run(self.db, self.yun, self.pm, apply=True)[0], 0)

    def test_新建tc_state补一次时间戳且不新建manifest条目(self):
        self.add_row("klar", remote="2781011", draft="338080",
                     pub="2026-11-11 08:49:48")
        self.write_json(self.yun, {})
        self.write_json(self.pm, {"other": {"tencentcloud": {"state": "draft"}}})
        rc, diffs, _ = M.run(self.db, self.yun, self.pm)
        self.assertEqual(rc, 1)
        self.assertEqual(len(diffs), 4)  # tc_state / tc_article / tc_draft / tc_state_at
        self.assertEqual(M.run(self.db, self.yun, self.pm, apply=True)[0], 0)
        y = self.read_json(self.yun)["klar"]
        self.assertEqual(y["tc_state_at"], "2026-11-11 08:49")
        self.assertNotIn("klar", self.read_json(self.pm))

    def test_不动历史留证与非case顶层键(self):
        self.add_row("shipfast", remote="2772402", draft="338031",
                     pub="2026-10-30 12:50:00")
        self.write_json(self.yun, {
            "shipfast": {"tc_state": "published", "tc_article": "2772402",
                         "tc_draft": "338031", "tc_state_at": "2026-10-30 12:50:00",
                         "tc_note": "发表被拦，弹窗 article 2772404"},
            "tencentcloud": {"title": "Quake", "tc_state": "draft",
                             "tc_draft": "340965"}})
        self.write_json(self.pm, {"shipfast": {"tencentcloud": {
            "state": "published", "remote_id": "2772402", "draft_id": "338031",
            "error": "旧号 2772404"}}})
        rc, diffs, orphans = M.run(self.db, self.yun, self.pm, apply=True)
        self.assertEqual(rc, 0)
        self.assertEqual(diffs, [])
        self.assertEqual(orphans, [])  # 顶层 "tencentcloud" 属 NON_CASE_KEYS，直接排除
        y = self.read_json(self.yun)
        self.assertEqual(y["shipfast"]["tc_note"], "发表被拦，弹窗 article 2772404")
        self.assertEqual(y["shipfast"]["tc_state_at"], "2026-10-30 12:50:00")
        self.assertEqual(y["tencentcloud"]["tc_draft"], "340965")
        self.assertEqual(self.read_json(self.pm)["shipfast"]["tencentcloud"]["error"],
                         "旧号 2772404")

    def test_格式守卫拒绝非规范JSON不写盘(self):
        self.add_row("cod-dex", remote="2819109")
        self.write_json(self.yun, {"cod-dex": {"tc_state": "draft"}}, indent=1)
        self.write_json(self.pm, {})
        self.assertEqual(M.run(self.db, self.yun, self.pm, apply=True)[0], 2)
        self.assertEqual(self.read_json(self.yun)["cod-dex"]["tc_state"], "draft")

    def test_格式守卫拒绝CRLF(self):
        self.add_row("cod-dex", remote="2819109")
        self.write_json(self.yun, {"cod-dex": {"tc_state": "draft"}}, newline="\r\n")
        self.write_json(self.pm, {})
        self.assertEqual(M.run(self.db, self.yun, self.pm, apply=True)[0], 2)
        with open(self.yun, "rb") as f:
            self.assertIn(b"\r\n", f.read())


if __name__ == "__main__":
    unittest.main()
