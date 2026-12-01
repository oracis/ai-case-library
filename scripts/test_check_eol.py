#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_eol.py 的单测（**不碰本仓库、只在临时 git repo 里造现场**）。

钉死的是「行尾闸」判据本身，防止闸自己先错：
  ① `git ls-files --eol` 是两段式 —— `attr/text=auto eol=lf` 里的 `eol=` 不带
     `attr/` 前缀，解析时漏掉它就恒判 want=None（2026-12-01 首版真踩过：
     全仓 1698 个文件被判「无 eol 声明」，输出 `[OK] 检查 0 个`）。
  ② FAIL / WARN 不能混：attr 要 LF 而工作区 CRLF 是**污染**（拦提交）；
     attr 要 CRLF 而工作区 LF 只是**提醒**（`*.bat`，不拦）。
  ③ `--fix` 绝不能覆盖有真实内容改动的文件；但「只有行尾不同」的必须放行
     —— 后者 `git diff` 恰好为空（规范化后相等），正是要重写的那批。

跑法：
    python -m unittest scripts.test_check_eol
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_eol as E  # noqa: E402


def _git(cwd, *args):
    return subprocess.run(["git"] + list(args), cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


class ParseTest(unittest.TestCase):
    """`parse_eol_line` 的字段切分。"""

    def test_lf_want_with_auto(self):
        e = E.parse_eol_line(
            "i/lf    w/crlf  attr/text=auto eol=lf \tdata/a.json")
        self.assertEqual(e["path"], "data/a.json")
        self.assertEqual(e["index"], "lf")
        self.assertEqual(e["worktree"], "crlf")
        self.assertEqual(e["want"], "lf")

    def test_bat_want_crlf(self):
        e = E.parse_eol_line(
            "i/lf    w/lf    attr/text eol=crlf    \tscripts/a.bat")
        self.assertEqual(e["want"], "crlf")
        self.assertEqual(e["worktree"], "lf")

    def test_binary(self):
        e = E.parse_eol_line(
            "i/-text w/-text attr/-text           \tassets/logo.png")
        self.assertEqual(e["worktree"], "-text")
        self.assertIsNone(e["want"])

    def test_no_attr(self):
        e = E.parse_eol_line("i/lf    w/crlf  \tweird.txt")
        self.assertEqual(e["worktree"], "crlf")
        self.assertIsNone(e["want"])

    def test_no_tab_returns_none(self):
        self.assertIsNone(E.parse_eol_line("garbage line"))

    def test_empty_returns_none(self):
        self.assertIsNone(E.parse_eol_line(""))

    def test_path_with_space(self):
        e = E.parse_eol_line(
            "i/lf    w/mixed attr/text=auto eol=lf \tdocs/a b.md")
        self.assertEqual(e["path"], "docs/a b.md")
        self.assertEqual(e["worktree"], "mixed")


class ClassifyTest(unittest.TestCase):
    """判定语义：FAIL / WARN / ok / skip 四态。"""

    def _c(self, worktree, want):
        return E.classify({"path": "x", "index": "lf", "worktree": worktree,
                           "attr": "", "want": want})

    def test_ok(self):
        self.assertEqual(self._c("lf", "lf")[0], "ok")
        self.assertEqual(self._c("crlf", "crlf")[0], "ok")

    def test_fail_crlf_when_lf_wanted(self):
        self.assertEqual(self._c("crlf", "lf")[0], "fail")

    def test_fail_mixed_when_lf_wanted(self):
        self.assertEqual(self._c("mixed", "lf")[0], "fail")

    def test_warn_lf_when_crlf_wanted(self):
        verdict, why = self._c("lf", "crlf")
        self.assertEqual(verdict, "warn")
        self.assertIn("CRLF", why)

    def test_skip_binary(self):
        self.assertEqual(self._c("-text", "lf")[0], "skip")

    def test_skip_empty_file(self):
        self.assertEqual(self._c("none", "lf")[0], "skip")

    def test_skip_no_requirement(self):
        self.assertEqual(self._c("crlf", None)[0], "skip")


class EndToEndTest(unittest.TestCase):
    """在临时 git repo 里造 CRLF，验证扫得到、修得掉、脏文件不被覆盖。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eoltest_")
        g = lambda *a: _git(self.tmp, *a)          # noqa: E731
        g("init", "-q")
        g("config", "user.email", "t@example.com")
        g("config", "user.name", "t")
        g("config", "core.autocrlf", "false")      # 让工作区行尾由我们自己控制
        Path(self.tmp, ".gitattributes").write_text(
            "* text=auto eol=lf\n", encoding="utf-8", newline="")
        Path(self.tmp, "a.json").write_text('{"a": 1}\n', encoding="utf-8", newline="")
        Path(self.tmp, "b.json").write_text('{"b": 2}\n', encoding="utf-8", newline="")
        g("add", "-A")
        g("commit", "-q", "-m", "init")
        # 把 a.json 写成 CRLF（只有行尾不同）
        Path(self.tmp, "a.json").write_bytes(b'{"a": 1}\r\n')
        # b.json 写成 CRLF **且**改内容（真实改动，不能被 fix 覆盖）
        Path(self.tmp, "b.json").write_bytes(b'{"b": 999}\r\n')
        self._saved_root = E.ROOT
        E.ROOT = Path(self.tmp)

    def tearDown(self):
        E.ROOT = self._saved_root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scan_finds_both(self):
        entries, err = E.scan()
        self.assertIsNone(err)
        res = E.summarize(entries)
        self.assertEqual(len(res["fail"]), 2)
        paths = {p for p, _ in res["fail"]}
        self.assertEqual(paths, {"a.json", "b.json"})

    def test_fix_skips_dirty_and_repairs_clean(self):
        entries, _ = E.scan()
        fixed, skipped, failed = E.fix(entries)
        self.assertEqual([p for p, _ in fixed], ["a.json"])
        self.assertEqual([p for p, _ in skipped], ["b.json"])
        self.assertEqual(failed, [])
        # a.json 回读必须真的是 LF
        self.assertEqual(Path(self.tmp, "a.json").read_bytes(), b'{"a": 1}\n')
        # b.json 的内容**原样保留**（没被 checkout-index 冲掉）
        self.assertEqual(Path(self.tmp, "b.json").read_bytes(), b'{"b": 999}\r\n')

    def test_verify_after_fix_is_clean(self):
        entries, _ = E.scan()
        fixed, _, _ = E.fix(entries)
        self.assertEqual(E.verify_fixed([p for p, _ in fixed]), [])

    def test_dry_run_does_not_touch_disk(self):
        entries, _ = E.scan()
        fixed, skipped, _ = E.fix(entries, dry_run=True)
        self.assertEqual([p for p, _ in fixed], ["a.json"])
        self.assertEqual([p for p, _ in skipped], ["b.json"])
        self.assertEqual(Path(self.tmp, "a.json").read_bytes(), b'{"a": 1}\r\n')

    def test_staged_filter(self):
        # ⚠ 关键：**纯行尾变化不会进 staged** —— text=auto 会在 add 时把工作区
        # CRLF 规范化成 LF，与 index 内容相同 ⇒ `git diff --cached` 为空。
        # 所以闸必须看**工作区**（w/crlf），只看 index 是哑的。
        # 能进 staged 的是「内容也变了」的文件，那种才需要拦。
        Path(self.tmp, "b.json").write_bytes(b'{"b": 3}\r\n')
        _git(self.tmp, "add", "b.json")
        flt = E.staged_paths()
        self.assertIn("b.json", flt)
        entries, _ = E.scan(flt)
        self.assertEqual([e["path"] for e in entries], ["b.json"])
        self.assertEqual(E.classify(entries[0])[0], "fail")


class RepoSanityTest(unittest.TestCase):
    """本仓库自己的闸不许是哑的：现在必须是干净的。"""

    def test_current_repo_has_no_fail(self):
        entries, err = E.scan()
        self.assertIsNone(err)
        res = E.summarize(entries)
        self.assertGreater(res["ok"] + res["skip"], 0, "一个文件都没扫到，闸是哑的")
        self.assertEqual(
            res["fail"], [],
            "本仓库仍有 %d 个文件的换行与 .gitattributes 不符，跑 "
            "python -X utf8 scripts/check_eol.py --fix" % len(res["fail"]))


if __name__ == "__main__":
    unittest.main()
