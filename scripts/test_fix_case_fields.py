#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具 C fix_case_fields 的隔离测试（临时库 + 临时镜像，不碰真台账）。"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import fix_case_fields as C   # noqa: E402


class _Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fix_case_")
        self.db_path = os.path.join(self.tmp, "ledger.db")
        self.mirror = os.path.join(self.tmp, "cases.json")
        self._old_env = os.environ.get("LEDGER_DB")
        os.environ["LEDGER_DB"] = self.db_path
        import db as D
        import case_store as CS
        self.D, self.CS = D, CS
        self._old_mirror = CS.MIRROR
        CS.MIRROR = self.mirror
        self.conn = D.get_conn()
        D.export_cases_to_json(self.conn, self.mirror)

    def tearDown(self):
        self.D.close_conn()
        self.CS.MIRROR = self._old_mirror
        if self._old_env is None:
            os.environ.pop("LEDGER_DB", None)
        else:
            os.environ["LEDGER_DB"] = self._old_env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _add(self, cid, name="Clean Name", metrics=None, extra=None):
        row = {"id": cid, "name": name, "name_en": name, "one_liner": "one",
               "metrics": metrics if metrics is not None else {"mrr": 1},
               "verified_at": "2026-01-01", "updated_at": "2026-01-01"}
        if extra:
            row.update(extra)
        self.D.upsert_case(self.conn, row)
        self.conn.commit()
        self.D.export_cases_to_json(self.conn, self.mirror)
        return row

    def _row(self, cid):
        self.conn.row_factory = __import__("sqlite3").Row
        r = self.conn.execute("SELECT * FROM %s WHERE id=?" % self.D.CASE_TABLE,
                              (cid,)).fetchone()
        return dict(r) if r else None

    def _mirror(self):
        with open(self.mirror, encoding="utf-8") as f:
            return json.load(f)

    def _plan(self, items, name="plan.json"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(items, ensure_ascii=False))
        return p

    def _run(self, plan, apply=False):
        return C.run(plan, db_path=self.db_path, mirror_path=self.mirror, apply=apply)


