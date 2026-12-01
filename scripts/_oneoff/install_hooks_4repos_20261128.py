#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""11-28 给 4 个 SSH 会话仓统一装 pre/post-commit + 安装脚本 + README 说明。

    python scripts/_oneoff/install_hooks_4repos_20261128.py          # 干跑，仅打印计划
    python scripts/_oneoff/install_hooks_4repos_20261128.py --apply  # 真写

只处理仓库根目录已存在的 README.md，插在 `## License` 之前；不碰任何业务文件。
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

REPOS = [
    Path("D:/WorkBuddy/2026-10-25-01-48-42/mcd-points-liquidator"),
    Path("D:/WorkBuddy/2026-10-25-01-48-42/mcd-secret-kitchen"),
    Path("D:/WorkBuddy/2026-11-22-16-04-00/360-residue-cleanup-repo"),
    Path("D:/WorkBuddy/2026-11-22-17-32-57/.wfo_test/repo"),
]

PRE = """#!/bin/sh
# pre-commit：守住「脚本不许散失」。
#   1. 仓库内 .py/.sh/.ps1/.mjs 未被 git 跟踪 → 本地能跑、换机就没了
#   2. tmp/ 下出现上述脚本 → 临时目录被忽略，等于没入库
# 启用（每个 clone 一次）：python scripts/install_hooks.py
# 临时跳过（不推荐）：git commit --no-verify
set -e

PY="${PYTHON:-python}"
if ! command -v "$PY" >/dev/null 2>&1; then
    if command -v py >/dev/null 2>&1; then PY="py -3"
    else echo "[pre-commit] 未找到 python，跳过脚本散失检查"; exit 0; fi
fi
cd "$(git rev-parse --show-toplevel)"

$PY -X utf8 - <<'PYEOF'
import os, subprocess, sys
from pathlib import Path
ROOT = Path.cwd(); TMP = ROOT / "tmp"
EXTS = {".py", ".sh", ".ps1", ".mjs"}
SKIP = {"__pycache__", ".git", "node_modules", ".workbuddy"}

tracked = set(subprocess.run(["git", "ls-files", "-z"], capture_output=True,
                             check=True).stdout.decode("utf-8", "replace").split("\\0"))
untracked = []
for root, dirs, files in os.walk(ROOT):
    rel_root = Path(root).relative_to(ROOT)
    dirs[:] = [d for d in dirs if d not in SKIP and not (rel_root == Path(".") and d == "tmp")]
    for fn in files:
        if Path(fn).suffix in EXTS:
            rel = Path(root, fn).relative_to(ROOT).as_posix()
            if rel not in tracked:
                untracked.append(rel)
if untracked:
    print("[pre-commit] FAIL 脚本未被 git 跟踪：" + ", ".join(untracked[:8]))
    sys.exit(1)
stray = []
if TMP.is_dir():
    for root, dirs, files in os.walk(TMP):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for fn in files:
            if Path(fn).suffix in EXTS:
                stray.append(Path(root, fn).relative_to(ROOT).as_posix())
if stray:
    print("[pre-commit] FAIL tmp/ 下出现脚本（不会进仓库）：" + ", ".join(stray[:8]))
    sys.exit(1)
print("[pre-commit] OK：仓库脚本全部跟踪 / tmp 无脚本")
PYEOF
"""

POST = """#!/bin/sh
# post-commit：提交后自动把当前分支推到远端。
# 逃生开关：AI_SKIP_AUTOPUSH=1 git commit ... 只提交、不推。
# push 失败不会撤销 commit，只打印 WARN；离线提交请显式设逃生开关。
set -u

if [ "${AI_SKIP_AUTOPUSH:-}" = "1" ]; then
    echo "[post-commit] 跳过自动推送（AI_SKIP_AUTOPUSH=1）"
    exit 0
fi
branch=$(git symbolic-ref --quiet --short HEAD 2>/dev/null) || exit 0
remote=$(git config --get "branch.$branch.remote" 2>/dev/null || true)
if [ -z "$remote" ]; then remote=origin; fi
if ! git remote get-url "$remote" >/dev/null 2>&1; then
    echo "[post-commit] WARN 远端 $remote 不存在，跳过推送"; exit 0
fi
if git push --quiet "$remote" "HEAD:refs/heads/$branch"; then
    echo "[post-commit] 已自动推送 $branch → $remote"
else
    echo "[post-commit] WARN 自动推送失败（commit 已保留）：$branch → $remote" >&2
fi
exit 0
"""

