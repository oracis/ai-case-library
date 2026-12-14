#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""`scheduled_health.py` 回归：只测「怎么判级/怎么翻报告」，不连网、不开浏览器、不碰真台账。

钉死的核心（三条铁律）：
  1. **只读** —— 脚本不接受 --apply，任何输入都不会改台账。
  2. **读不到 ≠ 线上没有** —— 拉取失败/截断/端口没起一律记 unknown，不判绿也不判红。
  3. **存量不天天假红** —— 基线按 `platform|code|id` 精确匹配，且不再出现的会提示清理。
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import scheduled_health as SH  # noqa: E402


def _tmpdir(obj):
    """必须与 ROOT 同盘：Windows 上跨盘 relpath 会直接 ValueError。"""
    base = os.path.join(os.path.dirname(HERE), "tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="sh_", dir=base)
    obj.addCleanup(shutil.rmtree, d, True)
    return d


class TestTitleJudgement(unittest.TestCase):
    def test_polluted_title(self):
        self.assertTrue(SH.title_polluted("<!-- 调性体检：通过（zhihu，硬禁忌 0 项） -->"))
        self.assertTrue(SH.title_polluted("正文 <!-- 注释 -->"))
        self.assertTrue(SH.title_polluted("看这里 https://example.com"))
        self.assertTrue(SH.title_polluted("带换行\n的标题"))
        self.assertTrue(SH.title_polluted("残留 <div class=x> 标签"))

    def test_clean_title_not_polluted(self):
        self.assertFalse(SH.title_polluted("Rezi：AI 简历生成器"))
        self.assertFalse(SH.title_polluted("月收$5K：一个人做的 AI 工具"))
        self.assertFalse(SH.title_polluted(""))
        self.assertFalse(SH.title_polluted(None))

    def test_title_drift_same_after_normalize(self):
        self.assertIs(SH.title_drift("Rezi：AI 简历生成器", "Rezi: AI 简历生成器！"), False)
        self.assertIs(SH.title_drift("Rezi AI简历生成器", "  Rezi  AI 简历生成器 "), False)

    def test_title_drift_short_substring_is_same_article(self):
        # 平台截断/补后缀：短的（≥8 字）是长的子串 ⇒ 同一篇，不报漂移
        self.assertIs(SH.title_drift("Rezi：AI 简历生成器", "Rezi：AI 简历生成器（2026 最新版）"), False)

    def test_title_drift_clearly_different(self):
        self.assertIs(SH.title_drift("Rezi：AI 简历生成器", "MORT：AI 求职代理完全指南"), True)

    def test_title_drift_no_info_is_none(self):
        self.assertIsNone(SH.title_drift("", "线上标题"))
        self.assertIsNone(SH.title_drift("台账标题", ""))
        self.assertIsNone(SH.title_drift(None, None))


class TestBaseline(unittest.TestCase):
    def test_stabilize_extracts_id_from_detail(self):
        i = {"level": "WARN", "platform": "bilibili", "id": "", "code": "ORPHAN",
             "detail": "线上有「标题」(id=53385991)，本地没登记"}
        self.assertEqual(SH.stabilize(i)["id"], "53385991")

    def test_stabilize_keeps_existing_id(self):
        i = {"level": "WARN", "platform": "bilibili", "id": "abc", "code": "ORPHAN",
             "detail": "xxxx（id=999）"}
        self.assertEqual(SH.stabilize(i)["id"], "abc")

    def test_issue_key_wildcard_when_no_id(self):
        self.assertEqual(SH.issue_key(
            {"platform": "wechat", "code": "DUP", "id": ""}), "wechat|DUP|*")

    def test_baseline_exact_and_wildcard_match(self):
        base = SH.load_baseline(self._write({"entries": [
            {"platform": "csdn", "code": "NO_ID", "id": "2048", "reason": "旧账"},
            {"platform": "toutiao", "code": "DUP", "id": "*", "reason": "通配"},
        ]}))
        issues = [
            {"level": "WARN", "platform": "csdn", "id": "2048", "code": "NO_ID",
             "detail": "x"},
            {"level": "WARN", "platform": "toutiao", "id": "any-case", "code": "DUP",
             "detail": "x"},
            {"level": "WARN", "platform": "csdn", "id": "new-one", "code": "NO_ID",
             "detail": "x"},
        ]
        new, known, hit = SH.baseline_lookup(issues, base)
        self.assertEqual([i["id"] for i in new], ["new-one"])
        self.assertEqual(len(known), 2)
        self.assertTrue(all(k["baseline_reason"] for k in known))
        self.assertIn("csdn|NO_ID|2048", hit)
        self.assertIn("toutiao|DUP|*", hit)

    def test_no_baseline_reports_everything(self):
        issues = [{"level": "WARN", "platform": "csdn", "id": "2048",
                   "code": "NO_ID", "detail": "x"}]
        base = {"csdn|NO_ID|2048": {"reason": "旧账"}}
        new, known, hit = SH.baseline_lookup(issues, base, use_baseline=False)
        self.assertEqual(len(new), 1)
        self.assertEqual(known, [])
        self.assertEqual(hit, set())

    def test_load_baseline_tolerates_missing_or_broken(self):
        d = _tmpdir(self)
        self.assertEqual(SH.load_baseline(os.path.join(d, "nope.json")), {})
        bad = os.path.join(d, "bad.json")
        with open(bad, "w", encoding="utf-8", newline="") as f:
            f.write("{not json")
        self.assertEqual(SH.load_baseline(bad), {})

    def test_dedupe_merges_same_key_keeps_more_detail(self):
        issues = [
            {"level": "WARN", "platform": "csdn", "id": "2048", "code": "NO_ID",
             "detail": "短", "fix": "f1"},
            {"level": "ERROR", "platform": "csdn", "id": "2048", "code": "NO_ID",
             "detail": "更长的说明：线上同标题唯一命中=172112296", "fix": "f2"},
        ]
        out = SH.dedupe_issues(issues)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["level"], "ERROR")
        self.assertIn("172112296", out[0]["detail"])

    def _write(self, data):
        d = _tmpdir(self)
        p = os.path.join(d, "health_baseline.json")
        with open(p, "w", encoding="utf-8", newline="") as f:
            json.dump(data, f, ensure_ascii=False)
        return p


