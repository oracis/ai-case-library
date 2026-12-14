#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真值闸：不许绕过 store 直接写 `data/cases.json` / `data/candidates.json`。

为什么要有这道闸（2026-12-14）
--------------------------------
案例真值 2026-11-05 起在 SQLite `case_library`，`cases.json` 只是它的导出
镜像；候选池以 `candidates.json` 文件本身为真值、写口在 `candidate_store`。
但 12-08 的一次性脚本（`_oneoff/fix_picoo_metrics_20261208.py`）直接改写
`data/cases.json`：JSON 进了提交，库里 picoo / ai-voice-calls 还是旧值。
之后**任何走 `case_store` 的脚本一写库，就会把新数冲回旧的** —— 直到
12-14 做 `backfill_narrative` 收口时才被 `case_store.py --check` 抓出来。

根因：脚本自己 `open("...cases.json", "w")` / `atomicio.write_json(...)`。
闸就判这个：**目标文件是 data 下的真值文件，却没 import 对应 store。**

判据（AST，不靠正则猜；按作用域顺序走，重赋值即清除污点）
--------------------------------------------------------
对 `scripts/**.py`（跳过测试 `test_*` / `_t_*`、归档 `_oneoff/`、临时目录）：
  1. **脏变量**：右值是「路径组合表达式」且带出目标文件名（字符串字面量
     或已被污染的名字）—— `os.path.join(ROOT, "data", "cases.json")`、
     `f"{dir}/cases.json"`、`a + "/cases.json"`、`Path(...)` 等。
     支持：同一作用域内顺序赋值、重赋值 kill（`p = 干净值` 后不再脏）、
     `if/for/with/try` 分支合并、argparse `add_argument(..., default=脏值)`
     → `ns = parse_args()` 后 `ns.<dest>` 记为脏。模块级常量（如 `CASES`）
     对下方所有函数可见。
  2. **写入调用**：`open(x, mode含 w/a/x/+)`、`io.open` / `codecs.open`、
     `atomicio.write_*/update_*`、`Path(x).write_text/write_bytes` /
     `p.write_text/write_bytes`、`Path(x).rename/replace`、
     `shutil.copy/copy2/copyfile`（目标是第 2 参）、`os.replace/rename` 与
     `shutil.move`（两参）。**`str.replace` 不是 os.replace**（接收者必须
     是 os/shutil/Path 调用）。
  3. 写入目标里出现脏表达式（或字面量文件名）⇒ 命中。
  4. 脚本 import 了对应 store 模块（`case_store` / `candidate_store`）则放行
     —— 走 store 的脚本当然要提到文件名；它自己是不是乱写由 store 负责。
  5. 单行豁免：同一行或上方 3 行写 `store-allow: 原因`（如 `--path` 离线
     单测出口、自带备份还原的 e2e 探针）。

store 自己（`case_store.py` / `candidate_store.py` / `db.py`）是唯一写口，不查。

用法
----
    python -X utf8 scripts/check_store_bypass.py            # 全仓扫描
    python -X utf8 scripts/check_store_bypass.py --staged   # pre-commit 用
    python -X utf8 scripts/check_store_bypass.py --json

