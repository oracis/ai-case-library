#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""改写历史的台账：把「曾经存在、现在已脱离 main 的 sha」自动记下来。

背景（2026-12-04）：为了让 CHANGELOG 编号与提交数对齐，同一条内容被 amend 了多次，
一天里产生 10 个 sha（`a8d7baa` … `c40d0ec`），只有最后一个还在 main 上。
中途用 `replace_all` 把日志里的旧 sha 逐个替换成新 sha，结果台账只剩最后一版，
另外几个记录为 0 —— reflog 里有、文档里没有，两边对不上账。

本脚本把这些 sha 从 reflog 里捞出来，按「不可变事实」追加进台账。

三条设计约束：

  1. **只追加，不改写**：同一 sha 已在台账里就跳过；新行插在该日期小节的表格末尾，
     既有行一个字都不动。幂等，重复跑无副作用。
  2. **只记不可变事实**：sha / committer 时间 / tree / 与上一版的 diff / CHANGELOG 行数 /
     subject。当前 main 头**刻意不写** —— 写进去下一次 amend 就自我失效（这个坑
     今天已经踩过一次：正文里写死 sha，amend 后立刻变成假话）。
  3. **判据全部来自 git**：`merge-base --is-ancestor` 判「是否脱离」；`diff --shortstat`
     判「相对上一版改了什么」；`%T` 相同即说明只是换 sha、内容没动。

用法：

  python -X utf8 scripts/rewrite_ledger.py --dry-run   # 只打印将追加的内容
  python -X utf8 scripts/rewrite_ledger.py             # 追加（默认写 docs/rewrite-ledger.md）
  python -X utf8 scripts/rewrite_ledger.py --check     # 只核对，有未入账时 rc=1
  python -X utf8 scripts/rewrite_ledger.py --scan 0    # 扫全部 reflog（默认最近 80 条）
  python -X utf8 scripts/rewrite_ledger.py --to /tmp/x.md

台账进 git（`docs/rewrite-ledger.md`），因此能随仓库传到别的机器；reflog 只在本机，
所以另一台机器上跑 `--check` 只会核对已有条目的对象是否可达，不会凭空补出新条目。

钩子：`.githooks/post-commit` 每次提交后调用（含 amend），写入后 `git add` 台账，
随下一次提交入库。没有新的脱离 sha 时不写盘、不输出；`AI_SKIP_LEDGER=1` 关掉，
失败只 WARN、绝不撤销提交。
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import atomicio  # noqa: E402  项目内唯一的写盘入口（带文件锁 + 行尾不改写）

REPO = ROOT  # 可被 --repo 改写，便于在临时仓库里验证
# 台账默认落 docs/ —— 跟着仓库走，clone / 换机都带得过去。
# 早先放 .workbuddy/memory/（被 .gitignore:130 挡住），与 reflog 一样只在本机，换机即失。
DEFAULT_LEDGER = ROOT / "docs" / "rewrite-ledger.md"
SEP = "\x1f"
ROW_RE = re.compile(r"^\|\s*(\d+)\s*\|\s*`([0-9a-f]{7,40})`\s*\|")
TABLE_HEAD = "| # | sha | committer | 相对上一版 | CHANGELOG | tree | subject |"
TABLE_RULE = "|---|---|---|---|---|---|---|"
PREAMBLE = """# 改写台账（git 历史）

记录「曾在仓库里存在、现在已脱离 main 的 sha」。由 `scripts/rewrite_ledger.py` 追加，
**只追加、不改写既有行**；同一个 sha 出现两行即为脚本 bug。

只记不可变事实（sha / committer 时间 / tree / diff 统计 / CHANGELOG 行数 / subject）。
当前 main 头刻意不写：写进去下一次 amend 就自我失效，要看就 `git log -1 --format=%h`。

「相对上一版」= 与本小节上一条的树差。上一条若已入账则从台账里取，所以连续 amend
会连成链；中间夹了未入账的正常提交时，那部分改动也会算进来（首列 sha 区间可回查）。

捞回任意一版：`git show <sha>:docs/CHANGELOG.md`（只看内容）或
`git push --force-with-lease origin <sha>:main`（整体回退）。

本文件进 git，可随仓库搬到别的机器；但 reflog 只在本机，所以换机后 `--check`
只能核对「已记条目的对象是否可达」，补不出新条目 —— 要补得在原机器上跑。
"""


