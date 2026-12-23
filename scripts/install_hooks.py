#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装本仓 Git hooks（clone 后跑一次）。

    python scripts/install_hooks.py            # 写 core.hooksPath + 可执行位
    python scripts/install_hooks.py --check    # 只验收，不写配置

`core.hooksPath` 存在 `.git/config` 里，是本地配置、不随 push 走，所以每个 clone
都要跑一次。装好后：
  - pre-commit  查脚本散失（PRD #138）；
  - post-commit 提交后自动推当前分支（2026-11-28），并自动同步 main/data 两分支
                到远端最新（同步即全检，2026-11-29，调 scripts/git_sync_auto.py）。

逃生开关：
  - `AI_SKIP_AUTOPUSH=1 git commit ...` 只提交、不推、不同步；
  - `GIT_SYNC_AUTO=0 git commit ...` 推送但跳过自动同步。
另有每日 09:00 受管定时任务保底（钩子只在提交时触发，不提交则靠定时）。
"""
import argparse
import os
import stat
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(ROOT, ".githooks")
NAMES = ("pre-commit", "post-commit")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8").stdout.strip()


def current_hooks_path():
    r = subprocess.run(["git", "config", "--get", "core.hooksPath"],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip() if r.returncode == 0 else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("[hooks] 非 git 仓库，跳过")
        return 0
    missing = [n for n in NAMES if not os.path.isfile(os.path.join(HOOKS, n))]
    if missing:
        print("[hooks] FAIL 缺少钩子：" + ", ".join(missing), file=sys.stderr)
        return 1

    if args.check:
        cur = current_hooks_path()
        if cur != ".githooks":
            print("[hooks] FAIL core.hooksPath=%s，期望 .githooks" % (cur or "(未设置)"),
                  file=sys.stderr)
            return 1
        absent = [n for n in ("pre-commit", "post-commit")
                  if not os.path.isfile(os.path.join(HOOKS, n))]
        # pre-commit 会调这两个脚本；缺任一 ⇒ 每次提交都被钩子拦住（报错非零），
        # 而不是「检查通过」。换机 / 新 clone 时最容易踩，所以一并验收。
        for need in ("git_sync_auto.py", "check_eol.py", "check_tmp_leaks.py",
                     "check_write_eol.py", "ledger_mirror_check.py"):
            if not os.path.isfile(os.path.join(ROOT, "scripts", need)):
                absent.append("scripts/" + need)
        if absent:
            print("[hooks] FAIL 缺少钩子依赖：" + ", ".join(absent), file=sys.stderr)
            return 1
        print("[hooks] OK core.hooksPath=.githooks，pre-commit（tmp 泄漏 + 行尾闸）/"
              "post-commit（自动推 + 自动同步）就绪，依赖脚本齐备")
        return 0

    subprocess.run(["git", "config", "core.hooksPath", ".githooks"],
                   cwd=ROOT, check=True)
    if os.name != "nt":
        for name in NAMES:
            path = os.path.join(HOOKS, name)
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR
                     | stat.S_IXGRP | stat.S_IXOTH)

    cur = current_hooks_path()
    if cur != ".githooks":
        print("[hooks] FAIL 写入后回读为 %s" % (cur or "(未设置)"), file=sys.stderr)
        return 1
    print("[hooks] 已配置 core.hooksPath=.githooks，提交时跑 pre-commit，"
          "提交后跑 post-commit 自动推 + 自动同步 main/data")
    return 0


if __name__ == "__main__":
    sys.exit(main())