ATTR = """.githooks/pre-commit text eol=lf
.githooks/post-commit text eol=lf
.gitattributes text eol=lf
"""

INSTALL = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装本仓 Git hooks（clone 后跑一次）。

    python scripts/install_hooks.py            # 写 core.hooksPath + 可执行位
    python scripts/install_hooks.py --check    # 只验收，不写配置
"""
import argparse
import os
import stat
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(ROOT, ".githooks")
NAMES = ("pre-commit", "post-commit")


def current_hooks_path():
    r = subprocess.run(["git", "config", "--get", "core.hooksPath"],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip() if r.returncode == 0 else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("[hooks] 非 git 仓库，跳过"); return 0
    missing = [n for n in NAMES if not os.path.isfile(os.path.join(HOOKS, n))]
    if missing:
        print("[hooks] FAIL 缺少钩子：" + ", ".join(missing), file=sys.stderr); return 1
    if args.check:
        cur = current_hooks_path()
        if cur != ".githooks":
            print("[hooks] FAIL core.hooksPath=%s，期望 .githooks" % (cur or "(未设置)"),
                  file=sys.stderr); return 1
        print("[hooks] OK core.hooksPath=.githooks，pre-commit / post-commit 就绪")
        return 0
    subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=ROOT, check=True)
    if os.name != "nt":
        for name in NAMES:
            path = os.path.join(HOOKS, name)
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    cur = current_hooks_path()
    if cur != ".githooks":
        print("[hooks] FAIL 写入后回读为 %s" % (cur or "(未设置)"), file=sys.stderr); return 1
    print("[hooks] 已配置 core.hooksPath=.githooks，提交时跑 pre-commit，提交后跑 post-commit 自动推")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

README_NOTE = """## 开发 / clone 后

新 clone 跑一次 `python scripts/install_hooks.py`，会配好 Git hooks：`pre-commit` 守住脚本必须入库，`post-commit` 在提交后自动推送当前分支；验收用 `python scripts/install_hooks.py --check`。`core.hooksPath` 是本地配置、不随 push 走，每个 clone 都要跑一次。临时只提交不推用 `AI_SKIP_AUTOPUSH=1 git commit ...`。

"""


def check(repo):
    problems = []
    remote = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"],
                            capture_output=True, text=True, encoding="utf-8").stdout.strip()
    if not remote.startswith("git@github.com:"):
        problems.append("remote 不是 SSH: %s" % remote)
    st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                        capture_output=True, text=True, encoding="utf-8").stdout.strip()
    if st:
        problems.append("工作区有未提交改动: %s" % st[:80])
    if not (repo / "README.md").is_file():
        problems.append("缺 README.md")
    if (repo / ".githooks" / "post-commit").exists():
        problems.append("已装 post-commit")
    return problems


def apply(repo):
    for sub, name, content in [
        (".githooks", "pre-commit", PRE),
        (".githooks", "post-commit", POST),
        ("scripts", "install_hooks.py", INSTALL),
    ]:
        d = repo / sub
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_text(content, encoding="utf-8", newline="\n")
        print("  WROTE", p.relative_to(repo))
    (repo / ".gitattributes").write_text(ATTR, encoding="utf-8", newline="\n")
    print("  WROTE .gitattributes")
    readme = repo / "README.md"
    s = readme.read_text(encoding="utf-8")
    if "## 开发 / clone 后" not in s:
        marker = "## License"
        if marker not in s:
            raise RuntimeError("README 无 ## License 锚点: %s" % repo)
        s = s.replace(marker, README_NOTE + marker, 1)
        # 保留原换行风格
        nl = "\r\n" if "\r\n" in readme.read_bytes()[:2000].decode("utf-8", "ignore") else "\n"
        if nl == "\r\n":
            # eol-allow: 写的是别的仓库的 README，必须跟随目标仓库行尾
            s = s.replace("\n", "\r\n")
        readme.write_text(s, encoding="utf-8", newline="")
        print("  WROTE README.md")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    for repo in REPOS:
        print("=== %s" % repo)
        if not repo.is_dir():
            print("  SKIP 目录不存在"); continue
        probs = check(repo)
        if probs:
            for p in probs: print("  BLOCK", p)
            continue
        if args.apply:
            apply(repo)
        else:
            print("  PLAN 写入 4 个文件 + README 插入一段；检查通过，干跑不动盘")
    return 0


if __name__ == "__main__":
    sys.exit(main())
