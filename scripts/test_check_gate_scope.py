#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_gate_scope 的回归锁（2026-12-04）。

守的是「判定范围」这件事本身：它一旦判松，钩子该跑的测试被跳过，闸形同
虚设；一旦判宽（把整个 scripts/ 都算进来），每次提交都白等几秒，闸迟早被
`--no-verify` 绕开。所以这里把三件事钉死：

  ① 闭包该含什么：入口自身、一级/二级 import、**入口自己的懒加载**
  ② 闭包不该含什么：下游模块的懒加载（wechat_publish 里 import wechat_sync
     是命令分发，跟 B 站无关）、标准库、scripts/ 之外的东西
  ③ 判不了时必须 ERR（退出码 2）而不是 SKIP —— 宁可慢一次，不可漏一次

全离线：只读文本，不跑 git（git 部分用 mock）。
跑法：cd scripts && python -X utf8 -m unittest test_check_gate_scope -v
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_gate_scope as C  # noqa: E402

ENTRY = "bilibili_publish"


def broken_py():
    """写一个语法错的 .py，返回路径（调用方负责删）。"""
    fd, p = tempfile.mkstemp(suffix=".py")
    os.close(fd)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write("def broken(:\n    pass\n")
    return p


class TestImports(unittest.TestCase):
    def test_模块级导入不含下游懒加载(self):
        shallow = C._imports_of(HERE / "wechat_publish.py")
        self.assertIn("db", shallow)
        self.assertNotIn("wechat_sync", shallow,
                         "wechat_sync 是函数里懒加载的，模块级不该出现")

    def test_deep_才看得到懒加载(self):
        deep = C._imports_of(HERE / "wechat_publish.py", deep=True)
        self.assertIn("wechat_sync", deep)
        # P1-3（#329 从属，3fcda9f）把 `_editor_ui_residue` 及懒加载
        # `import publish_guard` 抽到了 wechat_text.py；wechat_publish 顶层
        # `import wechat_text as _wt` 并 re-export。因此断言跟着判据的真实
        # 所在走，同时钉死 re-export 链路，避免把旧位置写回生产代码。
        self.assertIn("wechat_text", C._imports_of(HERE / "wechat_publish.py"))
        text_deep = C._imports_of(HERE / "wechat_text.py", deep=True)
        self.assertIn("publish_guard", text_deep)

    def test_语法错返回None而不是空集(self):
        p = broken_py()
        try:
            self.assertIsNone(C._imports_of(p),
                              "返回空集会被当成「没有依赖」，静默判成 SKIP")
        finally:
            os.remove(p)

    def test_条件导入算模块级(self):
        """`try: import x` / `if: import y` 是导入时就执行的，必须算。"""
        shallow = C._imports_of(HERE / "check_gate_scope.py")
        self.assertIsNotNone(shallow)
        self.assertIn("ast", shallow)


class TestClosure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.deps = C.closure([ENTRY])

    def test_含入口自身(self):
        self.assertIn(ENTRY, self.deps)

    def test_含一级依赖(self):
        self.assertIn("cdp_core", self.deps)      # wechat_publish 顶层导入

    def test_含二级依赖(self):
        self.assertIn("text_clean", self.deps)    # bili → wechat_publish → text_clean

    def test_含入口自己的懒加载(self):
        for m in ("fifo_content_gate", "ledger", "chrome_cdp_launch"):
            self.assertIn(m, self.deps,
                          "%s 是 publish_one 里真会跑到的懒加载" % m)

    def test_不含下游模块的懒加载(self):
        self.assertNotIn("wechat_sync", self.deps,
                         "那是公众号命令分发的懒加载，改它不该触发 B 站测试")

    def test_不含标准库(self):
        for m in ("json", "os", "time", "unicodedata"):
            self.assertNotIn(m, self.deps)

    def test_值都是仓库相对路径(self):
        for path in self.deps.values():
            self.assertTrue(path.startswith("scripts/"), path)
            self.assertTrue((C.ROOT / path).is_file(), path)

    def test_入口不存在抛ScopeError(self):
        with self.assertRaises(C.ScopeError):
            C.closure(["no_such_module_xyz"])

    def test_入口语法错抛ScopeError(self):
        p = broken_py()
        try:
            with mock.patch.object(C, "_module_file", return_value=Path(p)):
                with self.assertRaises(C.ScopeError):
                    C.closure(["fake"])
        finally:
            os.remove(p)


class TestDecide(unittest.TestCase):
    def test_命中入口文件(self):
        need, why = C.decide(["scripts/bilibili_publish.py"], [ENTRY])
        self.assertTrue(need)
        self.assertIn("bilibili_publish.py", why)

    def test_命中依赖文件(self):
        need, _ = C.decide(["scripts/publish_guard.py"], [ENTRY])
        self.assertTrue(need, "publish_guard 在闭包里，改了必须跑")

    def test_未命中无关脚本(self):
        need, why = C.decide(["scripts/check_eol.py"], [ENTRY])
        self.assertFalse(need)
        self.assertIn("依赖闭包", why)

    def test_未命中数据与文档(self):
        for f in ("data/publish_manifest.json", "docs/CHANGELOG.md"):
            need, _ = C.decide([f], [ENTRY])
            self.assertFalse(need, f)

    def test_空改动静默跳过(self):
        need, why = C.decide([], [ENTRY])
        self.assertFalse(need)
        self.assertIn("暂存区为空", why)

    def test_also把测试文件算相关(self):
        rel = "scripts/test_bilibili_publish.py"
        self.assertFalse(C.decide([rel], [ENTRY])[0])
        self.assertTrue(C.decide([rel], [ENTRY], also=[rel])[0])

    def test_also支持绝对路径(self):
        p = C.ROOT / "scripts" / "test_bili_settle.py"
        need, _ = C.decide(["scripts/test_bili_settle.py"], [ENTRY],
                           also=[str(p)])
        self.assertTrue(need)

    def test_多入口任一命中即可(self):
        need, why = C.decide(["scripts/check_eol.py"], [ENTRY, "check_eol"])
        self.assertTrue(need)
        self.assertIn("check_eol", why)


class TestMain(unittest.TestCase):
    def test_该跑返回0(self):
        rc = C.main(["--files", "scripts/bilibili_publish.py", "--entry", ENTRY])
        self.assertEqual(rc, 0)

    def test_可跳过返回10(self):
        rc = C.main(["--files", "docs/CHANGELOG.md", "--entry", ENTRY])
        self.assertEqual(rc, C.SKIP_RC)

    def test_入口不存在返回2(self):
        rc = C.main(["--files", "scripts/db.py", "--entry", "nope_xyz"])
        self.assertEqual(rc, C.ERR_RC, "判不了必须按「该跑」处理，不能静默跳过")

    def test_git读不到也返回2(self):
        bad = subprocess.CompletedProcess(args=[], returncode=128,
                                          stdout="", stderr="not a git repo")
        with mock.patch.object(C.subprocess, "run", return_value=bad):
            rc = C.main(["--staged", "--entry", ENTRY])
        self.assertEqual(rc, C.ERR_RC)

    def test_staged走git输出(self):
        ok = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout="scripts/bili_draft_api.py\ndocs/x.md\n", stderr="")
        with mock.patch.object(C.subprocess, "run", return_value=ok):
            rc = C.main(["--staged", "--entry", ENTRY])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
