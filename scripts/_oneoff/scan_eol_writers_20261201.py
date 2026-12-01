#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""扫描「会写出 CRLF 的写入点」——AST 级，不靠正则猜。

背景（CHANGELOG #289）：Windows 上文本模式写文件会把 `\\n` 翻译成 `\\r\\n`。
上一轮手工堵了 8 处 `open(..., "w")`，但全仓 386 个脚本、221 个裸写点，
人工挑必然漏。本脚本用 AST 把**所有**会造成换行转换的写法找齐：

  1. open(path, "w"/"a")  没传 newline=            → 文本模式，翻译
  2. open(path, "wb"/"ab")                         → 安全（二进制不翻译）
  3. Path.write_text(...) 没传 newline=            → 默认 newline=None，翻译
  4. Path.write_bytes(...)                         → 安全
  5. io.open / codecs.open 没传 newline=           → 翻译
  6. 其余显式 newline= 的调用                      → 安全（但 ""/"\\n" 才安全，
                                                     newline=None 等同没传）

对每个命中点再判断「写目标像不像被 git 跟踪的产物」：从实参里抽字面量、
常量名（如 LEDGER/DATA_DIR/OUT）、f-string 前缀，打标签
  tracked? — 命中 data/ out/ drafts/ docs/ public/ miniprogram/ admin/ 等高危目录
  scratch  — tmp/ 或 args.out / 命令行参数（一次性报告，不拦截）

用法：
  python -X utf8 scripts/_oneoff/scan_eol_writers_20261201.py
  python -X utf8 scripts/_oneoff/scan_eol_writers_20261201.py --only-tracked
  python -X utf8 scripts/_oneoff/scan_eol_writers_20261201.py --json > out.json
