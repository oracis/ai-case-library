#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动同步 main / data 两个分支到远端最新（2026-11-29 用户规则「同步即全检」）。

被两处调用（同一份逻辑，避免两套）：
  1. .githooks/post-commit —— 每次提交后即时同步（不提交则不触发）；
  2. 每日 09:00 受管定时任务 —— 定时保底。

也可手动跑：
    python scripts/git_sync_auto.py
    python scripts/git_sync_auto.py --check   # 只诊断不改动

安全红线（与用户长期记忆一致）：
  - 只处理「纯快进」（本地独有提交 0 且是远端祖先）；分叉则跳过并告警，绝不 -f 覆盖。
  - main 是当前工作分支：工作区不干净（有未提交改动）时跳过，避免快进冲掉改动。
  - data 是非工作分支：直接 git branch -f 移动指针（不动工作区）。
  - 逃生开关 GIT_SYNC_AUTO=0 跳过；钩子内还受 AI_SKIP_AUTOPUSH=1 连带跳过。
  - 任何失败只 WARN、返回非 0，不撤销提交、不改数据台账。
"""
import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REMOTE = "origin"
BRANCHES = ("main", "data")
BRANCH_ENV = "GIT_SYNC_BRANCHES"          # 逗号分隔覆盖默认分支集
SKIP_ENV = "GIT_SYNC_AUTO"                # =0 跳过

# fetch 超时保护（2026-12-17）：代理环境下 SSH 连接会间歇性卡死，git 默认没有
# 连接超时，post-commit 会长时间挂起并刷 WARN。显式给短连接超时 + 保活；
# fetch 失败只静默降级返回 0（同步是尽力而为，push 才是关键，且每日定时同步保底）。
FETCH_SSH_OPTS = "-o ConnectTimeout=8 -o ServerAliveInterval=5 -o ServerAliveCountMax=2"
FETCH_WALL_TIMEOUT = 60                   # 秒，整体兜底超时


def fetch_remote():
    """带超时地 fetch origin。返回 (ok, 摘要)，失败不抛异常、不刷 WARN。"""
    env = os.environ.copy()
    base = env.get("GIT_SSH_COMMAND", "").strip() or "ssh"
    if "ConnectTimeout" not in base:
        env["GIT_SSH_COMMAND"] = base + " " + FETCH_SSH_OPTS
    try:
        r = subprocess.run(["git", "fetch", REMOTE, "--prune"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=FETCH_WALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, "fetch 超过 %ds 未完成（网络不可达）" % FETCH_WALL_TIMEOUT
    detail = (r.stdout.strip() or r.stderr.strip()).replace("\n", " | ")
    if r.returncode != 0:
        return False, detail
    return True, detail


def git(*args, check=False):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), r.stderr.strip()))
    return r


def sha(ref):
    r = git("rev-parse", "--verify", ref)
    return r.stdout.strip() if r.returncode == 0 else ""


def counts(branch):
    """返回 (ahead本地独有, behind远端独有)。"""
    r = git("rev-list", "--left-right", "--count",
            "%s...%s/%s" % (branch, REMOTE, branch))
    if r.returncode != 0:
        return None
    a, b = r.stdout.strip().split()[:2]
    return int(a), int(b)


def is_ancestor(branch):
    r = git("merge-base", "--is-ancestor", branch, "%s/%s" % (REMOTE, branch))
    return r.returncode == 0


def worktree_clean():
    return git("status", "--porcelain").stdout.strip() == ""


def current_branch():
    r = git("symbolic-ref", "--quiet", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def remote_head(branch):
    r = git("ls-remote", REMOTE, "refs/heads/%s" % branch)
    return r.stdout.split()[0] if r.stdout.strip() else ""


def sync_one(branch, cur, check_only=False):
    local = sha(branch)
    tracking = sha("%s/%s" % (REMOTE, branch))
    if not local or not tracking:
        print("[sync] WARN %s: 本地或 tracking 引用缺失（local=%s tracking=%s），跳过"
              % (branch, local[:10] or "-", tracking[:10] or "-"), file=sys.stderr)
        return False
    c = counts(branch)
    if c is None:
        print("[sync] WARN %s: rev-list 失败，跳过" % branch, file=sys.stderr)
        return False
    ahead, behind = c
    print("[sync] %-5s 本地=%s tracking=%s 领先/落后=%d/%d"
          % (branch, local[:12], tracking[:12], ahead, behind))
    if ahead == 0 and behind == 0:
        print("[sync]   ✅ 已同步")
        return True
    if ahead > 0 or not is_ancestor(branch):
        print("[sync]   ⛔ 本地有 %d 个独有提交（分叉/非祖先），跳过不强推" % ahead,
              file=sys.stderr)
        return False
    if check_only:
        print("[sync]   （--check）可快进 %d 提交，未执行" % behind)
        return True
    if branch == cur:
        if not worktree_clean():
            print("[sync]   ⛔ %s 是当前工作分支且工作区不干净，跳过快进" % branch,
                  file=sys.stderr)
            return False
        r = git("merge", "--ff-only", "%s/%s" % (REMOTE, branch))
        action = "merge --ff-only"
    else:
        r = git("branch", "-f", branch, "%s/%s" % (REMOTE, branch))
        action = "branch -f"
    if r.returncode != 0:
        print("[sync]   ⛔ %s 失败：%s" % (action, r.stderr.strip()), file=sys.stderr)
        return False
    new_local = sha(branch)
    print("[sync]   ✅ %s 快进 %d 提交 → %s" % (action, behind, new_local[:12]))
    return True


def main():
    ap = argparse.ArgumentParser(description="自动同步 main/data 到远端（同步即全检）")
    ap.add_argument("--check", action="store_true", help="只诊断不改动")
    args = ap.parse_args()

    if os.environ.get(SKIP_ENV) == "0":
        print("[sync] 跳过自动同步（%s=0）" % SKIP_ENV)
        return 0

    branches = [b.strip() for b in os.environ.get(BRANCH_ENV, ",".join(BRANCHES)).split(",") if b.strip()]
    ok_fetch, fetch_detail = fetch_remote()
    if not ok_fetch:
        # 静默降级：不再刷 WARN。同步是尽力而为，push 才是关键；
        # 每日 09:00 定时同步会保底，下次提交也会重试。
        print("[sync] 跳过本次同步（fetch 不可达，不影响提交）：%s" % fetch_detail)
        return 0
    if fetch_detail:
        print("[sync] fetch: %s" % fetch_detail)

    cur = current_branch()
    ok = True
    for branch in branches:
        if not sync_one(branch, cur, check_only=args.check):
            ok = False
    # 收尾回读三处 SHA（本地 / tracking / 远端实况）
    for branch in branches:
        l, t, rsh = sha(branch), sha("%s/%s" % (REMOTE, branch)), remote_head(branch)
        print("[sync] 回读 %-5s 本地=%s tracking=%s 远端=%s"
              % (branch, l[:12], t[:12], rsh[:12]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
