#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""对 EOL 写点做「一级数据流」回解：把裸变量还原成它被赋值的表达式。

用途：`scan_eol_writers` 只能看到 `open(p, "w")` 里的 `p`，判不出写哪儿。
本脚本在同一函数作用域内回找 `p = ...` 的最后一次赋值，拼出可判读的路径，
再按 `git ls-files` 判「目标是否被跟踪」——只保留真会污染工作区的写点。

用法：python -X utf8 scripts/_oneoff/resolve_eol_writers_20261201.py [--all]
"""
import argparse
import ast
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRACKED_DIRS = ("data/", "drafts/", "out/articles/", "docs/", "public/",
                "miniprogram/", "admin/", "content/")


def tracked_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, stdout=subprocess.PIPE,
                         text=True, encoding="utf-8").stdout
    return set(x for x in out.split("\n") if x)


def scope_of(path):
    for d in TRACKED_DIRS:
        if path.startswith(d):
            return d
    return None


def resolve_in_scope(fn_node, name):
    """在函数体内找 name 的最后一次简单赋值，返回源码片段。"""
    best = None
    for node in ast.walk(fn_node):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
            val = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
            val = node.value
        else:
            continue
        for t in targets:
            if isinstance(t, ast.Name) and t.id == name:
                best = val            # 取最后一次
    return best


def scan(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    rows = []

    def walk(node, fn):
        for child in ast.iter_child_nodes(node):
            f2 = child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            walk(child, f2)
        if isinstance(node, ast.Call):
            f = node.func
            if not (isinstance(f, ast.Name) and f.id == "open"):
                return
            mode = None
            if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                mode = node.args[1].value
            if not mode or "b" in mode or "r" in mode.replace("+", "").replace("w", "").replace("a", ""):
                if not mode or "b" in mode or not any(c in mode for c in "wa"):
                    return
            if any(k.arg == "newline" for k in node.keywords):
                return
            if not node.args:
                return
            arg = node.args[0]
            # 只解析裸变量
            if not isinstance(arg, ast.Name):
                return
            rhs = resolve_in_scope(fn, arg.id) if fn else None
            rows.append((node.lineno, arg.id, rhs,
                         ast.get_source_segment(src, rhs) if rhs is not None else None))

    walk(tree, None)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="连未命中跟踪目录的也打印")
    a = ap.parse_args()
    tf = tracked_files()

    files = []
    for base in ("scripts",):
        for dp, _d, ns in os.walk(os.path.join(ROOT, base)):
            if "__pycache__" in dp:
                continue
            for n in ns:
                if n.endswith(".py") and not n.startswith("test_"):
                    files.append(os.path.join(dp, n))

    print("回解裸变量写点（仅非 test 脚本）…\n")
    real = 0
    for f in sorted(files):
        try:
            rows = scan(f)
        except (SyntaxError, OSError, UnicodeDecodeError):
            continue
        for line, var, _rhs, seg in rows:
            seg = " ".join((seg or "").split())
            rel = os.path.relpath(f, ROOT).replace("\\", "/")
            hit = False
            # 从赋值表达式里找带引号的路径片段，判是否落在跟踪目录
            import re
            for m in re.finditer(r'"([^"]+)"', seg):
                frag = m.group(1)
                for d in TRACKED_DIRS:
                    dd = d.rstrip("/")
                    if frag == dd or frag.startswith(dd + "/"):
                        cand = frag if "/" in frag else ""
                        if cand in tf or any(t.startswith(cand) for t in tf):
                            hit = True
            if hit or a.all:
                print("%-46s:%-5d %-10s ← %s" % (rel, line, var, seg[:110]))
                real += bool(hit)
    print("\n命中跟踪目录的裸写点：%d 处" % real)
    return 0


if __name__ == "__main__":
    sys.exit(main())