class TestCheckDbRows(unittest.TestCase):
    @staticmethod
    def _row(plat="aliyun", cid="c1", state="published", rid="r1",
             title="正常标题", **kw):
        r = {"platform": plat, "case_id": cid, "state": state,
             "remote_id": rid, "title": title, "url": "", "note": ""}
        r.update(kw)
        return r

    def _codes(self, rows, mirror_ids=None):
        issues, stats = SH.check_db_rows(rows, mirror_ids)
        return [i["code"] for i in issues], stats

    def test_clean_row_has_no_issue(self):
        codes, stats = self._codes([self._row()])
        self.assertEqual(codes, [])
        self.assertEqual(stats["empty_title"], {})

    def test_bad_state(self):
        codes, _ = self._codes([self._row(state="weird")])
        self.assertIn("BAD_STATE", codes)

    def test_no_id_on_db_only_platform(self):
        codes, _ = self._codes([self._row(plat="csdn", rid="")])
        self.assertIn("NO_ID", codes)

    def test_dup_remote_id_across_cases(self):
        codes, _ = self._codes([
            self._row(cid="a", rid="9"), self._row(cid="b", rid="9")])
        self.assertIn("DUP_REMOTE_ID", codes)

    def test_polluted_title(self):
        codes, _ = self._codes([
            self._row(plat="zhihu", cid="x", title="<!-- 调性体检：通过 -->")])
        self.assertIn("TITLE_POLLUTED", codes)

    def test_dup_row_same_case_platform(self):
        codes, _ = self._codes([
            self._row(cid="a", rid="1"), self._row(cid="a", rid="2")])
        self.assertIn("DUP_ROW", codes)

    def test_stats_auditing_and_empty_title(self):
        _, stats = self._codes([
            self._row(state="auditing", title=""),
            self._row(cid="c2", state="published", title="")])
        self.assertEqual(stats["auditing"], {"aliyun": 1})
        self.assertEqual(stats["empty_title"], {"aliyun": 2})

    def test_mirror_lag_and_json_only(self):
        codes, stats = self._codes(
            [self._row(plat="wechat", cid="a"), self._row(plat="wechat", cid="c")],
            mirror_ids={"wechat": {"a", "b"}})
        self.assertIn("MIRROR_JSON_ONLY", codes)
        self.assertEqual(stats["mirror_lag"], {"wechat": ["c"]})
        self.assertEqual(stats["mirror_only_json"], {"wechat": ["b"]})


