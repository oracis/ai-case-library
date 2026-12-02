#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""检查**写入源**是否会产出 CRLF —— 与 `check_eol.py` 互补。

`check_eol.py` 看的是「磁盘现状」（结果），本脚本看的是「代码怎么写」（原因）。
两者都要有：结果闸能拦住任何来源的污染，来源闸能在写代码时就报错，
不必等到跑完脚本、`git status` 又静默容忍（`text=auto eol=lf` 会把工作区
CRLF 规范化成 LF 再比 blob，内容相等 ⇒ 什么都不报，这是「修完又反复」的根因）。

四类判据（AST，不靠正则猜）：

  R1 `open(target, "w")` 文本模式且没传 `newline=`      → Windows 会把 \\n 翻成 \\r\\n
  R2 `Path.write_text(...)` 没传 `newline=`             → 默认 newline=None，同样翻译
  R3 显式 `newline="\\r\\n"`                            → 无条件写 CRLF，必定违规
  R4 显式 `.replace("\\n", "\\r\\n")`                   → 同上（2026-12-01 之前
     verifications.json 反复变 CRLF 的直接原因就是这类代码）

R1/R2 按**写入目标**分级：
  FAIL 目标落在被跟踪目录（data/ drafts/ out/articles/ docs/ public/ …）
  WARN 目标无法静态判定（通常是循环变量，如 `for p in files: open(p,"w")`）
R3/R4 一律 FAIL——显式要 CRLF 就是明确违规，与目标无关。

放行方式：
  · 测试文件（`test_*.py`）整体跳过，它们故意造 CRLF 输入来测「不许跟随」；
  · 单个文件/单行确有正当理由，在**同一行或上方 3 行**写 `eol-allow: 原因`。
    例：给别的仓库写 README 时得跟随目标仓库的行尾。

用法：
  python -X utf8 scripts/check_write_eol.py            # 全量
  python -X utf8 scripts/check_write_eol.py --staged    # 只看本次提交的 .py（pre-commit）
  python -X utf8 scripts/check_write_eol.py --strict    # WARN 也算失败
  python -X utf8 scripts/check_write_eol.py --json
