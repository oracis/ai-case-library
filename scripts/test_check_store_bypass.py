#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`check_store_bypass` 真值闸的回归测试（2026-12-14，P0-1）。

钉死两件事：
  1. 真正绕过 store 直写 `data/cases.json` / `data/candidates.json` 的写法必须抓得到
     —— 12-08 `_oneoff/fix_picoo_metrics_20261208.py` 就是这么把库/镜像写分叉的；
  2. 常见合法写法一个字都不许误报：`str.replace`、写到 out/ 或 tmp 的普通文件、
     `anti_cases.json`（名字里含 cases.json）、写了 `store-allow:` 的豁免行、
     已经 import store 的脚本。

跑法：
    cd scripts && python -X utf8 -m unittest test_check_store_bypass -v
"""
import io
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_store_bypass as M   # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="storegate_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def scan(self, src, name="probe.py"):
        p = os.path.join(self.dir, name)
        with io.open(p, "w", encoding="utf-8", newline="") as f:
            f.write(src)
        return M.scan_source(p)

    def lines(self, src, name="probe.py"):
        return [b["line"] for b in self.scan(src, name)]


class CatchRealBypass(_Base):
    """真绕过必须命中（认行号，避免「扫到别处」假通过）。"""

    def test_literal_open_write(self):
        src = (
            "import os\n"
            "DATA = os.path.join('D:', 'ai-case-library', 'data')\n"
            "def f():\n"
            "    with open(os.path.join(DATA, 'cases.json'), 'w', encoding='utf-8') as fp:\n"
            "        fp.write('[]')\n")
        self.assertEqual(self.lines(src), [4])

    def test_constant_then_open(self):
        # 事故脚本的形态：模块级常量 + 函数里 update_json
        src = (
            "import atomicio\n"
            "CASES = os.path.join(ROOT, 'data', 'cases.json')\n"
            "def main():\n"
            "    atomicio.update_json(CASES, transform, indent=2)\n")
        self.assertEqual(self.lines(src), [4])

    def test_argparse_default_then_args_path(self):
        src = (
            "import argparse, os\n"
            "CASES = os.path.join(ROOT, 'data', 'cases.json')\n"
            "def main():\n"
            "    ap = argparse.ArgumentParser()\n"
            "    ap.add_argument('--path', default=CASES)\n"
            "    args = ap.parse_args()\n"
            "    open(args.path, 'w').write('[]')\n")
        self.assertEqual(self.lines(src), [7])

    def test_argparse_literal_default(self):
        src = (
            "import argparse\n"
            "def main():\n"
            "    ap = argparse.ArgumentParser()\n"
            "    ap.add_argument('--path', default='data/cases.json')\n"
            "    args = ap.parse_args()\n"
            "    with open(args.path, 'w') as f:\n"
            "        pass\n")
        self.assertEqual(self.lines(src), [6])

    def test_fstring_and_concat_propagate(self):
        for rhs in ("f'{DATA}/cases.json'", "DATA + '/cases.json'",
                    "os.path.join(DATA, 'cases.json')",
                    "Path(DATA) / 'cases.json'"):
            src = (
                "import os\n"
                "DATA = '/x/data'\n"
                "def f():\n"
                "    p = %s\n"
                "    open(p, 'w').write('[]')\n" % rhs)
            self.assertEqual(self.lines(src), [5], rhs)

    def test_path_method_writers(self):
        src = (
            "from pathlib import Path\n"
            "P = Path('/x/data/cases.json')\n"
            "P.write_text('[]')\n")
        self.assertEqual(self.lines(src), [3])

    def test_shutil_copy_target_and_os_replace(self):
        src = (
            "import os, shutil\n"
            "CASES = '/x/data/cases.json'\n"
            "shutil.copy2('/tmp/new.json', CASES)\n"
            "os.replace('/tmp/new.json', CASES)\n")
        self.assertEqual(self.lines(src), [3, 4])

    def test_candidates_needs_candidate_store(self):
        src = (
            "def f():\n"
            "    open('data/candidates.json', 'w').write('[]')\n")
        self.assertEqual(self.lines(src), [2])

    def test_direct_from_atomicio_import(self):
        src = (
            "from atomicio import write_json\n"
            "CASES = 'data/cases.json'\n"
            "write_json(CASES, [], indent=2)\n")
        self.assertEqual(self.lines(src), [3])


class NoFalsePositives(_Base):
    """合法写法不许误报（这些都曾在初版闸里红过或容易红）。"""

    def test_str_replace_is_not_os_replace(self):
        src = (
            "def clean(hay):\n"
            "    out = hay.replace('\\n', ' ')\n"
            "    return out.replace('x', 'y')\n")
        self.assertEqual(self.scan(src), [])

    def test_reassign_kills_taint(self):
        src = (
            "import os\n"
            "CASES = '/x/data/cases.json'\n"
            "def f(outdir):\n"
            "    p = CASES\n"
            "    p = os.path.join(outdir, 'article.html')\n"
            "    open(p, 'w').write('x')\n")
        self.assertEqual(self.scan(src), [])

    def test_other_function_short_name_does_not_leak(self):
        src = (
            "import os\n"
            "CASES = '/x/data/cases.json'\n"
            "def read_it():\n"
            "    p = CASES\n"
            "    return open(p).read()\n"
            "def write_other(outdir):\n"
            "    p = os.path.join(outdir, 'cover.png')\n"
            "    open(p, 'wb').write(b'x')\n")
        self.assertEqual(self.scan(src), [])

    def test_anti_cases_json_is_another_file(self):
        src = (
            "import os, atomicio\n"
            "OUT = os.path.join(ROOT, 'data', 'anti_cases.json')\n"
            "atomicio.write_json(OUT, {}, indent=2)\n")
        self.assertEqual(self.scan(src), [])

    def test_backup_copy_to_tmp_is_not_a_write_to_data(self):
        src = (
            "import os, shutil\n"
            "CASES = '/x/data/cases.json'\n"
            "def backup(tmp):\n"
            "    shutil.copy2(CASES, os.path.join(tmp, 'snapshot.json'))\n")
        self.assertEqual(self.scan(src), [])

    def test_same_name_backup_to_tmp_needs_pragma(self):
        # 目标名也叫 cases.json 时分不清写到哪，闸宁可误报；加 pragma 即可放行
        src = (
            "import os, shutil\n"
            "CASES = '/x/data/cases.json'\n"
            "def backup(tmp):\n"
            "    shutil.copy2(CASES, os.path.join(tmp, 'cases.json'))  # store-allow: 备份到 tmp\n")
        self.assertEqual(self.scan(src), [])

    def test_import_store_exempts_file(self):
        src = (
            "import case_store as CS\n"
            "CASES = 'data/cases.json'\n"
            "def f():\n"
            "    open(CASES, 'w').write('[]')\n")
        self.assertEqual(self.scan(src), [])

    def test_import_candidate_store_exempts_candidates(self):
        src = (
            "import candidate_store\n"
            "def f():\n"
            "    open('data/candidates.json', 'w').write('[]')\n")
        self.assertEqual(self.scan(src), [])

    def test_store_allow_inline_and_above(self):
        src = (
            "CASES = 'data/cases.json'\n"
            "open(CASES, 'w').write('[]')  # store-allow: 离线单测出口\n")
        self.assertEqual(self.scan(src), [])
        src2 = (
            "CASES = 'data/cases.json'\n"
            "def f():\n"
            "    # store-allow: e2e 探针自备备份\n"
            "    open(CASES, 'w').write('[]')\n")
        self.assertEqual(self.scan(src2), [])

    def test_test_files_are_skipped(self):
        src = (
            "CASES = 'data/cases.json'\n"
            "open(CASES, 'w').write('[]')\n")
        self.assertEqual(self.scan(src, name="test_probe.py"), [])
        self.assertEqual(self.lines(src, name="probe.py"), [2])

    def test_read_only_open_is_ignored(self):
        src = (
            "CASES = 'data/cases.json'\n"
            "data = open(CASES, encoding='utf-8').read()\n")
        self.assertEqual(self.scan(src), [])


class Helpers(unittest.TestCase):
    def test_mentions_whole_filename(self):
        self.assertTrue(M._mentions("data/cases.json", "cases.json"))
        self.assertTrue(M._mentions("'cases.json'", "cases.json"))
        self.assertFalse(M._mentions("anti_cases.json", "cases.json"))
        self.assertFalse(M._mentions("my_cases.json.bak", "cases.json"))

    def test_repo_itself_is_clean(self):
        """全仓现状必须全绿（历史事故脚本在 _oneoff/ 归档里不参与全仓扫描）。"""
        self.assertEqual(M.scan_paths(M.all_py()), [])


if __name__ == "__main__":
    unittest.main()