class TestTranslateList(unittest.TestCase):
    def test_unreadable_is_unknown_not_green(self):
        issues, unk = SH.translate_list_report("zhihu", {"pub_ok": False, "error": "401"})
        self.assertEqual(issues, [])
        self.assertEqual([u["code"] for u in unk], ["LIST_UNREADABLE"])

    def test_full_report_buckets(self):
        rep = {
            "pub_ok": True, "remote": 10,
            "plan": {
                "stale": [["s1", "rid1", "1"]],
                "noid": [["n1", "aid1"]],
                "title_fix": [["t1", "rid_t", "线上标题"]],
                "promote": [["p1", "draft", "aid2"]],
                "orphan": [["o1", "aid3", "线上孤儿"]],
            },
            "unclaimed": [
                ["DUP_PUB", "d1", "标题", "两条本地同标题"],
                ["NO_ID", "n2", "标题", "线上候选多个"],
                ["STALE", "s2", "标题", "线上同标题 0 个"],
                ["OTHER", "x1", "标题", "某种异常"],
            ],
            "dups": [["remote_id", "9", "a", "b"]],
        }
        issues, unk = SH.translate_list_report("csdn", rep, local_pub_with_id=0)
        codes = [i["code"] for i in issues]
        self.assertEqual(unk, [])
        for c in ("STALE", "NO_ID", "TITLE_MISSING", "PROMOTE", "ORPHAN",
                  "DUP_PUB", "NO_ID_UNCLAIMED", "STALE_UNCLAIMED",
                  "ORPHAN_UNCLAIMED", "DUP_ID"):
            self.assertIn(c, codes)
        lvl = {i["code"]: i["level"] for i in issues}
        self.assertEqual(lvl["STALE"], "ERROR")
        self.assertEqual(lvl["DUP_PUB"], "ERROR")
        self.assertEqual(lvl["DUP_ID"], "ERROR")
        self.assertEqual(lvl["PROMOTE"], "ERROR")
        self.assertEqual(lvl["ORPHAN"], "WARN")

    def test_truncated_list_does_not_report_stale(self):
        """列表窗口截断（知乎 20/37）⇒ 缺的记未知，绝不判 17 条下架。"""
        rep = {
            "pub_ok": True, "remote": 20,
            "plan": {"stale": [["s1", "1", ""]]},
            "unclaimed": [["STALE", "s2", "t", "线上同标题候选 0 个"]],
        }
        issues, unk = SH.translate_list_report("zhihu", rep, local_pub_with_id=37)
        self.assertEqual(issues, [])
        self.assertEqual([u["code"] for u in unk], ["LIST_TRUNCATED"])
        self.assertEqual(unk[0]["count"], 2)

    def test_equal_window_is_not_truncated(self):
        rep = {"pub_ok": True, "remote": 3,
               "plan": {"stale": [["s1", "1", ""]]}, "unclaimed": []}
        issues, unk = SH.translate_list_report("zhihu", rep, local_pub_with_id=3)
        self.assertEqual([i["code"] for i in issues], ["STALE"])
        self.assertEqual(unk, [])


class TestTranslateCloud(unittest.TestCase):
    def test_all_buckets(self):
        rep = {
            "pub_ok": True,
            "gone": [["g1", "r1", "404"]],
            "title_drift": [["d1", "r2", "线上改了标题"]],
            "auditing": [["a1", "r3", "审核中"]],
            "title_missing": [["m1", "r4", "线上标题"]],
            "dups": [["remote_id", "5", "x", "y"]],
            "probe_fail": [["f1", "r5", "timeout"]],
        }
        issues, unk = SH.translate_cloud_report("aliyun", rep)
        got = {i["code"]: i["level"] for i in issues}
        self.assertEqual(got["GONE"], "ERROR")
        self.assertEqual(got["DUP_ID"], "ERROR")
        self.assertEqual(got["TITLE_DRIFT"], "WARN")
        self.assertEqual(got["AUDITING_BANNER"], "WARN")
        self.assertEqual(got["TITLE_MISSING"], "WARN")
        self.assertEqual([u["code"] for u in unk], ["PROBE_FAIL"])
        self.assertEqual(unk[0]["count"], 1)

    def test_unreadable_is_unknown(self):
        issues, unk = SH.translate_cloud_report(
            "tencentcloud", {"pub_ok": False, "error": "timeout"})
        self.assertEqual(issues, [])
        self.assertEqual([u["code"] for u in unk], ["CLOUD_UNREADABLE"])