退出码：0 全过｜1 有 FAIL｜2 环境问题（git 不可用等）
"""

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

#: (数据真值文件名, 必须 import 的 store 模块)
RULES = (
    ("cases.json", ("case_store",)),
    ("candidates.json", ("candidate_store",)),
)

#: store 自己是写口，不查
SKIP_FILES = {"case_store.py", "candidate_store.py", "db.py",
              "check_store_bypass.py"}

SKIP_DIRS = {"_backups", "tmp", "fixtures", "__pycache__", ".git",
             "node_modules", "_oneoff"}

ALLOW_MARK = "store-allow:"

#: open() 的第二参（或 mode=）里出现这些字符就是写
WRITE_MODES = set("wax+")

#: 这些函数（模块前缀或 Path 方法）都可能是写盘口
ATOMIC_WRITERS = {"write_text", "write_bytes", "write_json", "update_json",
                  "update_text"}

#: 只有这些根模块的 copy/move/replace/rename 才是文件系统操作
FS_MODULES = {"os", "shutil", "posixpath", "ntpath"}


def _unparse(node):
    """AST → 源码文本（失败返回空串；只用于文本比对，不参与判定正确性）。"""
    try:
        return ast.unparse(node)
    except Exception:                              # noqa: BLE001
        return ""


def _mentions(text, filename):
    """text 里是否以完整文件名出现 filename（`anti_cases.json` 不算 `cases.json`）。"""
    if not text:
        return False
    return re.search(r"(?<![\w.-])" + re.escape(filename) + r"(?![\w-])",
                     text) is not None


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _attr_chain(node):
    """把 `args.path` 这类 Name/Attribute 链还原成 `args.path`；别的返回 None。"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _attr_chain(node.value)
        if base:
            return "%s.%s" % (base, node.attr)
    return None


def _root_name(node):
    """Name/Attribute/Call 链的最外层名字：`os.path.join` → `os`，`Path(x).f` → `Path`。"""
    cur = node
    while True:
        if isinstance(cur, ast.Name):
            return cur.id
        if isinstance(cur, ast.Attribute):
            cur = cur.value
        elif isinstance(cur, ast.Call):
            cur = cur.func
        else:
            return ""


def _imports(tree):
    """本文件 import 了哪些模块名 / 别名（只用到顶层名）。"""
    got = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                got.add(a.name.split(".")[0])
                if a.asname:
                    got.add(a.asname)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                got.add(node.module.split(".")[0])
            for a in node.names:
                got.add(a.asname or a.name)
    return got


def _is_pathish_call(node):
    """os.path.join / Path / .resolve / .format 这类会拼出路径或字符串的调用。"""
    fn = _unparse(node.func)
    root = fn.split(".")[0]
    last = fn.split(".")[-1]
    if root in ("os", "posixpath", "ntpath", "pathlib"):
        return True
    if last in ("Path", "PurePath", "PurePosixPath", "PureWindowsPath",
                "join", "abspath", "realpath", "normpath", "dirname",
                "basename", "expanduser", "resolve", "format"):
        return True
    return False


def _expr_tainted(node, env, filename):
    """表达式求值后是否可能变成「指向 filename 的路径」。

    env 是当前作用域里脏的名字/属性链（`p`、`args.path`）。
    只在「路径组合型」表达式上传播：常量串、名字、f-string、+ 拼接、
    `a or b` / 三元、os.path.* / Path / str.format。`json.load(open(CASES))`
    这类取内容不进路径（不算脏）。
    """
    if node is None:
        return False
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and _mentions(node.value, filename)
    if isinstance(node, ast.Name):
        return node.id in env
    if isinstance(node, ast.Attribute):
        ch = _attr_chain(node)
        if ch and ch in env:
            return True
        return isinstance(node.value, ast.Name) and node.value.id in env
    if isinstance(node, ast.JoinedStr):
        return any(_expr_tainted(v, env, filename) for v in node.values)
    if isinstance(node, ast.FormattedValue):
        return _expr_tainted(node.value, env, filename)
    if isinstance(node, ast.BinOp):
        return (_expr_tainted(node.left, env, filename)
                or _expr_tainted(node.right, env, filename))
    if isinstance(node, ast.IfExp):
        return (_expr_tainted(node.body, env, filename)
                or _expr_tainted(node.orelse, env, filename))
    if isinstance(node, ast.BoolOp):
        return any(_expr_tainted(v, env, filename) for v in node.values)
    if isinstance(node, ast.Call):
        if _is_pathish_call(node):
            if any(_expr_tainted(a, env, filename) for a in node.args):
                return True
            if any(_expr_tainted(k.value, env, filename) for k in node.keywords):
                return True
        return False
    return False