class TestFixCaseFields(_Env):
    def test_01_top_level_field_sync(self):
        """顶层字段修正：db + 镜像同步，非目标字段零漂移。"""
        self._add("picoo")
        plan = self._plan([{"case_id": "picoo", "fields": {"verified_at": "2026-12-07"}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(self._row("picoo")["verified_at"], "2026-12-07")
        self.assertEqual(self._row("picoo")["updated_at"], "2026-01-01")
        node = next(c for c in self._mirror() if c["id"] == "picoo")
        self.assertEqual(node["verified_at"], "2026-12-07")
        self.assertEqual(node["one_liner"], "one")

    def test_02_nested_metric_field(self):
        """嵌套字段 metrics.mrr：metrics 其它键原样、db 里仍是 JSON 字符串。"""
        self._add("nest", metrics={"mrr": 111, "headline": "h", "arr": 500})
        plan = self._plan([{"case_id": "nest", "fields": {"metrics.mrr": 222}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        row = self._row("nest")
        self.assertIsInstance(row["metrics"], str)
        self.assertEqual(json.loads(row["metrics"])["mrr"], 222)
        self.assertEqual(json.loads(row["metrics"])["headline"], "h")
        node = next(c for c in self._mirror() if c["id"] == "nest")
        self.assertEqual(node["metrics"], {"mrr": 222, "headline": "h", "arr": 500})

    def test_03_delete_nested_key(self):
        """null 删键：db 与镜像都不再出现该键。"""
        self._add("drop", metrics={"mrr": 1, "old": 9})
        plan = self._plan([{"case_id": "drop", "fields": {"metrics.old": None}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertNotIn("old", json.loads(self._row("drop")["metrics"]))
        node = next(c for c in self._mirror() if c["id"] == "drop")
        self.assertNotIn("old", node["metrics"])

    def test_04_add_leaf_allowed_middle_missing_rejected(self):
        """末段可新增；中间段不存在则拒绝。"""
        self._add("leaf")
        ok = self._plan([{"case_id": "leaf", "fields": {"metrics.new_key": "v"}}])
        self.assertEqual(self._run(ok, apply=True), 0)
        self.assertEqual(json.loads(self._row("leaf")["metrics"])["new_key"], "v")
        bad = self._plan([{"case_id": "leaf", "fields": {"ghost.sub.key": 1}}],
                         "bad.json")
        self.assertEqual(self._run(bad, apply=True), 1)

    def test_05_delete_missing_key_rejected(self):
        """删不存在的键 ⇒ 拒绝（不静默 no-op）。"""
        self._add("nodel")
        plan = self._plan([{"case_id": "nodel", "fields": {"metrics.missing": None}}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(json.loads(self._row("nodel")["metrics"]), {"mrr": 1})

    def test_06_missing_case_and_duplicate_id_rejected(self):
        """case 不存在 / 清单重复 case_id ⇒ 整批拒绝。"""
        self._add("one")
        miss = self._plan([{"case_id": "ghost", "fields": {"verified_at": "x"}}])
        self.assertEqual(self._run(miss, apply=True), 1)
        dup = self._plan([
            {"case_id": "one", "fields": {"verified_at": "2026-02-01"}},
            {"case_id": "one", "fields": {"verified_at": "2026-03-01"}}], "dup.json")
        self.assertEqual(self._run(dup, apply=True), 1)
        self.assertEqual(self._row("one")["verified_at"], "2026-01-01")

    def test_07_name_money_guard(self):
        """改 name 带金额 ⇒ 展示名金额闸拒绝、零写。"""
        self._add("money")
        plan = self._plan([{"case_id": "money", "fields": {"name": "Foo MRR $5"}}])
        self.assertEqual(self._run(plan, apply=True), 1)
        self.assertEqual(self._row("money")["name"], "Clean Name")

    def test_08_idempotent_skip(self):
        """当前值已等于目标 ⇒ 返回 0 且不写盘。"""
        self._add("same")
        plan = self._plan([{"case_id": "same", "fields": {"verified_at": "2026-01-01"}}])
        with open(self.db_path, "rb") as f:
            before = f.read()
        self.assertEqual(self._run(plan, apply=True), 0)
        with open(self.db_path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_09_dry_run_no_write(self):
        """默认干跑：db 与镜像字节零变化，不产生备份。"""
        self._add("dry")
        plan = self._plan([{"case_id": "dry", "fields": {"verified_at": "2026-12-07"}}])
        with open(self.db_path, "rb") as f:
            db_before = f.read()
        with open(self.mirror, "rb") as f:
            mf_before = f.read()
        self.assertEqual(self._run(plan, apply=False), 0)
        with open(self.db_path, "rb") as f:
            self.assertEqual(f.read(), db_before)
        with open(self.mirror, "rb") as f:
            self.assertEqual(f.read(), mf_before)
        self.assertEqual([f for f in os.listdir(self.tmp) if "fix_case_" in f], [])

    def test_10_backup_created_and_original(self):
        """--apply 后备份存在且为写前原样。"""
        self._add("bk")
        plan = self._plan([{"case_id": "bk", "fields": {"verified_at": "2026-12-07"}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        db_baks = [f for f in os.listdir(self.tmp)
                   if f.startswith("ledger_fix_case_")]
        mf_baks = [f for f in os.listdir(self.tmp)
                   if f.startswith("cases_fix_case_")]
        self.assertEqual((len(db_baks), len(mf_baks)), (1, 1))
        with open(os.path.join(self.tmp, mf_baks[0]), encoding="utf-8") as f:
            node = next(c for c in json.load(f) if c["id"] == "bk")
        self.assertEqual(node["verified_at"], "2026-01-01")

    def test_11_other_cases_zero_drift(self):
        """其它 case 的 db 行与镜像条目逐字段不变。"""
        self._add("target")
        self._add("other", metrics={"mrr": 7, "headline": "keep"},
                  extra={"one_liner": "keep one"})
        plan = self._plan([{"case_id": "target",
                            "fields": {"verified_at": "2026-12-07"}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        row = self._row("other")
        self.assertEqual((row["verified_at"], row["one_liner"]),
                         ("2026-01-01", "keep one"))
        self.assertEqual(json.loads(row["metrics"]),
                         {"mrr": 7, "headline": "keep"})
        node = next(c for c in self._mirror() if c["id"] == "other")
        self.assertEqual(node["metrics"], {"mrr": 7, "headline": "keep"})

    def test_12_structured_field_is_dict_when_loaded(self):
        """db 里是 JSON 字符串，case_store._decode 回读后是 dict（driverrun 判据）。"""
        self._add("decode", metrics={"mrr": 3, "nested": {"a": 1}})
        plan = self._plan([{"case_id": "decode",
                            "fields": {"metrics.nested.a": 9}}])
        self.assertEqual(self._run(plan, apply=True), 0)
        self.assertEqual(json.loads(self._row("decode")["metrics"])["nested"],
                         {"a": 9})
        self.assertEqual(self.CS.get_case("decode")["metrics"]["nested"],
                         {"a": 9})


if __name__ == "__main__":
    unittest.main()
