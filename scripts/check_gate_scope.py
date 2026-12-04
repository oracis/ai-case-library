#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判「这次提交要不要跑某条回归」—— 让钩子挂上重测试，又不拖慢无关提交。

**为什么需要**：`test_bilibili_publish` 有 139 项、覆盖 B 站发布的幂等/认亲/
表格转换，值得挂进 pre-commit；可绝大多数提交是改文档、改别的平台、改台账，
跟 B 站链路一点关系没有。固定每次都跑＝每次提交白等；完全不跑＝这条闸等于
没有。折中办法是**按改动面决定**：只有本次 staged 的文件落在该模块的依赖
闭包里，才跑它的测试。

**闭包怎么算**：用 `ast` 静态求，不 import（避免副作用、避免连浏览器）：
从入口模块出发，沿 `import x` / `from x import y` 走，只认 `scripts/` 下
真实存在的同名 `.py`，直到收敛。入口模块**自己的懒加载也算**（函数里
`import fifo_content_gate` 是真会跑到的路径）；下游模块的懒加载不算（多半
是命令分发，跟本链路无关）。标准库与第三方包在 `scripts/` 里没有同名文件，
自然被忽略。动态导入（`importlib`、`__import__`）走不到 —— 这是已知盲区，
所以判定失败时**一律按「该跑」处理**（宁可慢一次，不可漏一次）。

用法::

    python -X utf8 scripts/check_gate_scope.py --staged \
        --entry bilibili_publish \
        --also scripts/test_bilibili_publish.py scripts/test_bili_settle.py

    # 不依赖 git 状态（给单测用）
    python -X utf8 scripts/check_gate_scope.py --files scripts/db.py \
        --entry bilibili_publish

退出码：0 = 该跑（打印命中的文件）；10 = 可跳过；2 = 判定失败（按「该跑」）
"""
import argparse
import ast
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

SKIP_RC = 10
ERR_RC = 2


class ScopeError(Exception):
    """判不了 —— 调用方必须按「该跑」处理，不许静默跳过。"""


def _rel(p):
    try:
        return Path(p).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        return Path(p).as_posix()


def _imports_of(path, deep=False):
    """读一个 .py 的 import 名（只取 `import a.b` 的 a）。语法错返回 None。

    `deep=False` 只认**模块级**（含模块级 `if`/`try` 里的）：这些是导入时就
    执行、会互相影响的依赖。
    `deep=True` 连函数体里的懒加载也认 —— 只对**入口模块自己**用。入口的懒
    加载确实是它的运行时依赖（`publish_one` 里 `import fifo_content_gate`
    就是真会跑到的路径）；但下游模块的懒加载多半是命令分发（`wechat_publish`
    函数里 import 一堆别的平台发布器），跟着走会把闭包从 19 个撑到 41 个，
    「按改动面决定」就失去意义了。
    """
    try:
        src = Path(path).read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src)
    except (OSError, SyntaxError, ValueError):
        return None

    names = set()

    def take(nodes):
        for node in nodes:
            if isinstance(node, ast.Import):
                for a in node.names:
                    names.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level:                # 相对导入 → 解析不成文件，忽略
                    continue
                if node.module:
                    names.add(node.module.split(".")[0])

    if deep:
        take(ast.walk(tree))
        return names

    def visit(nodes):
        take(nodes)
        for node in nodes:
            if isinstance(node, ast.If):
                visit(node.body)
                visit(node.orelse)
            elif isinstance(node, ast.Try):
                visit(node.body)
                visit(node.orelse)
                visit(node.finalbody)
                for h in node.handlers:
                    visit(h.body)

    visit(tree.body)
    return names


def _module_file(name):
    p = HERE / (name.replace(".", "/") + ".py")
    return p if p.is_file() else None


def closure(entries):
    """入口模块的本地依赖闭包 → {模块名: 仓库相对路径}。"""
    entries = [e for e in entries if e]
    missing = [e for e in entries if _module_file(e) is None]
    if missing:
        raise ScopeError("入口模块在 scripts/ 下不存在：%s" % "、".join(missing))
    found = {}
    stack = [(e, True) for e in entries]      # 入口：连懒加载一起看
    while stack:
        name, deep = stack.pop()
        if name in found:
            continue
        path = _module_file(name)
        if path is None:
            continue                          # 第三方 / 标准库，不管
        found[name] = _rel(path)
        got = _imports_of(path, deep=deep)
        if got is None:
            raise ScopeError("%s 解析不了（语法错？），无法判定范围"
                             % _rel(path))
        stack.extend((x, False) for x in sorted(got - set(found)))
    return found


def staged_files():
    """本次 staged 的文件（新增/修改/改名，忽略删除）。"""
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    if out.returncode != 0:
        raise ScopeError("读 git 暂存区失败：%s"
                         % (out.stderr.strip() or out.returncode))
    return [l.strip() for l in out.stdout.splitlines() if l.strip()]


def decide(files, entries, also=()):
    """→ (need: bool, reason: str)。判定不了抛 ScopeError。"""
    deps = closure(entries)
    watch = set(deps.values())
    for p in also:
        pp = Path(p)
        watch.add(_rel(pp if pp.is_absolute() else ROOT / pp))
    if not files:
        return False, "暂存区为空（没有改动可判）"
    hit = sorted(f for f in files if f in watch)
    if hit:
        return True, "命中 %d 个改动文件在 %s 的依赖闭包里：%s" % (
            len(hit), "/".join(entries), "、".join(hit[:4])
            + ("…" if len(hit) > 4 else ""))
    extra = len(watch) - len(deps)
    scope = "%d 个模块%s" % (
        len(deps), " + %d 个追加项" % extra if extra else "")
    return False, "本次 %d 个改动文件都不在 %s 的依赖闭包（%s）里" % (
        len(files), "/".join(entries), scope)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="判本次提交要不要跑某个模块的回归测试")
    ap.add_argument("--staged", action="store_true",
                    help="待判的文件取自 git 暂存区")
    ap.add_argument("--files", nargs="*", default=None,
                    help="直接给待判文件（优先于 --staged，给单测用）")
    ap.add_argument("--entry", action="append", default=[],
                    help="入口模块名（可重复），如 bilibili_publish")
    ap.add_argument("--also", nargs="*", default=[],
                    help="额外算作「相关」的路径（测试文件、夹具）")
    args = ap.parse_args(argv)

    if not args.entry:
        print("[ERR] 必须给 --entry", file=sys.stderr)
        return ERR_RC
    try:
        files = args.files if args.files is not None else staged_files()
        need, why = decide(files, args.entry, args.also)
    except ScopeError as e:
        print("[ERR] 判不了范围，按「该跑」处理：%s" % e, file=sys.stderr)
        return ERR_RC
    print(("[RUN] " if need else "[SKIP] ") + why)
    return 0 if need else SKIP_RC


if __name__ == "__main__":
    sys.exit(main())