def _write_targets(node, imported):
    """若 node 是写入调用，返回「写入目标」表达式列表（可能为空）。"""
    if not isinstance(node, ast.Call):
        return []
    fn = node.func
    out = []

    # open(x, mode) / io.open / codecs.open
    if isinstance(fn, ast.Name) and fn.id == "open":
        is_open = True
    elif isinstance(fn, ast.Attribute) and fn.attr == "open":
        is_open = _root_name(fn.value) in ("io", "codecs", "builtins")
    else:
        is_open = False
    if is_open:
        if node.args:
            mode = _const_str(node.args[1]) if len(node.args) > 1 else None
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode = _const_str(kw.value)
            if mode and any(c in WRITE_MODES for c in mode):
                out.append(node.args[0])
        return out

    # 直接 `from atomicio import write_json`：write_json(path, obj)
    if isinstance(fn, ast.Name) and fn.id in ATOMIC_WRITERS:
        if node.args:
            out.append(node.args[0])
        return out

    if isinstance(fn, ast.Attribute) and fn.attr in ATOMIC_WRITERS:
        recv = fn.value
        if isinstance(recv, ast.Name) and recv.id in imported:
            # 模块函数式：atomicio.write_json(path, obj)
            if node.args:
                out.append(node.args[0])
            return out
        # Path(...).write_text(s)：目标在 Path(...) 的实参里
        if isinstance(recv, ast.Call):
            if _unparse(recv.func).split(".")[-1] == "Path" and recv.args:
                out.append(recv.args[0])
                return out
        # p.write_text(s)：目标就是接收者 p
        out.append(recv)
        return out

    if isinstance(fn, ast.Attribute):
        root = _root_name(fn.value)
        if fn.attr in ("copy", "copy2", "copyfile") and root in ("shutil",):
            if len(node.args) >= 2:
                out.append(node.args[1])
        elif fn.attr == "move" and root in ("shutil", "os"):
            if len(node.args) >= 2:
                out.extend(node.args[:2])
        elif fn.attr in ("replace", "rename"):
            if root in ("os",) and len(node.args) >= 2:
                # os.replace(src, dst) / os.rename(src, dst)
                out.extend(node.args[:2])
            elif isinstance(fn.value, ast.Call) and _unparse(
                    fn.value.func).split(".")[-1] in ("Path",
                                                     "PurePath") and node.args:
                # Path(x).rename(dst)
                out.append(node.args[0])
    return out


