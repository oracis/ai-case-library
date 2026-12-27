#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查主仓 `.githooks/post-commit` 四笔提交顺序与钩子内执行顺序。

两类判据（全只读，不改盘、不提交）：

1. 提交历史顺序（按父子祖先链，不靠日期巧合）
   `12d5062` → `9060e2d` → `d60a26b` → `c5ca1fb`
   - 每笔都必须真正改动 `.githooks/post-commit`；
   - 后一笔必须严格包含前一笔（`git merge-base --is-ancestor`）；
   - 这 4 笔必须恰好是该文件的全部提交（不多不少）；
   - 4 笔都已推送（是 `origin/main` 的祖先）。

2. 钩子内四段执行顺序（行号严格递增，防改坏后变哑）
   改写台账并暂存 → `AI_SKIP_AUTOPUSH` 判断 → `git push` → `git_sync_auto.py` 同步
   - `rewrite_ledger.py` 必须在 `AI_SKIP_AUTOPUSH` 之前（amend 时也记账）；
   - `git add` 台账必须在 `rewrite_ledger` 成功分支内；
   - `AI_SKIP_AUTOPUSH` 必须在 `git push` 之前；
   - `git push` 必须在 `git_sync_auto.py` 之前。

用法
----
    python -X utf8 scripts/check_post_commit_order.py
    python -X utf8 scripts/check_post_commit_order.py --self-test