退出码：0 无高危命中｜1 有高危命中（被跟踪文件有裸写点）
"""
import argparse
import ast
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 写这些目录的才算「Git 跟踪的产物/台账」，其余多是 tmp 报告
# ⚠ `out/` 只有 `out/articles/` 被跟踪（573 个 html）；out/bili、out/toutiao、
# out/tt_*.txt 全是 ignored，粗放按 "out" 前缀判会造出一堆假 FAIL。
RISKY_PREFIX = ("data", "out/articles", "drafts", "docs", "public", "miniprogram",
                "admin", "articles", "content")
# 明显是一次性产物的路径特征
SCRATCH_HINT = ("tmp", "temp", "scratch", "debug", "report", "probe",
                "sample", "example", "fixture", "test_", "_test")

TEXT_MODES = {"w", "a", "w+", "a+", "wt", "at", "w+t", "a+t", "tw", "ta"}


def _mode_of(call):
    """返回 open() 的 mode 字面量；非字面量返回 None（未知）。"""
    mode = None
    if len(call.args) >= 2:
        a = call.args[1]
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            mode = a.value
    for kw in call.keywords:
        if kw.arg == "mode":
            if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                mode = kw.value.value
            else:
                mode = "<dyn>"
    return mode if mode is not None else "r"


def _has_newline(call):
    """是否显式传了 newline=；返回 None(没传) / 'safe' / 'none'(=None 等同没传)。"""
    for kw in call.keywords:
        if kw.arg == "newline":
            v = kw.value
            if isinstance(v, ast.Constant):
                if v.value is None:
                    return "none"
                return "safe"
            return "dyn"      # newline=变量：可能来自 detect_newline（危险）
    return None


def _target_text(call, src):
    """把第一个实参渲染成可读文本（取源码片段，去换行）。"""
    if not call.args:
        return ""
    try:
        seg = ast.get_source_segment(src, call.args[0]) or ""
    except Exception:
        seg = ""
    return " ".join(seg.split())[:120]


def _classify(target):
    t = target.lower()
    for p in RISKY_PREFIX:
        if ("'%s/" % p) in t or ('"%s/' % p) in t or ("%s/" % p) in t \
                or ("/%s/" % p) in t or t.startswith(p + "/") \
                or ("'%s" % p) in t or ('"%s' % p) in t:
            return "tracked"
    for h in SCRATCH_HINT:
        if h in t:
            return "scratch"
    if target.startswith("args.") or "args.out" in t:
        return "scratch"
    return "unknown"


def scan_file(path):
    try:
        src = open(path, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    # `atomicio.write_text` / `atomicio.write_json` 默认 newline=""，本身安全：
    # 它不是 Path.write_text，按名字匹配会把它当危险点（首扫 8 处全是这类误报）。
    safe_aliases = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "atomicio":
            for a in node.names:
                safe_aliases.add(a.asname or a.name)

    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = ""
        if isinstance(fn, ast.Name):
            name = fn.id
        elif isinstance(fn, ast.Attribute):
            name = fn.attr
        # atomicio.xxx(...) 与非 Path 的安全封装一律跳过
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) \
                and fn.value.id == "atomicio":
            continue
        if name in safe_aliases:
            continue
        kind = None
        if name == "open":
            mode = _mode_of(node)
            if mode and "b" in mode:
                continue                      # 二进制，安全
            if mode == "<dyn>" or mode is None:
                kind = "open(dyn-mode)"
            elif mode in TEXT_MODES or mode == "r+":
                kind = "open(text)"
        elif name == "write_text":
            kind = "Path.write_text"
        elif name in ("write_bytes", "write_text_bytes"):
            continue
        if not kind:
            continue
        nl = _has_newline(node)
        if nl == "safe":
            continue
        level = "FAIL" if nl is None else ("WARN" if nl == "none" else "WARN(dyn)")
        target = _target_text(node, src)
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        scope = _classify(target)
        # 单测一律写 tempfile.mkdtemp()，路径里带 "data"/"out" 字面量纯属巧合
        # （如 os.path.join(root, "data", "inbox.json")），不构成工作区污染。
        if os.path.basename(rel).startswith("test_") or "/tests/" in rel:
            scope = "test"
        hits.append({
            "file": rel,
            "line": node.lineno,
            "kind": kind,
            "newline": nl,
            "level": level,
            "target": target,
            "scope": scope,
        })
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only-tracked", action="store_true",
                    help="只报 scope=tracked 的命中")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    files = []
    for base in ("scripts", "admin", "miniprogram"):
        d = os.path.join(ROOT, base)
        for dirpath, _dirs, names in os.walk(d):
            if "__pycache__" in dirpath or os.sep + "tmp" + os.sep in dirpath:
                continue
            for n in names:
                if n.endswith(".py"):
                    files.append(os.path.join(dirpath, n))

    allhits = []
    for f in files:
        allhits.extend(scan_file(f))

    tracked = [h for h in allhits if h["scope"] == "tracked"]
    unknown = [h for h in allhits if h["scope"] == "unknown"]
    scratch = [h for h in allhits if h["scope"] == "scratch"]

    if a.json:
        print(json.dumps({"tracked": tracked, "unknown": unknown,
                          "scratch": scratch, "files_scanned": len(files)},
                         ensure_ascii=False, indent=2))
        return 1 if tracked else 0

    print("扫描 %d 个 .py（scripts + admin + miniprogram）" % len(files))
    print("命中 %d 处会翻译换行的写点：tracked=%d / unknown=%d / scratch=%d"
          % (len(allhits), len(tracked), len(unknown), len(scratch)))
    print()
    show = tracked if a.only_tracked else (tracked + unknown)
    for label, group in (("⚠ 写被跟踪目录（必须修）", tracked),
                         ("? 目标无法静态判定", unknown)):
        if a.only_tracked and label.startswith("?"):
            continue
        if not group:
            continue
        print("=" * 78)
        print("%s：%d 处" % (label, len(group)))
        print("=" * 78)
        for h in sorted(group, key=lambda x: (x["file"], x["line"])):
            print("%-52s:%-5d %-16s %-9s %s"
                  % (h["file"], h["line"], h["kind"], h["level"], h["target"]))
        print()
    if not a.only_tracked:
        print("(scratch=%d 处为 tmp/报告类产物，未列出：--json 可看)" % len(scratch))
    return 1 if tracked else 0


if __name__ == "__main__":
    sys.exit(main())
