#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_write_eol.py 的单测（只在临时文件里造现场，不碰仓库）。

钉死的是「写入源闸」的判据本身 —— 这道闸自己错一次，就会变成两类灾难：
  · 误报：每个提交都被拦，最后人人都 `--no-verify`，闸等于没有；
  · 漏报：看着绿，CRLF 照写，而 `text=auto eol=lf` 会把工作区 CRLF 规范化
    成 LF 再比 blob，git 什么都不报（2026-12-01 前一直如此）。

四类判据：
  R1 `open(target, "w")` 没传 newline=      R2 `Path.write_text` 没传 newline=
  R3 `newline="\\r\\n"` 显式                R4 `.replace("\\n", "\\r\\n")` 显式
R1/R2 按目标分级（tracked=FAIL / unknown=WARN / scratch=跳过），R3/R4 恒 FAIL。

跑法：
    python -m unittest scripts.test_check_write_eol
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_write_eol as W  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eol_src_")

    def _scan(self, code, name="probe.py"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(code)
        return W.scan_file(p)

    def _rules(self, probs):
        return [(p["rule"], p["level"]) for p in probs]


class ScopeTest(unittest.TestCase):
    def test_tracked_data(self):
        self.assertEqual(W._scope('os.path.join(ROOT, "data", "x.json")'), "tracked")

    def test_tracked_drafts(self):
        self.assertEqual(W._scope('os.path.join(ROOT, "drafts", "a.md")'), "tracked")

    def test_tracked_out_articles(self):
        self.assertEqual(W._scope('"out/articles/a.html"'), "tracked")

    def test_out_root_is_not_tracked(self):
        """out/ 根目录产物全是 ignored，only out/articles 被跟踪。"""
        self.assertNotEqual(W._scope('"out/tt_draftbox.txt"'), "tracked")

    def test_scratch(self):
        self.assertEqual(W._scope('os.path.join(ROOT, "tmp", "a.txt")'), "scratch")

    def test_unknown_var(self):
        self.assertEqual(W._scope("p"), "unknown")


class Rule1OpenTest(_Base):
    def test_tracked_without_newline_fails(self):
        probs = self._scan(
            'open(os.path.join(ROOT, "data", "x.json"), "w", encoding="utf-8")\n')
        self.assertEqual(self._rules(probs), [("R1", "FAIL")])

    def test_with_newline_passes(self):
        probs = self._scan(
            'open(os.path.join(ROOT, "data", "x.json"), "w", encoding="utf-8",'
            ' newline="")\n')
        self.assertEqual(probs, [])

    def test_binary_mode_skipped(self):
        probs = self._scan('open("data/x.png", "wb")\n')
        self.assertEqual(probs, [])

    def test_read_mode_skipped(self):
        probs = self._scan('open("data/x.json")\n')
        self.assertEqual(probs, [])

    def test_scratch_target_silent(self):
        probs = self._scan('open("tmp/report.json", "w", encoding="utf-8")\n')
        self.assertEqual(probs, [])

    def test_unknown_target_warns(self):
        probs = self._scan('open(p, "w", encoding="utf-8")\n')
        self.assertEqual(self._rules(probs), [("R1", "WARN")])

    def test_mode_as_keyword(self):
        probs = self._scan(
            'open(os.path.join(ROOT, "data", "x.json"), mode="w", encoding="utf-8")\n')
        self.assertEqual(self._rules(probs), [("R1", "FAIL")])

    def test_newline_variable_on_tracked_fails(self):
        """newline=detect_newline(...) 是把错误固化的入口：写被跟踪文件时直接拦。"""
        probs = self._scan(
            'open(os.path.join(ROOT, "data", "x.json"), "w", newline=nl)\n')
        self.assertEqual(self._rules(probs), [("R1", "FAIL")])

    def test_newline_variable_on_unknown_warns(self):
        probs = self._scan('open(p, "w", mode, newline=nl)\n')
        self.assertEqual([r for r, _ in self._rules(probs)], ["R1"])
        self.assertEqual(probs[0]["level"], "WARN")


class Rule2WriteTextTest(_Base):
    def test_path_write_text_without_newline_fails(self):
        probs = self._scan(
            'p.write_text(t, encoding="utf-8")\n'.replace("p.write_text", "Path('a').write_text"))
        self.assertEqual([r for r, _ in self._rules(probs)], ["R2"])

    def test_path_write_text_with_newline_passes(self):
        probs = self._scan(
            'Path("data/x.json").write_text(t, encoding="utf-8", newline="\\n")\n')
        self.assertEqual(probs, [])

    def test_atomicio_write_text_not_flagged(self):
        """atomicio 的封装默认 newline=""，按名字匹配会全误报（首版踩过）。"""
        probs = self._scan(
            'import atomicio\natomicio.write_text("data/x.json", t)\n')
        self.assertEqual(probs, [])

    def test_from_import_alias_not_flagged(self):
        probs = self._scan(
            'from atomicio import write_text\nwrite_text("data/x.json", t)\n')
        self.assertEqual(probs, [])


class ExplicitCrlfTest(_Base):
    def test_newline_crlf_fails(self):
        probs = self._scan(
            'atomicio.write_json(p, o, newline="\\r\\n")\n')
        self.assertTrue(any(r == "R3" and l == "FAIL" for r, l in self._rules(probs)))

    def test_replace_to_crlf_fails(self):
        probs = self._scan('s = s.replace("\\n", "\\r\\n")\n')
        self.assertEqual(self._rules(probs), [("R4", "FAIL")])

    def test_replace_other_direction_ok(self):
        probs = self._scan('s = s.replace("\\r\\n", "\\n")\n')
        self.assertEqual(probs, [])


class PragmaTest(_Base):
    def test_pragma_same_line(self):
        probs = self._scan('s = s.replace("\\n", "\\r\\n")  # eol-allow: 别的仓库\n')
        self.assertEqual(probs, [])

    def test_pragma_above_within_3_lines(self):
        probs = self._scan('if nl:\n    # eol-allow: 目标仓库用 CRLF\n    s = s.replace("\\n", "\\r\\n")\n')
        self.assertEqual(probs, [])

    def test_pragma_too_far_above(self):
        probs = self._scan(
            '# eol-allow: 太远了\n\n\n\n\ns = s.replace("\\n", "\\r\\n")\n')
        self.assertEqual(self._rules(probs), [("R4", "FAIL")])


class StagedPyTest(unittest.TestCase):
    @mock.patch.object(W.subprocess, "run")
    def test_nul_separated_paths(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = (b"scripts/a.py\0scripts/space name.py\0"
                                   b"data/x.json\0")
        self.assertEqual(W.staged_py(), ["scripts/a.py", "scripts/space name.py"])
        self.assertIn("-z", run.call_args.args[0])

    @mock.patch.object(W.subprocess, "run")
    def test_git_failure_returns_none(self, run):
        run.return_value.returncode = 128
        run.return_value.stdout = b""
        self.assertIsNone(W.staged_py())


class RepoCleanTest(unittest.TestCase):
    def test_current_repo_has_no_fail(self):
        """仓库自身必须干净：有 FAIL 说明又有脚本会写 CRLF。"""
        _files, probs = W.collect()
        fails = [p for p in probs if p["level"] == "FAIL"]
        self.assertEqual(
            fails, [],
            "以下写入点会产出 CRLF：\n" +
            "\n".join("  %s:%d [%s] %s" % (p["file"], p["line"], p["rule"], p["msg"])
                      for p in fails))


if __name__ == "__main__":
    unittest.main()