class TestTranslateWechat(unittest.TestCase):
    @staticmethod
    def _meta(**kw):
        m = {"remote_draft": {}, "remote_pub": [], "draft_ok": True, "pub_ok": True}
        m.update(kw)
        return m

    def test_unknown_codes_go_to_unknown_not_issue(self):
        diffs = [("WARN", "PUB_LIST_UNREADABLE", "c1", "没读到"),
                 ("WARN", "DRAFT_LIST_UNREADABLE", "c2", "没读到"),
                 ("WARN", "TITLE_COLLISION", "c3", "撞车")]
        with patch("wechat_sync.match_remote", return_value={}):
            issues, unk = SH.translate_wechat(diffs, {}, self._meta())
        self.assertEqual(issues, [])
        self.assertEqual(sorted(u["code"] for u in unk),
                         ["DRAFT_LIST_UNREADABLE", "PUB_LIST_UNREADABLE",
                          "TITLE_COLLISION"])

    def test_known_codes(self):
        diffs = [("WARN", "PUB_NOT_IN_LIST", "c1", "列表里没有"),
                 ("WARN", "DRAFT_GONE_BUT_PUBLISHED", "c2", "草稿没了但已发"),
                 ("ERROR", "REMOTE_MISSING", "c3", "远端没了"),
                 ("FIX", "SOME_FIX", "c4", "可修")]
        with patch("wechat_sync.match_remote", return_value={}):
            issues, unk = SH.translate_wechat(diffs, {}, self._meta())
        got = {i["code"]: i["level"] for i in issues}
        self.assertEqual(got["PUB_NOT_IN_LIST"], "WARN")
        self.assertEqual(got["DRAFT_GONE_BUT_PUBLISHED"], "WARN")
        self.assertEqual(got["REMOTE_MISSING"], "ERROR")
        self.assertEqual(got["SOME_FIX"], "WARN")
        self.assertEqual(unk, [])

    def test_deleted_and_title_drift_from_match_remote(self):
        local = {"c1": {"title": "台账标题"},
                 "c2": {"title": "正常标题Rezi"}}
        m = {"pub_by_cid": {
            "c1": {"is_deleted": True, "title": "台账标题"},
            "c2": {"is_deleted": False, "title": "完全不同的另一篇标题"},
        }}
        with patch("wechat_sync.match_remote", return_value=m):
            issues, unk = SH.translate_wechat([], local, self._meta())
        got = {(i["id"], i["code"]): i["level"] for i in issues}
        self.assertEqual(got[("c1", "PUB_DELETED")], "ERROR")
        self.assertEqual(got[("c2", "TITLE_DRIFT")], "WARN")
        self.assertNotIn(("c1", "TITLE_DRIFT"), got)

    def test_pub_unreadable_skips_rematch(self):
        with patch("wechat_sync.match_remote") as mr:
            issues, _ = SH.translate_wechat([], {}, self._meta(pub_ok=False))
        mr.assert_not_called()
        self.assertEqual(issues, [])