class GitError(RuntimeError):
    pass


def git(*args):
    return subprocess.run(
        ["git", *args], cwd=str(REPO), capture_output=True,
        text=True, encoding="utf-8", errors="replace",
    )


def git_out(*args):
    p = git(*args)
    if p.returncode != 0:
        raise GitError("git %s: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout


def show_info(sha):
    """一次 show 取齐 sha/时间/tree/parents/subject。"""
    fmt = SEP.join(["%H", "%ct", "%cd", "%T", "%P", "%s"])
    out = git_out("show", "-s", "--format=" + fmt,
                  "--date=format:%Y-%m-%d %H:%M:%S", sha).rstrip("\n")
    full, ct, cd, tree, parents, subject = out.split(SEP, 5)
    return {
        "sha": full, "short": full[:7], "ct": int(ct), "cd": cd,
        "tree": tree, "tree7": tree[:7],
        "parents": parents.split() if parents.strip() else [],
        "subject": subject.strip(),
    }


def changelog_lines(sha):
    p = git("show", "%s:docs/CHANGELOG.md" % sha)
    if p.returncode != 0:
        return "—"
    return str(p.stdout.count("\n"))


SHORTSTAT_RE = re.compile(
    r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?")


def short_stat(prev, cur):
    """git --shortstat 转紧凑中文：`3 文件 +29/−0`。

    amend 后 parent 会变（新旧两版成为同父兄弟），此时 `--is-ancestor` 判否，
    但两棵树照样能 diff，而且这个 diff 正是「这一步改了什么」——所以不做祖先判断，
    只对「同一天内相邻两版」直接比。格式不认识就退回 git 原文。
    """
    raw = git_out("diff", "--shortstat", prev, cur).strip().replace("\n", " ")
    if not raw:
        return ""
    m = SHORTSTAT_RE.search(raw)
    if not m:
        return raw
    files, ins, dele = m.group(1), m.group(2) or "0", m.group(3) or "0"
    return "%s 文件 +%s/−%s" % (files, ins, dele)


def delta(prev, cur):
    if prev is None:
        base = cur["parents"][0][:7] if cur["parents"] else "（根提交）"
        return "起点（父 `%s`）" % base
    p = prev["short"]
    stat = short_stat(prev["sha"], cur["sha"])
    if not stat:
        return "树与 `%s` 全等" % p
    tag = "（同位 amend）" if cur["parents"] and prev["parents"] == cur["parents"] else ""
    return "`%s` → 本版：%s%s" % (p, stat, tag)


def render_row(n, info, prev):
    subj = info["subject"].replace("|", "\\|").replace("\n", " ")
    if len(subj) > 44:
        subj = subj[:44] + "…"
    return "| %d | `%s` | %s | %s | %s | `%s` | %s |" % (
        n, info["short"], info["cd"], delta(prev, info),
        changelog_lines(info["sha"]), info["tree7"], subj)


def reflog_shas(branch, scan):
    """reflog 里出现过的全部 sha（HEAD + 当前分支两路合并，保序去重）。"""
    raws = []
    for ref in ("refs/heads/%s" % branch, "HEAD"):
        p = git("reflog", "show", "--format=%H", ref)
        if p.returncode == 0:
            raws += [l.strip() for l in p.stdout.splitlines() if l.strip()]
    if scan and scan > 0:
        raws = raws[:scan]
    seen, uniq = set(), []
    for r in raws:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def orphan_shas(candidates, head):
    """不在 head 祖先链上的候选 = 已脱离（amend / reset / rebase 掉的）。"""
    out = []
    for sha in candidates:
        if sha == head:
            continue
        if git("merge-base", "--is-ancestor", sha, head).returncode != 0:
            out.append(sha)
    return out


def ledger_rows(text):
    """台账里已登记的 (序号, 短 sha)。"""
    rows = []
    for line in text.splitlines():
        m = ROW_RE.match(line)
        if m:
            rows.append((int(m.group(1)), m.group(2)))
    return rows


def section_bounds(lines, date_key, branch):
    """返回 (小节头下标, 小节结束下标, 是否已存在)。"""
    head = "## %s（%s）" % (date_key, branch)
    for i, line in enumerate(lines):
        if line.strip() == head:
            end = len(lines)
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("## "):
                    end = j
                    break
            return i, end, True
    return len(lines), len(lines), False


def insert_rows(text, date_key, branch, rows):
    """把小节不存在则新建、存在则插到该小节表格末尾。既有行不动。"""
    if not text.strip():
        text = PREAMBLE
    lines = text.splitlines()
    idx, end, exists = section_bounds(lines, date_key, branch)
    if not exists:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ["", "## %s（%s）" % (date_key, branch), "", TABLE_HEAD, TABLE_RULE] + rows
        return "\n".join(lines) + "\n"

    last_tbl = None
    for j in range(idx + 1, end):
        if lines[j].lstrip().startswith("|"):
            last_tbl = j
    if last_tbl is None:
        lines[end:end] = ["", TABLE_HEAD, TABLE_RULE] + rows
    else:
        lines[last_tbl + 1:last_tbl + 1] = rows
    return "\n".join(lines) + "\n"


def section_tail_sha(text, date_key, branch):
    """该日期小节最后一行的 sha —— 上一版可能已经入账，不在本次候选集里。"""
    lines = text.splitlines()
    idx, end, exists = section_bounds(lines, date_key, branch)
    if not exists:
        return None
    last = None
    for j in range(idx + 1, end):
        m = ROW_RE.match(lines[j])
        if m:
            last = m.group(2)
    return last


def build(args):
    """算「该写什么」，不碰磁盘。

    返回 (branch, [(日期, [行…])], 完整时间线)。行在锁外渲染完毕，锁内只做字符串插入
    —— `update_text` 持有文件锁，别在锁里跑 git（一次 diff 可能要几百毫秒）。
    """
    branch = args.branch or git_out("symbolic-ref", "--quiet", "--short", "HEAD").strip()
    head = git_out("rev-parse", branch).strip()
    text = atomicio.read_text(str(args.ledger), default="")
    known = {short[:7] for _, short in ledger_rows(text)}

    candidates = reflog_shas(branch, args.scan)
    fresh = [s for s in candidates if s[:7] not in known]
    todo = orphan_shas(fresh, head)

    full = sorted(
        [show_info(s) for s in todo] + [show_info(head)],
        key=lambda i: i["ct"],
    )
    # 只为「脱离的」出行。与上一版比较限定在同一天：跨日就拿几周前的提交比，diff 无意义。
    out, prev = [], None
    for info in full:
        if info["sha"] == head:
            continue
        same_day = prev is not None and prev["cd"][:10] == info["cd"][:10]
        out.append((info, prev if same_day else None))
        prev = info

    groups = []
    for info, p in out:
        key = info["cd"][:10]
        if groups and groups[-1][0] == key:
            groups[-1][1].append((info, p))
        else:
            groups.append((key, [(info, p)]))

    seq = max([n for n, _ in ledger_rows(text)] or [0])
    rendered = []
    for key, items in groups:
        rows = []
        # 本组第一行的「上一版」可能是台账里同一天的末尾那条（已入账，故不在候选集里）。
        tail = None
        try:
            tail_sha = section_tail_sha(text, key, branch)
            tail = show_info(tail_sha) if tail_sha else None
        except GitError:
            tail = None
        for i, (info, p) in enumerate(items):
            if p is None and i == 0 and tail is not None:
                p = tail
            seq += 1
            rows.append(render_row(seq, info, p))
        rendered.append((key, rows))
    return branch, rendered, full


def do_check(args):
    branch = args.branch or git_out("symbolic-ref", "--quiet", "--short", "HEAD").strip()
    head = git_out("rev-parse", branch).strip()
    text = atomicio.read_text(str(args.ledger), default="")
    rows = ledger_rows(text)
    known = {short[:7] for _, short in rows}
    missing = [s for s in orphan_shas(reflog_shas(branch, args.scan), head)
               if s[:7] not in known]

    gone = [s for _, s in rows if git("cat-file", "-e", "%s^{commit}" % s).returncode != 0]
    back = [s for _, s in rows
            if s not in gone and git("merge-base", "--is-ancestor", s, head).returncode == 0]

    print("台账：%s" % args.ledger)
    print("已登记 %d 条，其中对象缺失 %d 条、已回到 %s 祖先链 %d 条"
          % (len(rows), len(gone), branch, len(back)))
    if gone:
        print("  ! 对象已不可达（被 gc？）：%s" % " ".join(gone))
    if back:
        print("  i 这些 sha 现在又成了 %s 的祖先（历史改回去了？）：%s"
              % (branch, " ".join(back)))
    if missing:
        print("  ! 有 %d 个脱离的 sha 未入账：%s"
              % (len(missing), " ".join(s[:7] for s in missing)))
        return 1
    print("OK 所有脱离的 sha 都已入账")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="把脱离 main 的 sha 追加进改写台账（只追加、不重排）")
    ap.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER,
                    help="台账路径（默认 %(default)s）")
    ap.add_argument("--to", type=Path, default=None, help="同 --ledger")
    ap.add_argument("--branch", default=None, help="判定基准分支（默认当前分支）")
    ap.add_argument("--repo", type=Path, default=None,
                    help="在哪个仓库里跑（默认脚本所在仓库，测试时指向临时仓库）")
    ap.add_argument("--scan", type=int, default=80,
                    help="只看最近 N 条 reflog（0=全量，默认 80）")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写盘")
    ap.add_argument("--check", action="store_true", help="只核对未入账项，rc=1 表示有")
    ap.add_argument("--quiet", action="store_true", help="只在真写入时输出一行（钩子用）")
    args = ap.parse_args(argv)
    global REPO
    if args.repo is not None:
        REPO = Path(args.repo).resolve()
    if args.to is not None:
        args.ledger = args.to
    elif args.repo is not None:
        args.ledger = REPO / ".workbuddy" / "memory" / "REWRITE-LEDGER.md"
    args.ledger = Path(args.ledger)

    if args.check:
        return do_check(args)

    branch, rendered, full = build(args)
    if not rendered:
        if not args.quiet:
            print("无需追加：reflog 里所有脱离 %s 的 sha 都已入账" % branch)
            if len(full) > 1:
                print("（本次比对了 %d 条，HEAD = `%s`）"
                      % (len(full), full[-1]["short"]))
        return 0

    if args.dry_run:
        print("== 将追加到 %s ==" % args.ledger)
        for key, rows in rendered:
            print("\n## %s（%s）\n" % (key, branch))
            print(TABLE_HEAD)
            print(TABLE_RULE)
            for r in rows:
                print(r)
        print("\n== 仅供对照：含当前 HEAD 的完整时间线（HEAD 不入账）==")
        for i, info in enumerate(full, 1):
            mark = " ← HEAD" if info is full[-1] else ""
            print("%2d. `%s` %s tree=%s %s%s" % (
                i, info["short"], info["cd"], info["tree7"], info["subject"][:40], mark))
        return 0

    args.ledger.parent.mkdir(parents=True, exist_ok=True)

    def apply(text):
        for key, rows in rendered:
            text = insert_rows(text, key, branch, rows)
        return text

    atomicio.update_text(str(args.ledger), apply, newline="", default="")
    total = sum(len(r) for _, r in rendered)
    print("已追加 %d 条到 %s（%s）"
          % (total, args.ledger, "、".join(k for k, _ in rendered)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
