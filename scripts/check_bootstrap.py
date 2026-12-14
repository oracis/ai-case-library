#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""入口样板闸：**新增**脚本一律走 `scripts/_bootstrap.py`，不许再手写 ROOT/sys.path 样板。

为什么要有这道闸（2026-12-14，P1-1）
------------------------------------
`scripts/` 下 200+ 个存量脚本各写各的入口样板：`__file__` 上跳两层、先 `HERE`
再 `dirname`、`Path(__file__).resolve().parents[1]` 三种口径并存，还出现过手写
`/c/...` / `C:/...` 的路径字面量（Git Bash 的 `/c/` 进 Windows Python 是「不存在
的路径」，`isfile` 静默 False）。`scripts/_bootstrap.py` 把这三件事收成一处：
导出 `ROOT` / `SCRIPTS` / `DATA`，并把两个目录幂等放进 `sys.path`。

存量脚本按 `docs/CODE_STYLE.md` 的「改到就顺带修」分批替换，**不做全局机械替换**
（200+ 文件的纯样板 diff 没法审）；这道闸只拦**新文件** —— 新脚本再手写样板就 FAIL。

判据（AST，不靠正则猜）
------------------------
只看「新文件」（默认：未跟踪 + staged 新增；`--staged`：仅 staged 新增）：
  1. **模块顶层出现 `__file__`** —— 即视作在自制入口样板。典型命中：
       * `ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))`
       * `HERE = os.path.dirname(os.path.abspath(__file__))`
       * `sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))`
       * `ROOT = Path(__file__).resolve().parents[1]`
     顶层 `if/try/with/for` 块里的也算；**函数/类/lambda 体内不算**（那是运行期
     逻辑，不是入口样板；`def f(): return os.path.dirname(__file__)` 不拦）。
  2. **豁免**：该行或上方 3 行写 `bootstrap-allow: 原因`（例如测试脚本、确实要
     打印自身路径的一次性工具）。与 `store-allow:` 同一套写法。
  3. **不查**：`test_*.py`、`_t_*.py`、`_oneoff/`、`fixtures/`、`tmp/`、
     `_bootstrap.py` 自己、以及本文件。

用法
----
    python -X utf8 scripts/check_bootstrap.py            # 本机：未跟踪 + staged 新增
    python -X utf8 scripts/check_bootstrap.py --staged   # pre-commit 用
    python -X utf8 scripts/check_bootstrap.py --json