class TestTranslateProbe(unittest.TestCase):
    @staticmethod
    def _rec(cid, state="published", rid="111", title="Rezi：AI 简历生成器"):
        return {cid: {"id": cid, "state": state, "remote_id": rid,
                      "title": title, "note": "", "at": "2026-11-01 10:00:00"}}

    def test_stale_and_drift(self):
        recs = self._rec("c1", title="Rezi：AI 简历生成器")
        remote = {"pub": {"111": "完全不同的另一篇文章"},
                  "pub_ok": True, "draft_ok": True, "draft": {}}
        issues, unk = SH.translate_probe("toutiao", recs, remote)
        codes = [i["code"] for i in issues]
        self.assertIn("TITLE_DRIFT", codes)
        self.assertEqual(unk, [])

    def test_stale_only_when_pub_ok(self):
        recs = self._rec("c1", rid="999")
        remote = {"pub": {}, "pub_ok": True, "draft_ok": True, "draft": {}}
        issues, _ = SH.translate_probe("toutiao", recs, remote)
        self.assertIn("STALE", [i["code"] for i in issues])
        # 读失败时既不判 STALE 也不判绿 ⇒ 记 unknown
        remote = {"pub": {}, "pub_ok": False, "why": "接口 401"}
        issues, unk = SH.translate_probe("toutiao", recs, remote)
        self.assertNotIn("STALE", [i["code"] for i in issues])
        self.assertIn("PUB_UNREADABLE", [u["code"] for u in unk])

    def test_draft_unreadable_except_xhs(self):
        recs = self._rec("c1")
        remote = {"pub": {"111": "Rezi：AI 简历生成器"}, "pub_ok": True,
                  "draft_ok": False, "draft": {}, "why": "无草稿接口"}
        _, unk = SH.translate_probe("bilibili", recs, remote)
        self.assertIn("DRAFT_UNREADABLE", [u["code"] for u in unk])
        _, unk = SH.translate_probe("xiaohongshu", recs, remote)
        self.assertNotIn("DRAFT_UNREADABLE", [u["code"] for u in unk])


class TestCollectors(unittest.TestCase):
    def test_browser_down_ports_are_unknown(self):
        ports = {p: False for p in SH.JSON_PLATFORMS}
        issues, unk, done = SH.collect_browser(ports=ports, probes={})
        self.assertEqual(issues, [])
        self.assertEqual(done, [])
        self.assertEqual(sorted(u["code"] for u in unk), ["CDP_DOWN"] * 4)

    def test_browser_probe_exception_is_unknown(self):
        ports = {p: True for p in SH.JSON_PLATFORMS}
        boom = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # noqa: E731
        probes = {p: boom for p in SH.JSON_PLATFORMS}
        with patch.object(SH.L, "load", return_value={}):
            issues, unk, done = SH.collect_browser(ports=ports, probes=probes)
        self.assertEqual(issues, [])
        self.assertEqual(done, [])
        self.assertEqual(sorted(u["code"] for u in unk), ["PROBE_FAIL"] * 4)

    def test_browser_probe_ok(self):
        ports = {p: p == "wechat" for p in SH.JSON_PLATFORMS}
        probes = {"wechat": lambda: (
            [("WARN", "PUB_NOT_IN_LIST", "c1", "列表里没有")], {}, {}, {})}
        with patch("wechat_sync.match_remote", return_value={}):
            issues, unk, done = SH.collect_browser(ports=ports, probes=probes)
        self.assertEqual(done, ["wechat"])
        self.assertEqual([i["code"] for i in issues], ["PUB_NOT_IN_LIST"])
        self.assertEqual(sorted(u["code"] for u in unk), ["CDP_DOWN"] * 3)

    def test_collect_list_readonly_and_failure(self):
        fake = types.ModuleType("pub_reconcile")
        fake.load_rows = lambda p: {"c1": {"state": "published", "remote_id": "1"}}
        seen = {}

        def run(p, ns, rep):
            seen["apply"] = ns.apply
            seen["apply_cloud"] = ns.apply_cloud
            rep[p] = {"pub_ok": True, "remote": 1, "plan": {}, "unclaimed": [],
                      "dups": []}

        fake.run_list_platform = run
        with patch.dict(sys.modules, {"pub_reconcile": fake}):
            issues, unk, done = SH.collect_list(platforms=("csdn",))
        self.assertEqual(done, ["csdn"])
        self.assertEqual((issues, unk), ([], []))
        self.assertFalse(seen["apply"])
        self.assertFalse(seen["apply_cloud"])

        def boom(p, ns, rep):
            raise RuntimeError("网络断了")

        fake.run_list_platform = boom
        with patch.dict(sys.modules, {"pub_reconcile": fake}):
            issues, unk, done = SH.collect_list(platforms=("csdn",))
        self.assertEqual((issues, done), ([], []))
        self.assertEqual([u["code"] for u in unk], ["LIST_FAIL"])

    def test_collect_cloud_readonly_and_failure(self):
        fake = types.ModuleType("pub_reconcile")
        seen = {}

        def run(p, ns, rep):
            seen["apply"] = ns.apply
            seen["apply_cloud"] = ns.apply_cloud
            seen["timeout"] = ns.timeout
            rep[p] = {"pub_ok": True}

        fake.run_cloud_platform = run
        with patch.dict(sys.modules, {"pub_reconcile": fake}):
            issues, unk, done = SH.collect_cloud(platforms=("aliyun",),
                                                 timeout=7.0, delay=0.1)
        self.assertEqual(done, ["aliyun"])
        self.assertEqual((issues, unk), ([], []))
        self.assertFalse(seen["apply"])
        self.assertFalse(seen["apply_cloud"])
        self.assertEqual(seen["timeout"], 7.0)

        def boom(p, ns, rep):
            raise RuntimeError("timeout")

        fake.run_cloud_platform = boom
        with patch.dict(sys.modules, {"pub_reconcile": fake}):
            issues, unk, done = SH.collect_cloud(platforms=("aliyun",))
        self.assertEqual((issues, done), ([], []))
        self.assertEqual([u["code"] for u in unk], ["CLOUD_FAIL"])


