#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 D ingest_cases 的隔离测试（临时库 + 临时镜像，不碰真台账）。"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ingest_cases as D  # noqa: E402


def _case(cid="new-1", name="Clean Name", **kw):
    """一条合法的新 case（含必填字段）。"""
    c = {"id": cid, "name": name, "status": "curated",
         "verification": "partial", "metrics": {"arr": 100, "headline": "h"}}
    c.update(kw)
    return c


class _Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ingest_case_")
        self.db_path = os.path.join(self.tmp, "ledger.db")
        self.mirror = os.path.join(self.tmp, "cases.json")
        self._old_env = os.environ.get("LEDGER_DB")
        os.environ["LEDGER_DB"] = self.db_path
        import db as DB
        import case_store as CS
        self.DB, self.CS = DB, CS
        self._old_mirror = CS.MIRROR
        CS.MIRROR = self.mirror
        self.conn = DB.get_conn()
        DB.export_cases_to_json(self.conn, self.mirror)

    def tearDown(self):
        self.DB.close_conn()
        self.CS.MIRROR = self._old_mirror
        if self._old_env is None:
            os.environ.pop("LEDGER_DB", None)
        else:
            os.environ["LEDGER_DB"] = self._old_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _add(self, cid, name="Old Case", metrics=None):
        row = {"id": cid, "name": name, "name_en": name, "one_liner": "one",
               "metrics": metrics if metrics is not None else {"mrr": 1},
               "verified_at": "2026-01-01", "updated_at": "2026-01-01"}
        self.DB.upsert_case(self.conn, row)
        self.conn.commit()
        self.DB.export_cases_to_json(self.conn, self.mirror)
        return row

    def _soft_delete(self, cid):
        self.conn.execute("UPDATE %s SET deleted=1 WHERE id=?" % self.DB.CASE_TABLE,
                          (cid,))
        self.conn.commit()
        self.DB.export_cases_to_json(self.conn, self.mirror)

    def _row(self, cid):
        self.conn.row_factory = sqlite3.Row
        r = self.conn.execute("SELECT * FROM %s WHERE id=?" % self.DB.CASE_TABLE,
                              (cid,)).fetchone()
        return dict(r) if r else None

    def _mirror(self):
        with open(self.mirror, encoding="utf-8") as f:
            return json.load(f)

    def _plan(self, cases, name="plan.json"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(cases, ensure_ascii=False))
        return p

    def _run(self, plan, apply=False):
        return D.run(plan, db_path=self.db_path, mirror_path=self.mirror, apply=apply)

    def _bak_files(self):
        return [f for f in os.listdir(self.tmp)
                if f.startswith("ledger_ingest_") or f.startswith("cases_ingest_")]


