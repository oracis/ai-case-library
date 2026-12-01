#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""11-28 给两个自有 SSH skill 仓补装五文件钩子方案。

    python scripts/_oneoff/install_hooks_2skills_20261128.py          # 干跑
    python scripts/_oneoff/install_hooks_2skills_20261128.py --apply  # 真写

五文件 = .githooks/pre-commit + .githooks/post-commit + scripts/install_hooks.py
       + .gitattributes + README 说明（无 README 的仓新建最小 README）。

与 4repos 版本相比的两处修正：
1. `.gitattributes` 已存在时只追加缺行，不整本覆盖（4repos 曾误删 7 行）。
2. 目标文件之外的既有未提交改动只告警、不阻断、不提交（skillhub 有一笔
   references/clawhub-catalog.md 的历史修改，用户未授权提交）。
"""
import argparse
import subprocess
from pathlib import Path

REPOS = [
    Path("C:/Users/DELL/.workbuddy/skills/aliyun-oss-static-deploy-skill"),
    Path("C:/Users/DELL/.workbuddy/skills/skillhub-publish-skill"),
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

ATTR_LINES = [
    ".githooks/pre-commit text eol=lf",
    ".githooks/post-commit text eol=lf",
    ".gitattributes text eol=lf",
    "scripts/install_hooks.py text eol=lf",
]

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


def run(repo, args):
    r = subprocess.run(["git", "-C", str(repo)] + args, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return r.stdout.strip()


def check(repo):
    problems, warns = [], []
    remote = run(repo, ["remote", "get-url", "origin"])
    if not remote.startswith("git@github.com:"):
        problems.append("remote 不是 SSH: %s" % remote)
    targets = run(repo, ["status", "--porcelain", "--untracked-files=all",
                         "--", ".gitattributes", "README.md",
                         "scripts/install_hooks.py", ".githooks"])
    if targets:
        problems.append("目标文件本身有未提交改动: %s" % targets[:120])
    other = run(repo, ["status", "--porcelain", "--untracked-files=no"])
    for line in other.splitlines():
        warns.append("非目标改动（保留不动）: %s" % line[:100])
    if not (repo / "README.md").is_file():
        warns.append("无 README.md，将新建仅含钩子说明的最小 README")
    if (repo / ".githooks" / "post-commit").exists():
        problems.append("已装 post-commit")
    return problems, warns


def write_lf(path, content):
    path.write_text(content, encoding="utf-8", newline="\n")


def apply(repo):
    for sub, name, content in [
        (".githooks", "pre-commit", PRE),
        (".githooks", "post-commit", POST),
        ("scripts", "install_hooks.py", INSTALL),
    ]:
        p = repo / sub / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            print("  SKIP", p.relative_to(repo), "(已存在)")
            continue
        write_lf(p, content)
        print("  WROTE", p.relative_to(repo))

    attr = repo / ".gitattributes"
    if attr.exists():
        old = attr.read_text(encoding="utf-8", errors="replace")
        lines = old.splitlines()
        add = [x for x in ATTR_LINES if x not in lines]
        nl = "\r\n" if "\r\n" in old else "\n"
        attr.write_text(nl.join(lines + add) + nl, encoding="utf-8", newline="")
        print("  APPENDED .gitattributes" if add else "  KEPT .gitattributes")
    else:
        write_lf(attr, "\n".join(ATTR_LINES) + "\n")
        print("  WROTE .gitattributes")

    readme = repo / "README.md"
    if not readme.exists():
        write_lf(readme, "# %s\n\n%s" % (repo.name, README_NOTE.rstrip("\n") + "\n"))
        print("  WROTE README.md (新建最小说明)")
    else:
        s = readme.read_text(encoding="utf-8", errors="replace")
        if "## 开发 / clone 后" not in s:
            if "## License" in s:
                s = s.replace("## License", README_NOTE + "## License", 1)
            else:
                s = s.rstrip("\n") + "\n\n" + README_NOTE
            nl = "\r\n" if "\r\n" in readme.read_bytes()[:2000].decode("utf-8", "ignore") else "\n"
            if nl == "\r\n":
                # eol-allow: 写的是别的 skill 仓库的 README，必须跟随目标仓库行尾
                s = s.replace("\n", "\r\n")
            readme.write_text(s, encoding="utf-8", newline="")
            print("  WROTE README.md")
        else:
            print("  KEPT README.md (已有说明)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    for repo in REPOS:
        print("=== %s" % repo)
        if not repo.is_dir():
            print("  SKIP 目录不存在")
            continue
        problems, warns = check(repo)
        for w in warns:
            print("  WARN", w)
        if problems:
            for p in problems:
                print("  BLOCK", p)
            continue
        if args.apply:
            apply(repo)
        else:
            print("  PLAN 写入 4 个文件 + README 说明；检查通过，干跑不动盘")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