class TestVerdictGatherRender(unittest.TestCase):
    @staticmethod
    def _stats():
        return {"auditing": {}, "empty_title": {}, "mirror_lag": {},
                "mirror_only_json": {}}

    def test_verdict_codes(self):
        self.assertEqual(SH.verdict_of([{"x": 1}], [{"y": 1}]), ("problems", 1))
        self.assertEqual(SH.verdict_of([], [{"y": 1}]), ("incomplete", 2))
        self.assertEqual(SH.verdict_of([], []), ("clean", 0))

    def _patch_all(self, local=(), browser=(), lists=(), clouds=()):
        """统一打桩：local/browser/lists/clouds 是 (issues, unknowns, done) 三元组。"""
        class _Ctx:
            def __enter__(self_inner):
                self_inner.ps = [
                    patch.object(SH, "collect_local",
                                 return_value=(list(local), self._stats())),
                    patch.object(SH, "collect_browser",
                                 return_value=(list(browser[0]) if browser else [],
                                               list(browser[1]) if browser else [],
                                               list(browser[2]) if browser else [])),
                    patch.object(SH, "collect_list",
                                 return_value=(list(lists[0]) if lists else [],
                                               list(lists[1]) if lists else [],
                                               list(lists[2]) if lists else [])),
                    patch.object(SH, "collect_cloud",
                                 return_value=(list(clouds[0]) if clouds else [],
                                               list(clouds[1]) if clouds else [],
                                               list(clouds[2]) if clouds else [])),
                    patch.object(SH, "load_baseline", return_value={}),
                ]
                for p in self_inner.ps:
                    p.start()
                return self_inner

            def __exit__(self_inner, *exc):
                for p in self_inner.ps:
                    p.stop()
                return False
        return _Ctx()

    def test_gather_offline_is_incomplete_not_green(self):
        with self._patch_all():
            s = SH.gather(online=False)
        self.assertEqual(s["mode"], "offline")
        self.assertEqual(s["verdict"], "incomplete")
        self.assertEqual(s["exit_code"], 2)
        self.assertEqual([u["code"] for u in s["unknown"]], ["OFFLINE_MODE"])

    def test_gather_all_clean(self):
        with self._patch_all(
                browser=([], [], list(SH.JSON_PLATFORMS)),
                lists=([], [], list(SH.LIST_PLATFORMS)),
                clouds=([], [], list(SH.CLOUD_PLATFORMS))):
            s = SH.gather(online=True)
        self.assertEqual(s["verdict"], "clean")
        self.assertEqual(s["exit_code"], 0)
        self.assertIn("wechat", s["clean"])
        self.assertIn("aliyun", s["clean"])
        self.assertEqual(s["unknown"], [])

    def test_gather_skip_cloud_records_unknown(self):
        with self._patch_all(
                browser=([], [], list(SH.JSON_PLATFORMS)),
                lists=([], [], list(SH.LIST_PLATFORMS))):
            s = SH.gather(online=True, skip_cloud=True)
        self.assertEqual(s["verdict"], "incomplete")
        self.assertEqual(s["exit_code"], 2)
        self.assertEqual(sorted(u["code"] for u in s["unknown"]),
                         ["CLOUD_SKIPPED", "CLOUD_SKIPPED"])

    def test_gather_known_not_new(self):
        issue = {"level": "WARN", "platform": "csdn", "id": "2048",
                 "code": "NO_ID", "detail": "旧账"}
        with self._patch_all(
                local=[issue],
                browser=([], [], list(SH.JSON_PLATFORMS)),
                lists=([], [], list(SH.LIST_PLATFORMS)),
                clouds=([], [], list(SH.CLOUD_PLATFORMS))):
            with patch.object(SH, "load_baseline", return_value={
                    "csdn|NO_ID|2048": {"reason": "旧账"}}):
                s = SH.gather(online=True)
        self.assertEqual(s["new"], [])
        self.assertEqual(len(s["known"]), 1)
        self.assertEqual(s["exit_code"], 0)
        self.assertEqual(s["stale_baseline"], [])

    def test_gather_stale_baseline_and_skipped_platform_excluded(self):
        base = {"csdn|NO_ID|old": {"reason": "已经不在"},
                "wechat|DUP|x": {"reason": "公众号未读，不能判清理"}}
        with patch.object(SH, "collect_local", return_value=([], self._stats())), \
                patch.object(SH, "collect_browser", return_value=(
                    [], [SH.unknown_item("wechat", "CDP_DOWN", 1, "未启动")],
                    [p for p in SH.JSON_PLATFORMS if p != "wechat"])), \
                patch.object(SH, "collect_list", return_value=(
                    [], [], list(SH.LIST_PLATFORMS))), \
                patch.object(SH, "collect_cloud", return_value=(
                    [], [], list(SH.CLOUD_PLATFORMS))), \
                patch.object(SH, "load_baseline", return_value=base):
            s = SH.gather(online=True)
        self.assertEqual(s["stale_baseline"], ["csdn|NO_ID|old"])

    def test_render_contains_verdict_and_groups(self):
        with self._patch_all():
            s = SH.gather(online=False)
        s["new"] = [{"level": "WARN", "platform": "zhihu", "id": "x",
                     "code": "TITLE_POLLUTED", "detail": "被污染", "fix": "人工改"}]
        s["known"] = [{"level": "WARN", "platform": "csdn", "id": "2048",
                       "code": "NO_ID", "detail": "d",
                       "baseline_reason": "旧账"}]
        s["verdict"], s["exit_code"] = SH.verdict_of(s["new"], s["unknown"])
        txt = SH.render(s, verbose=True)
        self.assertIn("新增问题 1 项", txt)
        self.assertIn("TITLE_POLLUTED", txt)
        self.assertIn("旧账", txt)
        self.assertIn("退出码 1", txt)
        self.assertIn("OFfline".lower(), txt.lower())

    def test_write_report_and_main(self):
        d = _tmpdir(self)
        out = os.path.join(d, "health.json")
        summary = {
            "at": "2026-12-14 22:00:00", "readonly": True, "mode": "offline",
            "verdict": "incomplete", "exit_code": 2,
            "new": [], "known": [], "unknown": [], "clean": [],
            "stale_baseline": [], "stats": self._stats(),
            "baseline": {"path": "data/health_baseline.json",
                         "enabled": True, "entries": 0},
        }
        with contextlib.redirect_stdout(io.StringIO()):
            with patch.object(SH, "gather", return_value=summary) as g:
                rc = SH.main(["--offline", "--json", out])
        self.assertEqual(rc, 2)
        self.assertFalse(g.call_args.kwargs["online"])
        with open(out, encoding="utf-8") as f:
            got = json.load(f)
        self.assertTrue(got["readonly"])
        self.assertEqual(got["exit_code"], 2)

    def test_no_apply_flag_exists(self):
        """只读红线：脚本必须拒绝 --apply，任何输入都不能绕过。"""
        err = io.StringIO()
        with patch.object(SH, "gather") as g, contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                SH.main(["--apply"])
        g.assert_not_called()


class PubReconcileDateStampTest(unittest.TestCase):
    def test_today_is_not_hardcoded(self):
        """对账备注的日期戳必须是运行当天（曾写死 "11-20"，12-14 回填被记错）。"""
        import time
        import pub_reconcile as P
        self.assertEqual(P.TODAY, time.strftime("%m-%d"))


if __name__ == "__main__":
    unittest.main()