class _Scan(object):
    """对一个文件、一个目标文件名跑「顺序敏感」的污点→写入分析。"""

    def __init__(self, tree, filename, imported):
        self.tree = tree
        self.filename = filename
        self.imported = imported
        self.hits = []            # [(lineno, target_text)]
        self.arg_dests = set()    # argparse 里 default 脏了的 dest
        self._funcs = []          # [(node, env_at_def)]

    # ---------- 调用检查 ----------
    def _scan_calls(self, expr, env):
        if expr is None:
            return
        for node in ast.walk(expr):
            if not isinstance(node, ast.Call):
                continue
            self._note_argparse(node, env)
            for tgt in _write_targets(node, self.imported):
                if (_mentions(_unparse(tgt), self.filename)
                        or _expr_tainted(tgt, env, self.filename)):
                    self.hits.append((node.lineno, _unparse(tgt)))

    def _note_argparse(self, node, env):
        fn = _unparse(node.func)
        if not fn.endswith("add_argument") or not node.args:
            return
        opt = _const_str(node.args[0])
        if not opt:
            return
        dest = None
        default = None
        for kw in node.keywords:
            if kw.arg == "dest":
                dest = _const_str(kw.value)
            elif kw.arg == "default":
                default = kw.value
        if default is None:
            return
        if not (_mentions(_unparse(default), self.filename)
                or _expr_tainted(default, env, self.filename)):
            return
        if dest is None:
            if opt.startswith("--"):
                dest = opt[2:].replace("-", "_")
            elif not opt.startswith("-"):
                dest = opt.replace("-", "_")
        if dest:
            self.arg_dests.add(dest)

    # ---------- 赋值目标 ----------
    def _assign(self, target, tainted, env):
        if isinstance(target, ast.Name):
            self._purge(env, target.id)
            if tainted:
                env.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for e in target.elts:
                self._assign(e, tainted, env)
        elif isinstance(target, ast.Starred):
            self._assign(target.value, tainted, env)
        elif isinstance(target, ast.Attribute):
            ch = _attr_chain(target)
            if ch:
                self._purge(env, ch)
                if tainted:
                    env.add(ch)

    @staticmethod
    def _purge(env, name):
        """重赋值即 kill：清掉 name 以及 name.* 的历史污点。"""
        for k in [k for k in env if k == name or k.startswith(name + ".")]:
            env.discard(k)

    @staticmethod
    def _is_parse_args(val):
        return (isinstance(val, ast.Call)
                and isinstance(val.func, ast.Attribute)
                and val.func.attr == "parse_args")

    # ---------- 语句 ----------
    def _block(self, stmts, env):
        for st in stmts:
            env = self._stmt(st, env)
        return env

    def _stmt(self, st, env):
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._funcs.append((st, set(env)))
            return env
        if isinstance(st, ast.ClassDef):
            for b in st.bases:
                self._scan_calls(b, env)
            for d in st.decorator_list:
                self._scan_calls(d, env)
            self._block(st.body, set(env))
            return env
        if isinstance(st, ast.Assign):
            self._scan_calls(st.value, env)
            if self._is_parse_args(st.value):
                for t in st.targets:
                    if isinstance(t, ast.Name):
                        for dest in sorted(self.arg_dests):
                            env.add("%s.%s" % (t.id, dest))
                return env
            tainted = _expr_tainted(st.value, env, self.filename)
            for t in st.targets:
                self._assign(t, tainted, env)
            return env
        if isinstance(st, ast.AnnAssign):
            if st.value is not None:
                self._scan_calls(st.value, env)
                self._assign(st.target,
                             _expr_tainted(st.value, env, self.filename), env)
            return env
        if isinstance(st, ast.AugAssign):
            self._scan_calls(st.value, env)
            tainted = (_expr_tainted(st.target, env, self.filename)
                       or _expr_tainted(st.value, env, self.filename))
            self._assign(st.target, tainted, env)
            return env
        if isinstance(st, (ast.Expr, ast.Return, ast.Raise, ast.Assert)):
            self._scan_calls(getattr(st, "value", None), env)
            if isinstance(st, ast.Assert):
                self._scan_calls(st.test, env)
            if isinstance(st, ast.Raise) and st.exc is not None:
                self._scan_calls(st.exc, env)
            return env
        if isinstance(st, (ast.With, ast.AsyncWith)):
            for item in st.items:
                self._scan_calls(item.context_expr, env)
                if item.optional_vars is not None:
                    self._assign(item.optional_vars, False, env)
            return self._block(st.body, env)
        if isinstance(st, ast.If):
            self._scan_calls(st.test, env)
            body_env = self._block(st.body, set(env))
            if st.orelse:
                else_env = self._block(st.orelse, set(env))
                return body_env | else_env
            return env | body_env
        if isinstance(st, (ast.For, ast.AsyncFor)):
            self._scan_calls(st.iter, env)
            self._assign(st.target, False, env)
            body_env = self._block(st.body, set(env))
            env = env | body_env
            if st.orelse:
                env = env | self._block(st.orelse, set(env))
            return env
        if isinstance(st, ast.While):
            self._scan_calls(st.test, env)
            body_env = self._block(st.body, set(env))
            return env | body_env
        if isinstance(st, (ast.Try,)):
            merged = set(env) | self._block(st.body, set(env))
            for h in st.handlers:
                if h.type is not None:
                    self._scan_calls(h.type, env)
                merged |= self._block(h.body, set(env))
            if st.orelse:
                merged |= self._block(st.orelse, set(env))
            if st.finalbody:
                merged = self._block(st.finalbody, merged)
            return merged
        # 兜底：其它语句（import/global/pass…）里的调用照扫
        for child in ast.iter_child_nodes(st):
            if isinstance(child, ast.expr):
                self._scan_calls(child, env)
        return env

    # ---------- 入口 ----------
    def run(self):
        env = set()
        self._block(self.tree.body, env)
        # 函数体在模块级常量/argparse 都扫完后统一扫（模块级脏名对函数可见）
        pending = list(self._funcs)
        while pending:
            fn, def_env = pending.pop(0)
            for d in fn.decorator_list:
                self._scan_calls(d, env)
            for d in fn.args.defaults + [x for x in fn.args.kw_defaults if x]:
                self._scan_calls(d, env)
            self._funcs = []
            fenv = set(env) | set(def_env)
            self._block(fn.body, fenv)
            pending.extend(self._funcs)
        return self.hits