class TestIngestCases(_Env):
    def test_01_single_new_sync(self):
        """单条新增：db + 镜像同步，原 case 零漂移。"""
        self._add("old")
        before = self._mirror()
        plan = self._plan([{"id": "new", "name": "New Name", "status": "curated",
                            "verification": "partial", "metrics": {"arr": 100}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertIsNotNone(self._row("new"))
        node = next(c for c in self._mirror() if c["id"] == "new")
        self.assertEqual(node["metrics"], {"arr": 100})
        self.assertEqual(next(c for c in self._mirror() if c["id"] == "old"),
                         next(c for c in before if c["id"] == "old"))

    def test_02_batch_append_order(self):
        """批量 3 条：rowid 序追加在末尾、总数正确。"""
        self._add("old")
        plan = self._plan([_case("b1"), _case("b2"), _case("b3")])
        self.assertEqual(self._run(plan, apply=True), 0)
        ids = [c["id"] for c in self._mirror()]
        self.assertEqual(ids[-3:], ["b1", "b2", "b3"])
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(self._mirror()), len(ids))

    def test_03_existing_skipped_fresh_added(self):
        """混合清单：db 已存在的幂等跳过、新的照写（忠于原 oneoff 行为）。"""
        self._add("dup")
        before = self._mirror()
        plan = self._plan([_case("dup", name="Should Not Change"), _case("fresh")])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(next(c for c in self._mirror() if c["id"] == "dup"),
                         next(c for c in before if c["id"] == "dup"))
        self.assertIsNotNone(self._row("fresh"))
        self.assertEqual(self._row("dup")["name"], "Old Case")

    def test_04_existing_in_mirror_only_rejected(self):
        """db 无但镜像有（脱节）⇒ 拒绝，本工具不补建。"""
        with open(self.mirror, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps([_case("ghost")], ensure_ascii=False))
        plan = self._plan([_case("ghost")])
        self.assertEqual(self._run(plan, apply=True), 1)

    def test_05_soft_deleted_id_reuse_rejected(self):
        """软删 id 不许复用 ⇒ 拒绝。"""
        self._add("gone")
        self._soft_delete("gone")
        plan = self._plan([_case("gone")])
        self.assertEqual(self._run(plan, apply=True), 1)

    def test_06_duplicate_id_in_plan_rejected(self):
        """清单内 id 重复 ⇒ 结构错误拒绝。"""
        plan = self._plan([_case("x"), _case("x")])
        self.assertEqual(self._run(plan, apply=True), 1)

    def test_07_missing_required_rejected(self):
        """缺必填字段 ⇒ 拒绝整批。"""
        base = _case("ok")
        for key in ("name", "metrics", "status", "verification"):
            bad = dict(base)
            bad.pop(key)
            self.assertEqual(self._run(self._plan([bad]), apply=True), 1)

    def test_08_money_in_name_rejected(self):
        """展示名带金额 ⇒ 金额闸拒绝（PRD #183）。"""
        plan = self._plan([_case("bad", name="Earn $20K")])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertIsNone(self._row("bad"))

    def test_09_wrong_struct_type_rejected(self):
        """结构化字段类型错（metrics 传字符串）⇒ 拒绝。"""
        plan = self._plan([_case("wrong", metrics="not-a-dict")])
        self.assertEqual(self._run(plan, apply=True), 1)

    def test_10_evidence_not_persisted(self):
        """evidence 元字段只打印，不落 db、不进镜像、不进 case。"""
        plan = self._plan([_case("ev", evidence="howtomakemi 页 2026-10-26 回读")])
        self.assertEqual(self._run(plan, apply=True), 0)
        row = self._row("ev")
        self.assertNotIn("evidence", row)
        node = next(c for c in self._mirror() if c["id"] == "ev")
        self.assertNotIn("evidence", node)

    def test_11_all_existing_is_noop(self):
        """全部已存在 ⇒ rc=0、零写、无备份。"""
        self._add("old")
        plan = self._plan([_case("old")])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(self._bak_files(), [])
        self.assertEqual([c["id"] for c in self._mirror()], ["old"])

    def test_12_dryrun_and_backup(self):
        """dry-run 零写无备份；apply 备份存在且为写前原样；apply 幂等再跑全跳过。"""
        plan = self._plan([_case("dry")])
        self.assertEqual(self._run(plan, apply=False), 0)
        self.assertEqual(self._bak_files(), [])
        self.assertIsNone(self._row("dry"))
        with open(self.mirror, "rb") as f:
            before_bytes = f.read()
        with open(self.db_path, "rb") as f:
            before_db = f.read()
        self.assertEqual(self._run(plan, apply=True), 0)
        baks = self._bak_files()
        self.assertEqual(len(baks), 2)
        db_bak = next(os.path.join(self.tmp, b) for b in baks if b.startswith("ledger_ingest_"))
        mf_bak = next(os.path.join(self.tmp, b) for b in baks if b.startswith("cases_ingest_"))
        with open(mf_bak, "rb") as f:
            self.assertEqual(f.read(), before_bytes)
        # db 备份文件是写前快照（WAL 模式下主库字节未必立刻变，比对备份内容更可靠）
        bak_conn = sqlite3.connect(db_bak)
        self.assertEqual(bak_conn.execute(
            "SELECT COUNT(*) FROM case_library WHERE id='dry'").fetchone()[0], 0)
        bak_conn.close()
        self.assertIsNotNone(self._row("dry"))
        self.assertTrue(before_db.startswith(b"SQLite format 3"))
        # 再跑一次：全跳过、不新增备份
        n_bak = len(self._bak_files())
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(len(self._bak_files()), n_bak)
        self.assertEqual(sum(1 for c in self._mirror() if c["id"] == "dry"), 1)


if __name__ == "__main__":
    unittest.main()