退出码：0 无 FAIL｜1 有 FAIL｜2 环境错误
"""
import argparse
import ast
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN_DIRS = ("scripts", "admin", "miniprogram")

# 只有这些前缀才是「被 git 跟踪的产物/台账」；out/ 下只有 articles 被跟踪
TRACKED_PREFIX = ("data/", "drafts/", "out/articles/", "docs/", "public/",
                  "miniprogram/", "admin/", "content/")
SCRATCH_HINT = ("tmp", "temp", "scratch", "debug", "probe", "sample",
                "fixture", "report", "log", ".cache")

TEXT_WRITE_MODES = {"w", "a", "w+", "a+", "wt", "at", "w+t", "a+t"}
PRAGMA = "eol-allow"


def _norm(p):
    """相对仓库根显示；跨盘（临时目录在别的盘）时退化成原路径，别抛异常。"""
    try:
        return os.path.relpath(p, ROOT).replace("\\", "/")
    except ValueError:
        return p.replace("\\", "/")


def _has_pragma(lines, lineno):
    lo = max(0, lineno - 4)
    return any(PRAGMA in lines[i] for i in range(lo, min(len(lines), lineno)))


def _scope(target):
    """把写目标分成 tracked / scratch / unknown。"""
    t = target.lower()
    for p in TRACKED_PREFIX:
        if '"%s' % p in t or "'%s" % p in t or ('"%s"' % p.rstrip("/")) in t \
                or ("'%s'" % p.rstrip("/")) in t:
            return "tracked"
    for h in SCRATCH_HINT:
        if h in t:
            return "scratch"
    return "unknown"


def _target_src(node, src):
    if not node.args:
        return ""
    try:
        seg = ast.get_source_segment(src, node.args[0]) or ""
    except Exception:
        seg = ""
    return " ".join(seg.split())


def _open_mode(node):
    mode = None
    if len(node.args) >= 2:
        a = node.args[1]
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            mode = a.value
    for kw in node.keywords:
        if kw.arg == "mode":
            mode = kw.value.value if isinstance(kw.value, ast.Constant) else "<dyn>"
    return "r" if mode is None else mode


def _newline_ok(node):
    """True 表示显式给了安全的 newline；False 表示没给；'dyn' 表示传了变量。"""
    for kw in node.keywords:
        if kw.arg == "newline":
            v = kw.value
            if isinstance(v, ast.Constant):
                if v.value is None:
                    return False
                if v.value == "\r\n":
                    return "crlf"
                return True
            return "dyn"
    return False


def scan_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
    except (OSError, UnicodeDecodeError):
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    lines = src.split("\n")

    # atomicio 的封装默认 newline=""，是安全实现本身；按名字匹配会全误报
    safe_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "atomicio":
            for a in node.names:
                safe_names.add(a.asname or a.name)

    problems = []

    def add(lineno, level, rule, msg, target=""):
        if _has_pragma(lines, lineno):
            return
        problems.append({"file": _norm(path), "line": lineno, "level": level,
                         "rule": rule, "msg": msg, "target": target})

    for node in ast.walk(tree):
        # R3 / R4：显式要 CRLF
        if isinstance(node, ast.keyword) and node.arg == "newline":
            if isinstance(node.value, ast.Constant) and node.value.value == "\r\n":
                add(node.lineno, "FAIL", "R3",
                    'newline="\\r\\n" 显式写 CRLF', "")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "replace" and len(node.args) == 2:
            a0, a1 = node.args
            if (isinstance(a0, ast.Constant) and a0.value == "\n"
                    and isinstance(a1, ast.Constant) and a1.value == "\r\n"):
                add(node.lineno, "FAIL", "R4",
                    '.replace("\\n", "\\r\\n") 显式转 CRLF', "")

        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else (
            fn.attr if isinstance(fn, ast.Attribute) else "")
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) \
                and fn.value.id == "atomicio":
            continue
        if name in safe_names:
            continue

        rule = None
        if name == "open":
            mode = _open_mode(node)
            if "b" in mode:
                continue
            if mode in TEXT_WRITE_MODES or mode == "r+":
                rule = "R1"
        elif name == "write_text" and isinstance(fn, ast.Attribute):
            rule = "R2"
        if not rule:
            continue

        nl = _newline_ok(node)
        if nl is True:
            continue
        target = _target_src(node, src)
        scope = _scope(target)
        if scope == "tracked":
            level = "FAIL"
        elif scope == "scratch":
            continue
        else:
            level = "WARN"
        why = {False: "没传 newline=", "dyn": "newline= 变量（可能是 CRLF）",
               "crlf": 'newline="\\r\\n"'}[nl]
        add(node.lineno, level, rule, why, target)
    return problems


def staged_py():
    out = subprocess.run(["git", "diff", "--cached", "--name-only", "-z",
                          "--diff-filter=ACM"], cwd=ROOT,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode != 0:
        return None
    return [x for x in out.stdout.decode("utf-8", "replace").split("\0")
            if x.endswith(".py")]


def collect(only=None):
    files = []
    for base in SCAN_DIRS:
        d = os.path.join(ROOT, base)
        for dp, _dirs, names in os.walk(d):
            if "__pycache__" in dp or os.sep + "tmp" + os.sep in dp:
                continue
            for n in names:
                if not n.endswith(".py") or n.startswith("test_"):
                    continue
                files.append(os.path.join(dp, n))
    if only is not None:
        keep = set(x.replace("\\", "/") for x in only)
        files = [f for f in files if _norm(f) in keep]
    res = []
    for f in files:
        res.extend(scan_file(f))
    return files, res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--staged", action="store_true", help="只查本次提交的 .py")
    ap.add_argument("--strict", action="store_true", help="WARN 也算失败")
    ap.add_argument("--show-warn", action="store_true", help="打印 WARN 明细")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    only = staged_py() if a.staged else None
    if a.staged and only is None:
        print("不是 git 仓库，无法 --staged", file=sys.stderr)
        return 2
    files, probs = collect(only)
    fails = [p for p in probs if p["level"] == "FAIL"]
    warns = [p for p in probs if p["level"] == "WARN"]

    if a.json:
        print(json.dumps({"fail": fails, "warn": warns,
                          "scanned": len(files)}, ensure_ascii=False, indent=2))
        return 1 if fails or (a.strict and warns) else 0

    if fails:
        print("✗ 有 %d 处写入源会产出 CRLF：" % len(fails))
        for p in fails:
            print("  %-46s:%-5d [%s] %s" % (p["file"], p["line"], p["rule"], p["msg"]))
            if p["target"]:
                print("      目标: %s" % p["target"][:100])
        print()
        print("  修法：open(..., newline=\"\")、Path.write_text(..., newline=\"\\n\")，")
        print("        或改走 atomicio.write_text/write_json（默认 newline=\"\"）")
        print("  确需写 CRLF（例如给别的仓库写文件）：该行或上方 3 行加 `eol-allow: 原因`")
    if warns:
        # 默认只报数目：71 处多为循环变量（`for p in files: open(p,"w")`），
        # 静态判不出目标，全量打印会把 pre-commit 输出淹掉。要看明细加 --show-warn。
        print("%s %d 处目标无法静态判定（WARN，不拦截）%s"
              % ("✗" if a.strict else "·", len(warns),
                 "" if a.show_warn else "，加 --show-warn 看明细"))
        if a.show_warn:
            for p in warns:
                print("  %-46s:%-5d [%s] %s ← %s"
                      % (p["file"], p["line"], p["rule"], p["msg"],
                         p["target"][:60]))
    if not fails and not warns:
        print("✓ 写入源干净（扫描 %d 个脚本）" % len(files))
    return 1 if fails or (a.strict and warns) else 0


if __name__ == "__main__":
    sys.exit(main())