def _allowed(lines, idx):
    """该行或上方 3 行里有 `store-allow:` 就豁免。"""
    for j in range(max(0, idx - 3), idx + 1):
        if ALLOW_MARK in lines[j]:
            return True
    return False


def _rel(path):
    try:
        return os.path.relpath(path, ROOT).replace("\\", "/")
    except ValueError:
        return path.replace("\\", "/")


def scan_source(path):
    """扫一个 .py 文件，返回 [{file, line, data, code}]。"""
    base = os.path.basename(path)
    if base in SKIP_FILES or base.startswith(("test_", "_t_")):
        return []
    try:
        with io.open(path, encoding="utf-8", errors="replace") as f:
            src = f.read()
        tree = ast.parse(src)
    except (IOError, OSError, SyntaxError):
        return []
    lines = src.split("\n")
    imported = _imports(tree)
    out = []
    rel = _rel(path)
    for filename, stores in RULES:
        if any(s in imported for s in stores):
            continue                              # 走 store 的脚本放行
        seen = set()
        for ln, _tgt in _Scan(tree, filename, imported).run():
            if (ln, filename) in seen:
                continue
            seen.add((ln, filename))
            if _allowed(lines, ln - 1):
                continue
            out.append({
                "file": rel, "line": ln, "data": filename,
                "code": (lines[ln - 1].strip() if 0 < ln <= len(lines) else "")[:120],
            })
    out.sort(key=lambda b: (b["file"], b["line"], b["data"]))
    return out


def scan_paths(paths):
    bad = []
    for p in paths:
        bad.extend(scan_source(p))
    return bad


def staged_files():
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace")[:200])
    names = [n.strip() for n in out.stdout.decode("utf-8", "replace").split("\n")]
    return [os.path.join(ROOT, n.replace("/", os.sep)) for n in names if n]


def all_py():
    out = []
    for dirpath, dirnames, filenames in os.walk(HERE):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="真值闸：不许绕过 store 直写 data/*.json")
    ap.add_argument("--staged", action="store_true",
                    help="只查 staged 的 .py（pre-commit 用）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args(argv)

    try:
        if a.staged:
            files = [p for p in staged_files()
                     if p.endswith(".py") and os.path.isfile(p)
                     and os.path.abspath(p).startswith(HERE + os.sep)]
        else:
            files = all_py()
    except (RuntimeError, OSError) as e:
        print("[store 闸] 拿不到文件清单：%s" % e)
        return 2

    bad = scan_paths(files)
    if a.json:
        print(json.dumps({"ok": not bad, "bad": bad}, ensure_ascii=False, indent=1))
        return 0 if not bad else 1

    print("[store 闸] 查了 %d 个 .py" % len(files))
    if bad:
        print("\n✗ 有人绕过 store 直接写数据真值文件：")
        for b in bad:
            print("   %s:%d  → %s  %s" % (b["file"], b["line"], b["data"], b["code"]))
        print("   ⇒ cases.json 写口是 `case_store.save_case/save_cases`（落库 + 重导镜像）；")
        print("     candidates.json 写口是 `candidate_store.upsert_candidate`。")
        print("   ⇒ 确需绕过（离线单测出口 / 自备备份的 e2e 探针），在该行或上方 3 行写")
        print("     `store-allow: 原因`。")
        print("\n合计 FAIL %d 条。" % len(bad))
        return 1
    print("✓ 没有绕过 store 直接写 cases.json / candidates.json 的写法。")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