"""
import argparse
import re
import subprocess
import sys

from _bootstrap import ROOT

HOOK_REL = ".githooks/post-commit"
EXPECTED = [
    ("12d5062", "提交后自动推送当前分支（初始 27 行）"),
    ("9060e2d", "追加 main/data 双分支自动同步"),
    ("d60a26b", "插入改写历史台账自动登记"),
    ("c5ca1fb", "台账写入后自动 git add 暂存"),
]


def git(repo, *args):
    """只读 git 调用；返回 (rc, stdout)，stderr 并进 stdout 便于报错。"""
    p = subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return p.returncode, (p.stdout + p.stderr).strip()


def short_sha(repo, sha):
    rc, out = git(repo, "rev-parse", "--short", sha)
    return out if rc == 0 else sha


def check_commit_order(repo):
    """返回 (ok, lines)；按完整 sha 核对父子链与文件全部提交。"""
    lines = []
    full = []
    for prefix, desc in EXPECTED:
        rc, out = git(repo, "rev-parse", "--verify", prefix + "^{commit}")
        if rc != 0:
            lines.append("[FAIL] 提交不存在：%s (%s)" % (prefix, desc))
            return False, lines
        full.append(out)

    # 每笔是否真正改动了 post-commit
    for sha, (prefix, desc) in zip(full, EXPECTED):
        rc, out = git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
        changed = out.splitlines()
        if rc != 0 or HOOK_REL not in changed:
            lines.append("[FAIL] %s 未改动 %s（实际：%s）" % (prefix, HOOK_REL, changed))
            return False, lines

    # 严格父子链：prev 是 next 的祖先，且 next 不是 prev 的祖先
    for i in range(len(full) - 1):
        prev, nxt = full[i], full[i + 1]
        rc1, _ = git(repo, "merge-base", "--is-ancestor", prev, nxt)
        rc2, _ = git(repo, "merge-base", "--is-ancestor", nxt, prev)
        if rc1 != 0 or rc2 == 0:
            lines.append("[FAIL] 顺序错误：%s 不是 %s 的严格祖先"
                         % (short_sha(repo, prev), short_sha(repo, nxt)))
            return False, lines
        lines.append("[OK] %s → %s（严格祖先）"
                     % (short_sha(repo, prev), short_sha(repo, nxt)))

    # 该文件的全部提交恰好等于这 4 笔（倒序返回，翻正比对）
    rc, out = git(repo, "log", "--format=%H", "--", HOOK_REL)
    actual = list(reversed(out.splitlines())) if rc == 0 else []
    if actual != full:
        lines.append("[FAIL] %s 的提交集合/顺序与预期不符：实际 %s，预期 %s"
                     % (HOOK_REL, [short_sha(repo, s) for s in actual],
                        [short_sha(repo, s) for s in full]))
        return False, lines
    lines.append("[OK] %s 共 4 笔提交，集合与顺序均吻合" % HOOK_REL)

    # 时间戳非递减（与祖先链交叉校验）
    rc, out = git(repo, "log", "--format=%ct", "--reverse", "--", HOOK_REL)
    stamps = [int(x) for x in out.splitlines()] if rc == 0 else []
    if len(stamps) != 4 or stamps != sorted(stamps):
        lines.append("[FAIL] 提交时间戳非递增：%s" % stamps)
        return False, lines

    # 四笔是否都已推到远端
    rc, _ = git(repo, "merge-base", "--is-ancestor", full[-1], "origin/main")
    if rc != 0:
        lines.append("[FAIL] 最新一笔 %s 未在 origin/main 上（有提交未推）"
                     % short_sha(repo, full[-1]))
        return False, lines
    lines.append("[OK] 4 笔均已在 origin/main 上（无未推提交）")
    return True, lines


def _line(text, pattern, label):
    """找出唯一匹配行号；缺失或多重匹配返回 None。"""
    hits = [(i, line) for i, line in enumerate(text.splitlines(), 1)
            if re.search(pattern, line)]
    if len(hits) != 1:
        raise ValueError("%s：匹配 %d 行（要求恰好 1 行）" % (label, len(hits)))
    return hits[0][0]


def check_runtime_order(text):
    """检查钩子内四段执行顺序；返回 (ok, lines)。纯函数，便于单测。"""
    lines = []
    try:
        pos = {
            "ledger": _line(text, r"rewrite_ledger\.py", "改写台账调用"),
            "ledger_rc": _line(text, r'if \[ "\$LEDRC"', "台账返回码判定"),
            "ledger_add": _line(text, r"git add -- \"\$TOP/docs/rewrite-ledger\.md\"", "台账暂存"),
            "skip": _line(text, r'AI_SKIP_AUTOPUSH.*=.*"1"', "自动推送逃生开关"),
            "push": _line(text, r"git push --quiet", "自动推送"),
            "sync": _line(text, r"git_sync_auto\.py", "双分支同步"),
        }
    except ValueError as e:
        return False, ["[FAIL] 脚本结构识别失败：%s" % e]

    checks = [
        ("ledger", "skip", "改写台账必须在 AI_SKIP_AUTOPUSH 之前（amend 时也要记账）"),
        ("ledger_rc", "ledger_add", "git add 台账必须在台账成功判定之后"),
        ("skip", "push", "AI_SKIP_AUTOPUSH 必须在 git push 之前"),
        ("push", "sync", "git push 必须在 git_sync_auto.py 之前"),
    ]
    for a, b, desc in checks:
        if pos[a] >= pos[b]:
            lines.append("[FAIL] %s：L%d 应早于 L%d" % (desc, pos[a], pos[b]))
            return False, lines
        lines.append("[OK] %s（L%d < L%d）" % (desc, pos[a], pos[b]))

    for flag in ("AI_SKIP_LEDGER", "GIT_SYNC_AUTO", "AI_SKIP_AUTOPUSH"):
        if flag not in text:
            lines.append("[FAIL] 缺少逃生开关说明：%s" % flag)
            return False, lines
    lines.append("[OK] 三个逃生开关注释齐全（AI_SKIP_LEDGER / AI_SKIP_AUTOPUSH / GIT_SYNC_AUTO）")
    return True, lines


def self_test():
    """用当前真实脚本 + 两段故意错序样本验证判据不哑。"""
    path = ROOT + "/" + HOOK_REL
    with open(path, encoding="utf-8", newline="") as f:
        real = f.read()
    ok, lines = check_runtime_order(real)
    if not ok:
        return False, ["[FAIL] 真实脚本未过执行顺序检查"] + lines

    broken_sync_first = real.replace(
        'if git push --quiet "$remote" "HEAD:refs/heads/$branch"; then',
        'if true; then  # git push --quiet 被挪到同步之后',
    ) + '\n# git_sync_auto.py\ngit push --quiet "$remote" "HEAD:refs/heads/$branch"\n'
    ok2, _ = check_runtime_order(broken_sync_first)
    if ok2:
        return False, ["[FAIL] 自检失效：同步早于推送的错序样本竟被放行"]

    # 把台账段整体挪到逃生开关之后
    m = re.search(r"# ① 改写台账.*?\nfi\n", real, re.S)
    if not m:
        return False, ["[FAIL] 自检构造失败：找不到台账段"]
    ledger_block = m.group(0)
    broken_ledger_after_skip = real.replace(ledger_block, "", 1).replace(
        'branch=$(git symbolic-ref',
        ledger_block + '\nbranch=$(git symbolic-ref',
        1,
    )
    ok3, _ = check_runtime_order(broken_ledger_after_skip)
    if ok3:
        return False, ["[FAIL] 自检失效：台账晚于逃生开关的错序样本竟被放行"]

    return True, lines + ["[OK] 错序自检 2 例均被正确拦下（同步先于推送 / 台账晚于逃生开关）"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true", help="只验证执行顺序判据能否拦出错序样本")
    ap.add_argument("--repo", default=ROOT, help="待检查的仓库根目录（默认主仓）")
    args = ap.parse_args()

    if args.self_test:
        ok, lines = self_test()
    else:
        ok1, lines = check_commit_order(args.repo)
        path = args.repo + "/" + HOOK_REL
        try:
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
        except OSError as e:
            return 1
        ok2, lines2 = check_runtime_order(text)
        ok = ok1 and ok2
        lines = lines + lines2

    for line in lines:
        print(line)
    print("[%s] post-commit 顺序检查完成" % ("OK" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
