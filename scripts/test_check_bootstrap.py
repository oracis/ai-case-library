#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`check_bootstrap` 入口样板闸的回归测试（2026-12-14，P1-1）。

钉死三件事：
  1. 新脚本又手写入口样板（模块顶层用 `__file__` 算 ROOT / HERE / sys.path）必须抓得到
     —— 三种历史写法（`dirname(dirname(abspath(__file__)))`、先 `HERE` 再 `dirname`、
     `Path(__file__).resolve().parents[1]`）都认行号；
  2. 函数 / 类 / lambda 体内的 `__file__`、注释与字符串里的字面、`from _bootstrap
     import ...` 的合法写法一个字都不许误报；
  3. 过滤口径：`test_*` / `_t_*` / `_oneoff/` / `fixtures/` / `tmp/` / `_bootstrap.py`
     / `check_bootstrap.py` 不查；非 `scripts/` 路径与仓库外文件不查。

跑法：
    cd scripts && python -X utf8 -m unittest test_check_bootstrap -v
"""
import importlib
import io
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _bootstrap as B             # noqa: E402
import check_bootstrap as M        # noqa: E402


class _Base(unittest.TestCase):
    def scan(self, src, rel="scripts/probe.py"):
        return M.scan_text(rel, src)

    def lines(self, src, rel="scripts/probe.py"):
        return [b["line"] for b in self.scan(src, rel)]


class CatchRealBoilerplate(_Base):
    """新文件手写入口样板必须命中（认行号，避免「扫到别处」假通过）。"""

    def test_root_dirname_dirname(self):
        src = ("import os\n"
               "ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n")
        self.assertEqual(self.lines(src), [2])

    def test_here_then_path_insert(self):
        src = ("import os, sys\n"
               "HERE = os.path.dirname(os.path.abspath(__file__))\n"
               "sys.path.insert(0, HERE)\n"
               "ROOT = os.path.dirname(HERE)\n")
        self.assertEqual(self.lines(src), [2])

    def test_sys_path_insert_only(self):
        src = ("import os, sys\n"
               "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n")
        self.assertEqual(self.lines(src), [2])

    def test_pathlib_parents(self):
        src = ("from pathlib import Path\n"
               "ROOT = Path(__file__).resolve().parents[1]\n"
               "HERE = Path(__file__).resolve().parent\n")
        self.assertEqual(self.lines(src), [2, 3])

    def test_toplevel_if_block_counts(self):
        src = ("import os\n"
               "if True:\n"
               "    ROOT = os.path.dirname(__file__)\n")
        self.assertEqual(self.lines(src), [3])

    def test_code_field_is_stripped_line(self):
        src = ("import os\n"
               "ROOT = os.path.dirname(os.path.abspath(__file__))\n")
        hits = self.scan(src)
        self.assertEqual(hits[0]["file"], "scripts/probe.py")
        self.assertIn("ROOT =", hits[0]["code"])


class NoFalsePositives(_Base):
    """合法写法不许误报。"""

    def test_from_bootstrap_is_clean(self):
        src = ("import os\n"
               "import sys\n"
               "from _bootstrap import DATA, ROOT, SCRIPTS\n"
               "DATA = os.path.join(ROOT, 'data')\n")
        self.assertEqual(self.scan(src), [])

    def test_function_body_ignored(self):
        src = ("import os\n"
               "def where():\n"
               "    return os.path.dirname(os.path.abspath(__file__))\n")
        self.assertEqual(self.scan(src), [])

    def test_class_and_lambda_ignored(self):
        src = ("import os\n"
               "class C:\n"
               "    P = os.path.dirname(__file__)\n"
               "get = lambda: os.path.dirname(__file__)\n")
        self.assertEqual(self.scan(src), [])

    def test_comment_and_string_ignored(self):
        src = ("# ROOT = os.path.dirname(__file__)\n"
               'HELP = "用法：%s" % "__file__"\n')
        self.assertEqual(self.scan(src), [])

    def test_bootstrap_allow_inline(self):
        src = ("import os\n"
               "ME = os.path.abspath(__file__)  # bootstrap-allow: 打印自身路径\n")
        self.assertEqual(self.scan(src), [])

    def test_bootstrap_allow_above(self):
        src = ("import os\n"
               "# bootstrap-allow: 确实要算自身路径\n"
               "ME = os.path.abspath(__file__)\n")
        self.assertEqual(self.scan(src), [])

    def test_bootstrap_allow_too_far_above_does_not_apply(self):
        src = ("# bootstrap-allow: 离太远不算\n"
               "import os\n"
               "\n"
               "\n"
               "\n"
               "ME = os.path.abspath(__file__)\n")
        self.assertEqual(self.lines(src), [6])

    def test_syntax_error_returns_empty(self):
        src = "def broken(:\n    ROOT = os.path.dirname(__file__)\n"
        self.assertEqual(self.scan(src), [])


class CandidateFilter(unittest.TestCase):
    """哪些路径算「新增入口脚本」。"""

    def test_scripts_py_is_candidate(self):
        self.assertTrue(M._is_candidate("scripts/probe.py"))
        self.assertTrue(M._is_candidate("scripts/sub/probe.py"))
        self.assertTrue(M._is_candidate("scripts\\probe.py"))

    def test_tests_and_guards_skipped(self):
        for rel in ("scripts/test_probe.py", "scripts/_t_probe.py",
                    "scripts/_bootstrap.py", "scripts/check_bootstrap.py"):
            self.assertFalse(M._is_candidate(rel), rel)

    def test_archive_dirs_skipped(self):
        for rel in ("scripts/_oneoff/one.py", "scripts/fixtures/x.py",
                    "scripts/tmp/x.py", "scripts/__pycache__/x.py"):
            self.assertFalse(M._is_candidate(rel), rel)

    def test_non_scripts_paths_skipped(self):
        for rel in ("probe.py", "gui/x.py", "docs/scripts/x.py",
                    "scripts/x.txt", "scripts/x.pyc"):
            self.assertFalse(M._is_candidate(rel), rel)

    def test_scan_source_outside_repo_is_skipped(self):
        d = tempfile.mkdtemp(prefix="bootgate_")
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "probe.py")
        with io.open(p, "w", encoding="utf-8", newline="") as f:
            f.write("import os\nROOT = os.path.dirname(__file__)\n")
        self.assertEqual(M.scan_source(p), [])

    def test_repo_checked_files_are_clean(self):
        """本次提交的全部 staged 新增脚本必须全绿（P1-1 落地即验收）。"""
        self.assertEqual(M.scan_paths(M.staged_new_files()), [])


class BootstrapModule(unittest.TestCase):
    """`scripts/_bootstrap.py` 自身：三个常量口径 + sys.path 幂等。"""

    def test_constants(self):
        self.assertEqual(B.SCRIPTS, HERE)
        self.assertEqual(B.ROOT, os.path.dirname(HERE))
        self.assertEqual(B.DATA, os.path.join(B.ROOT, "data"))
        self.assertTrue(os.path.isdir(B.SCRIPTS))
        self.assertTrue(os.path.isdir(B.DATA))

    def test_sys_path_bootstrapped_idempotent(self):
        # 跑测试的方式不同（cd scripts / 根目录 -m）sys.path 里本来就可能已有脚本目录，
        # 所以不比绝对条数，只钉「reload 不再多插一份」。
        self.assertIn(B.SCRIPTS, sys.path)
        self.assertIn(B.ROOT, sys.path)
        before_s = sys.path.count(B.SCRIPTS)
        before_r = sys.path.count(B.ROOT)
        importlib.reload(B)
        self.assertEqual(sys.path.count(B.SCRIPTS), before_s)
        self.assertEqual(sys.path.count(B.ROOT), before_r)


if __name__ == "__main__":
    unittest.main()