退出码：0 全过｜1 有 FAIL｜2 环境问题（git 不可用等）
"""
import argparse
import ast
import io
import json
import os
import subprocess
import sys

from _bootstrap import ROOT, SCRIPTS

#: 闸自己的豁免名单（它们本来就该用 __file__ 算路径，或本身是闸/样板）
SKIP_FILES = {"_bootstrap.py", "check_bootstrap.py"}

#: 这些目录里的新文件不是「入口脚本」，不查
SKIP_DIRS = {"_oneoff", "fixtures", "tmp", "__pycache__", ".git",
             "node_modules", "_backups"}

#: 单行豁免标记（与 store-allow: 同款：同行或上方 3 行）
ALLOW_MARK = "bootstrap-allow:"


class _FileUseVisitor(ast.NodeVisitor):
    """收集模块顶层的 `__file__` 引用行号；不进入函数 / 类 / lambda 体内。"""

    def __init__(self):
        self.lines = set()

    def visit_Name(self, node):
        if node.id == "__file__":
            self.lines.add(node.lineno)

    def visit_FunctionDef(self, node):
        return                      # 函数体是运行期逻辑，不算入口样板

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        return

    def visit_Lambda(self, node):
        return


def _is_candidate(rel):
    """rel（相对仓库根、/ 分隔）是不是这道闸要查的新增脚本。"""
    rel = rel.replace("\\", "/")
    parts = rel.split("/")
    if len(parts) < 2 or parts[0] != "scripts" or not rel.endswith(".py"):
        return False
    if any(p in SKIP_DIRS for p in parts[1:-1]):
        return False
    base = parts[-1]
    if base in SKIP_FILES:
        return False
    if base.startswith("test_") or base.startswith("_t_"):
        return False
    return True


def _rel(path):
    """仓库内路径 → 相对仓库根的 / 路径（仓库外的文件按绝对路径显示）。"""
    ap = os.path.abspath(path)
    try:
        r = os.path.relpath(ap, ROOT)
    except ValueError:                      # Windows 跨盘符
        return ap
    if r.startswith(".."):
        return ap
    return r.replace("\\", "/")


def _allowed(lines, idx):
    """第 idx 行（0 基）或上方 3 行内有没有 `bootstrap-allow:` 豁免。"""
    for i in range(max(0, idx - 3), min(len(lines), idx + 1)):
        if ALLOW_MARK in lines[i]:
            return True
    return False


def scan_text(rel, text):
    """扫一段源码（rel 为仓库相对路径，/ 分隔），返回命中 [{file, line, code}]。

    与 `scan_source` 拆开是为了单测：临时文件在仓库外，`_is_candidate`
    会按路径判它「不是新增脚本」，而这里直接按给定 rel 判。
    """
    rel = rel.replace("\\", "/")
    if not _is_candidate(rel):
        return []
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError:
        return []                           # 语法错不归这道闸管（别掩盖真问题）
    lines = text.splitlines()
    hits = set()
    for stmt in tree.body:
        v = _FileUseVisitor()
        v.visit(stmt)
        hits |= v.lines
    out = []
    for ln in sorted(hits):
        if 0 < ln <= len(lines) and _allowed(lines, ln - 1):
            continue
        out.append({
            "file": rel, "line": ln,
            "code": (lines[ln - 1].strip() if 0 < ln <= len(lines) else "")[:120],
        })
    return out


def scan_source(path):
    """扫一个 .py 文件，返回命中列表 [{file, line, code}]（只读，不写盘）。"""
    rel = _rel(path)
    if not _is_candidate(rel):
        return []
    try:
        with io.open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    return scan_text(rel, text)


def scan_paths(paths):
    bad = []
    for p in paths:
        bad.extend(scan_source(p))
    return bad


def _git_lines(args):
    out = subprocess.run(["git"] + args, cwd=ROOT,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace")[:200])
    return [n.strip() for n in out.stdout.decode("utf-8", "replace").splitlines()
            if n.strip()]


def _filter(names):
    return [os.path.join(ROOT, n.replace("/", os.sep)) for n in names
            if _is_candidate(n) and os.path.isfile(
                os.path.join(ROOT, n.replace("/", os.sep)))]


def staged_new_files():
    """staged 且状态为新增（A）的 scripts 新脚本。"""
    return _filter(_git_lines(["diff", "--cached", "--name-only", "--diff-filter=A"]))


def untracked_new_files():
    """未跟踪（且未被 .gitignore 忽略）的 scripts 新脚本。"""
    return _filter(_git_lines(["ls-files", "--others", "--exclude-standard", "--",
                               "scripts"]))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="入口样板闸：新增脚本一律 from _bootstrap import ROOT/DATA/SCRIPTS")
    ap.add_argument("--staged", action="store_true",
                    help="只查 staged 新增的 .py（pre-commit 用）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args(argv)

    try:
        if a.staged:
            files = staged_new_files()
        else:
            seen, files = set(), []
            for p in staged_new_files() + untracked_new_files():
                if p not in seen:
                    seen.add(p)
                    files.append(p)
    except (RuntimeError, OSError) as e:
        print("[bootstrap 闸] 拿不到新文件清单：%s" % e)
        return 2

    bad = scan_paths(files)
    if a.json:
        print(json.dumps({"ok": not bad, "checked": [_rel(p) for p in files],
                          "bad": bad}, ensure_ascii=False, indent=1))
        return 0 if not bad else 1

    print("[bootstrap 闸] 查了 %d 个新增脚本" % len(files))
    if bad:
        print("\n✗ 新脚本又手写入口样板（模块顶层用了 __file__）：")
        for b in bad:
            print("   %s:%d  %s" % (b["file"], b["line"], b["code"]))
        print("   ⇒ 改用统一入口样板：`from _bootstrap import DATA, ROOT, SCRIPTS`")
        print("     （scripts/_bootstrap.py 已导出三个绝对路径常量并引导 sys.path）")
        print("   ⇒ 确需自己算 __file__（如打印自身路径）→ 该行或上方 3 行写")
        print("     `bootstrap-allow: 原因`")
        print("\n合计 FAIL %d 条。" % len(bad))
        return 1
    print("✓ 新增脚本没有手写入口样板。")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
