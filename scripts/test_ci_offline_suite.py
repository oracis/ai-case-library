#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ci_offline_suite.py 白名单自身的回归锁（2026-12-16）。

钉死两件容易复发的事：
  1. 4 个从红灯收回的模块（test_fit_ready / test_score_value_parity /
     test_jargon / test_make_article）必须在册 —— 防止白名单再次过期，
     无人察觉地把本该跑的测试排除在 CI 门外。
  2. 脚本式测试（无 unittest.TestCase）必须在 SCRIPT_TESTS 组、**不能**
     混进 SUITE —— `-m unittest` 加载脚本式文件得 0 项，会假绿。
  3. 2026-12-16 工具 B/C/D 的 test_fix_published_at / test_fix_case_fields /
     test_ingest_cases 也钉在 SUITE（TOOL_B_ADDED / TOOL_C_ADDED / TOOL_D_ADDED）。

只读，不跑被测测试本身（那是 CI 套件的事），只检查白名单声明与文件事实。
"""
import ast
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ci_offline_suite as CS  # noqa: E402

RECOVERED = ("test_fit_ready", "test_score_value_parity",
             "test_jargon", "test_make_article")
# 2026-12-16 P1：正式对账脚本的测试，本地早有但 CI 白名单漏收，一并钉死。
P1_ADDED = ("test_pub_reconcile", "test_repair_manifest_fields", "test_backfill_remote_id")
# 2026-12-16 工具B/C/D：新增的 published_at / case 字段修正 / 批量造册测试也钉进 SUITE，防漏收。
TOOL_B_ADDED = ("test_fix_published_at",)
TOOL_C_ADDED = ("test_fix_case_fields",)
TOOL_D_ADDED = ("test_ingest_cases",)


def _has_unittest_case(name):
    """文件里是否定义了 unittest.TestCase 子类（AST，不 import 避免副作用）。"""
    path = os.path.join(HERE, name + ".py")
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                label = ast.dump(base)
                if "TestCase" in label:
                    return True
    return False


class TestSuiteRoster(unittest.TestCase):
    def test_recovered_reds_are_all_registered(self):
        registered = set(CS.SUITE) | set(CS.SCRIPT_TESTS)
        for name in RECOVERED:
            self.assertIn(name, registered, "%s 又被移出 CI 白名单了" % name)

    def test_p1_added_are_registered(self):
        for name in P1_ADDED:
            self.assertIn(name, CS.SUITE, "%s 又被移出 CI 白名单了" % name)
            self.assertTrue(_has_unittest_case(name),
                            "%s 没有 TestCase，放进 SUITE 会 0 项假绿" % name)

    def test_tool_b_added_is_registered(self):
        for name in TOOL_B_ADDED:
            self.assertIn(name, CS.SUITE, "%s 又被移出 CI 白名单了" % name)
            self.assertTrue(_has_unittest_case(name),
                            "%s 没有 TestCase，放进 SUITE 会 0 项假绿" % name)

    def test_tool_c_added_is_registered(self):
        for name in TOOL_C_ADDED:
            self.assertIn(name, CS.SUITE, "%s 又被移出 CI 白名单了" % name)
            self.assertTrue(_has_unittest_case(name),
                            "%s 没有 TestCase，放进 SUITE 会 0 项假绿" % name)

    def test_tool_d_added_is_registered(self):
        for name in TOOL_D_ADDED:
            self.assertIn(name, CS.SUITE, "%s 又被移出 CI 白名单了" % name)
            self.assertTrue(_has_unittest_case(name),
                            "%s 没有 TestCase，放进 SUITE 会 0 项假绿" % name)

    def test_script_tests_are_not_in_unittest_suite(self):
        overlap = set(CS.SUITE) & set(CS.SCRIPT_TESTS)
        self.assertEqual(overlap, set(), "脚本式测试不能同时进 SUITE（会 0 项假绿）")

    def test_script_group_entries_are_genuinely_script_style(self):
        for name in CS.SCRIPT_TESTS:
            self.assertFalse(_has_unittest_case(name),
                             "%s 有 TestCase，应挪回 SUITE 而非脚本组" % name)

    def test_unittest_group_entries_have_testcase(self):
        # 只查新收回的 3 个 unittest 式模块，存量模块的历史形态不在此锁范围。
        for name in ("test_fit_ready", "test_score_value_parity", "test_jargon"):
            self.assertTrue(_has_unittest_case(name),
                            "%s 没有 TestCase，放进 SUITE 会 0 项假绿" % name)


if __name__ == "__main__":
    unittest.main()
