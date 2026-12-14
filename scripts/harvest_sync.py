#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机每日采集 + 补提交到 data 分支：把 harvest.yml 的提交流程原样搬到本地跑。

为什么还要一个脚本（2026-12-14）
--------------------------------
采集队列（data/inbox.json / data/inbox_archive.json / data/last_harvest.json）
自 2026-09-24 起只提交到独立的 `data` 分支，main 不追踪它们（.gitignore 挡着）。
旧脚本 `daily_harvest.py` 还是 main 时代的三段逻辑（`git add -- data/` → 看
`git status` → 提交到当前分支）：这三个文件被忽略，它在本地永远看不到变化，
只会打印「没有可提交的改动」。云端 harvest.yml 已改成直接调 harvest.py +
git 管件造提交；本机要定时复跑同一件事，就把那段逻辑照抄过来：

  1. `git fetch origin data`，把 data 分支上的三个队列文件写回工作区（只写文件、
     不碰索引；等价于 workflow 里的 `git show "origin/data:$f" > "$f"`）
  2. 跑 scripts/harvest.py（参数与 workflow 一致：--source / --limit / --dry-run）
  3. 校验：data/*.json 必须都是合法 JSON；harvest 不许弄脏被追踪的 data/ 文件；
     暂存区里不许有别的暂存改动（防止把人工未提交的改动带进 data 分支提交）
  4. 提交：`git add -f` 三个队列文件 → 与 origin/data 比有没有真变化 → 没变化
     就清掉暂存并退出 0；有变化就 `write-tree` + `commit-tree -p origin/data`
     造提交，再 `git push origin NEW:refs/heads/data`。**本地 main 指针全程不动**。
  5. 推送成功后补齐本地 origin/data 引用（Windows 上引用偶尔落不了盘的兜底）
  6. 无论成功失败，退出前都把队列文件从暂存区退回，本机索引保持 HEAD 状态

刻意不做的事：
  · 不跑全量 selftest.py（docs/ARCHITECTURE.md §四 第 5 条：本机被 SIGTERM 会把
    固件写进 SQLite 真值表）。本机定时任务只做 JSON 合法性 + data/ 干净断言。
  · 不碰 main、不 `git commit` 到当前分支（2026-10-19 连挂 25 天的教训：
    data 分支的提交必须直接挂在 origin/data 上，用 commit-tree 造）。
  · 不改 data/cases.json 等精写数据，只搬运采集队列；精写仍需人工核实。

用法：
    python scripts/harvest_sync.py                 # 取队列 → 采集 → 校验 → 推 data
    python scripts/harvest_sync.py --dry-run       # 只演练（harvest.py --dry-run，不提交）
    python scripts/harvest_sync.py --limit 30      # 透传给 harvest.py
    python scripts/harvest_sync.py --source hn     # 只采某个源

--dry-run 仍会先取回 origin/data 的队列到工作区（与真实跑一致，否则演练结果不准），
但 harvest.py 不写任何文件、本脚本不暂存不提交不推送。

退出码：0 = 正常（含「无新增，不造提交」）；1 = 出错（前置检查/采集/校验/推送失败）
日志同时打印到标准输出并追加到 logs/harvest_sync.log（logs/ 被 gitignore）。
"""
import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime

from _bootstrap import DATA, ROOT, SCRIPTS  # noqa: E402  统一入口样板（P1-1）

HARVEST = os.path.join(SCRIPTS, "harvest.py")

# 采集队列三件套：被 .gitignore 忽略，只存在于 data 分支（必须 git add -f）
QUEUE_FILES = (
    "data/inbox.json",
    "data/inbox_archive.json",
    "data/last_harvest.json",
)

# 超过这个秒数的 .git/index.lock 视为上次异常中断留下的，可以清理
STALE_LOCK_SECONDS = 600

# 无人值守的环境里，git 绝不能停下来等人输入密码 —— 否则定时任务会一直挂着
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")

# 运行日志（logs/ 被 .gitignore 忽略，追加写入不会弄脏工作区）
LOG_REL = os.path.join("logs", "harvest_sync.log")

# git fetch 在远端没有 data 分支时的报错特征（视为「首次运行，还没有 data 分支」）
MISSING_REMOTE_REF = ("couldn't find remote ref", "no such remote ref")


def log(msg):
    """打印到 stdout，并追加进 logs/harvest_sync.log（写日志失败不影响主流程）。"""
    print(msg)
    try:
        lp = os.path.join(ROOT, LOG_REL)
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        with open(lp, "a", encoding="utf-8", newline="") as f:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write("%s %s\n" % (stamp, msg))
    except OSError:
        pass


def git(*args, **kw):
    """跑一条 git 命令，返回 (rc, 合并后的输出)。超时返回 124，找不到 git 返回 127。"""
    timeout = kw.pop("timeout", 300)
    try:
        p = subprocess.run(["git"] + list(args), cwd=ROOT, env=ENV,
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError:
        return 127, "找不到 git 命令，请先安装 git 并加进 PATH"
    except subprocess.TimeoutExpired:
        return 124, "git %s 超时（%d 秒）" % (args[0] if args else "", timeout)
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


def git_bytes(*args, **kw):
    """跑一条 git 命令，返回 (rc, stdout 原始字节, stderr 文本)。

    取队列文件必须走字节：text=True 会按平台把换行翻成 CRLF，写回工作区就是
    CRLF 污染（check_eol 第 2 道闸拦的就是这个）。
    """
    timeout = kw.pop("timeout", 300)
    try:
        p = subprocess.run(["git"] + list(args), cwd=ROOT, env=ENV,
                           capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return 127, b"", "找不到 git 命令，请先安装 git 并加进 PATH"
    except subprocess.TimeoutExpired:
        return 124, b"", "git %s 超时（%d 秒）" % (args[0] if args else "", timeout)
    err = (p.stderr or b"").decode("utf-8", "replace").strip()
    return p.returncode, p.stdout or b"", err


def ensure_identity():
    """确认 git 有可用的提交身份（全局或局部都算）。commit-tree 必须用它。"""
    name = git("config", "user.name")[1]
    mail = git("config", "user.email")[1]
    return bool(name and mail)


def handle_index_lock():
    """处理 .git/index.lock，返回 (能否继续, 说明)。

    无人值守的定时任务里，一个卡死的锁会让之后每一次提交都静默失败，
    所以这里做一次保守处理：只清理超过 10 分钟的锁，太新的说明真有一次 git 在跑。
    """
    lock = os.path.join(ROOT, ".git", "index.lock")
    if not os.path.exists(lock):
        return True, ""
    age = time.time() - os.path.getmtime(lock)
    if age < STALE_LOCK_SECONDS:
        return False, (".git/index.lock 是 %.0f 秒前创建的，可能另有一次 git 正在运行，"
                       "本次跳过。" % age)
    try:
        os.remove(lock)
    except OSError as e:
        return False, "清理 .git/index.lock 失败：%s" % e
    return True, "已清理陈旧的 .git/index.lock（%.0f 分钟前留下）" % (age / 60)


def staged_changes():
    """返回 (暂存区改动列表, 错误)。用于确认索引里没有人工暂存的东西。"""
    rc, out = git("diff", "--cached", "--name-only")
    if rc != 0:
        return None, out
    return [l for l in out.splitlines() if l.strip()], ""


def data_status():
    """返回 (data/ 下被追踪文件的改动列表, 错误)。队列文件被 gitignore，不会出现在这里。"""
    rc, out = git("status", "--porcelain", "--", "data/")
    if rc != 0:
        return None, out
    return [l for l in out.splitlines() if l.strip()], ""


def fetch_origin_data():
    """取回 origin/data。返回 (rc, have_data, 说明)。rc != 0 表示不该继续。

    与 workflow 的 `git fetch origin data || true` 的差别：远端「没有 data 分支」
    放过（首建场景），但网络/权限类失败直接中止 —— 宁可这次不采，也不要基于
    陈旧的 origin/data 造提交。
    """
    rc, out = git("fetch", "origin", "data", timeout=300)
    low = (out or "").lower()
    missing = any(m in low for m in MISSING_REMOTE_REF)
    have = git("rev-parse", "--verify", "-q", "origin/data")[0] == 0
    if rc == 0:
        if not have:
            return 1, False, "fetch 成功但找不到 origin/data 引用，放弃本次运行。"
        return 0, True, ""
    if missing:
        if have:
            # 远端分支已不存在：本地残留的引用不能当父提交用，先删掉
            git("update-ref", "-d", "refs/remotes/origin/data")
        return 0, False, "origin/data 不存在（首次采集，本次将创建 data 分支）"
    if not have:
        return 1, False, "git fetch origin data 失败：%s" % out
    return 1, False, ("git fetch origin data 失败（本地有旧引用，为避免基于陈旧父提交"
                      "推送而中止）：%s" % out)


def materialize_queue(have_data):
    """把 data 分支上的队列文件写回工作区。返回 (ok, 说明列表)。只写文件不碰索引。"""
    notes = []
    if not have_data:
        notes.append("origin/data 尚无队列文件，本次从空开始。")
        return True, notes
    for rel in QUEUE_FILES:
        if git("cat-file", "-e", "origin/data:%s" % rel)[0] != 0:
            notes.append("data 分支尚无 %s，本次从空开始。" % rel)
            continue
        rc, blob, err = git_bytes("show", "origin/data:%s" % rel)
        if rc != 0:
            return False, ["读取 origin/data:%s 失败：%s" % (rel, err)]
        dest = os.path.join(ROOT, rel.replace("/", os.sep))
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            # 二进制写：逐字节还原 blob（文本模式在 Windows 上会翻成 CRLF）
            with open(dest, "wb") as f:
                f.write(blob)
        except OSError as e:
            return False, ["写入 %s 失败：%s" % (rel, e)]
        notes.append("已取回 %s（%d 字节）" % (rel, len(blob)))
    return True, notes


def run_harvest(source, limit, max_inbox, dry_run=False):
    """调 harvest.py。参数口径与 harvest.yml 一致（默认 source=all、limit=40）。"""
    cmd = [sys.executable, HARVEST, "--source", source, "--limit", str(limit)]
    if max_inbox is not None:
        cmd += ["--max-inbox", str(max_inbox)]
    if dry_run:
        cmd += ["--dry-run"]
    try:
        p = subprocess.run(cmd, cwd=ROOT, env=ENV, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except FileNotFoundError:
        return 127, "找不到 harvest.py：%s" % HARVEST
    except subprocess.TimeoutExpired:
        return 124, "采集超时（900 秒）"
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


def validate_json():
    """data/*.json 必须全部能解析。返回 (ok, 报告行列表)。与 harvest.yml 校验同口径。"""
    lines = []
    bad = 0
    try:
        names = sorted(n for n in os.listdir(DATA) if n.endswith(".json"))
    except OSError as e:
        return False, ["  [FAIL] 读不到 data 目录：%s" % e]
    for name in names:
        p = os.path.join(DATA, name)
        try:
            with open(p, encoding="utf-8") as f:
                obj = json.load(f)
        except Exception as e:
            lines.append("  [FAIL] %s -> %s" % (name, e))
            bad += 1
            continue
        if isinstance(obj, list):
            n = len(obj)
        elif isinstance(obj, dict):
            v = obj.get("sources", obj)
            n = len(v) if hasattr(v, "__len__") else 0
        else:
            n = 0
        lines.append("  [ok] %-28s %s 项" % (name, n))
    return bad == 0, lines


def read_report():
    """读 data/last_harvest.json（采集简报），读不到返回空 dict。"""
    p = os.path.join(ROOT, "data", "last_harvest.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def commit_subject(report, date=None):
    """提交标题与 harvest.yml 同格式：采集：新增 N 条素材（YYYY-MM-DD）。"""
    added = report.get("added", 0)
    if added is None:
        added = 0
    day = date or datetime.now().strftime("%Y-%m-%d")
    return "采集：新增 %s 条素材（%s）" % (added, day)


def _last_sha(out):
    """从 git 输出里取最后一行合法 sha（40/64 位十六进制），取不到返回空串。"""
    hexchars = "0123456789abcdef"
    for line in reversed((out or "").strip().splitlines()):
        tok = line.strip()
        if len(tok) in (40, 64) and all(c in hexchars for c in tok):
            return tok
    return ""


def reset_queue_index():
    """把三个队列文件从暂存区退回（索引恢复到 HEAD 状态）。

    workflow 的 runner 是一次性的，暂存区留不留脏无所谓；本机不行 ——
    队列文件一旦留在索引里，`git status` 会一直显示「待提交的新文件」，
    把工作区弄脏、还会干扰别的脚本的干净断言。
    """
    git("reset", "-q", "HEAD", "--", *QUEUE_FILES)


def stage_and_commit(have_data, message):
    """把队列文件入暂存区，以 origin/data 为父造提交（不推送）。

    返回 (状态, 说明)：状态为
      "nochange"  暂存区与 data 分支逐字节一致（本次无新增）→ 不造提交
      "nothing"   首建 data 且没有队列文件可提交
      "committed" 已造好提交，说明为新提交 sha
      "error"     出错，说明为原因
    无论哪种结果，退出前都把队列文件从暂存区退回。
    """
    try:
        present = [rel for rel in QUEUE_FILES if os.path.isfile(os.path.join(ROOT, rel))]
        if have_data:
            # data 分支上有的队列文件，工作区必须也有。缺了就是异常：宁可失败，
            # 也不能把「删除」提交上去、把队列抹掉。
            for rel in QUEUE_FILES:
                if git("cat-file", "-e", "origin/data:%s" % rel)[0] == 0:
                    if rel not in present:
                        return "error", "%s 在 data 分支存在但工作区没有，放弃本次提交" % rel
        # 必须先 add -f 再比：diff origin/data 看不见未追踪的工作区文件，
        # 内容一模一样也会报成「deleted file」（2026-10-19 dry-run 踩过）。
        for rel in present:
            rc, out = git("add", "-f", "--", rel)
            if rc != 0:
                return "error", "git add -f %s 失败：%s" % (rel, out)
        rc, out = git("diff", "--cached", "--name-only")
        if rc != 0:
            return "error", "git diff --cached 失败：%s" % out
        staged = [l for l in out.splitlines() if l.strip()]
        if have_data:
            rc, out = git("diff", "--quiet", "--cached", "origin/data", "--", *QUEUE_FILES)
            if rc == 0:
                return "nochange", "队列与 data 分支一致，没有待提交的采集数据（本次无新增）"
            if rc != 1:
                return "error", "与 origin/data 比较失败：%s" % out
            if not staged:
                return "error", "判过有变化，却没有任何队列文件进得了暂存区，不敢造提交"
        elif not staged:
            return "nothing", "没有队列文件可提交（首次运行且本次无采集结果）"

        rc, out = git("write-tree")
        if rc != 0:
            return "error", "git write-tree 失败：%s" % out
        tree = _last_sha(out)
        if not tree:
            return "error", "git write-tree 没返回合法树对象：%s" % out

        # 关键：父提交是 origin/data，不是当前分支 HEAD（2026-10-19 连挂 25 天的修法）
        if have_data:
            rc, out = git("commit-tree", tree, "-p", "origin/data", "-m", message)
        else:
            rc, out = git("commit-tree", tree, "-m", message)
        if rc != 0:
            return "error", "git commit-tree 失败：%s" % out
        new_sha = _last_sha(out)
        if not new_sha:
            return "error", "git commit-tree 没返回合法提交 sha：%s" % out
        return "committed", new_sha
    finally:
        reset_queue_index()


def push_data(new_sha):
    """把新提交推到 data 分支。父是 origin/data，正常情况下是快进。"""
    return git("push", "origin", "%s:refs/heads/data" % new_sha, timeout=600)


def heal_remote_data_ref(new_sha):
    """推送成功后补齐本地 origin/data 引用。

    Windows 上 git 子进程偶尔创建不了 .git/refs/remotes/origin/ 这种嵌套目录，
    于是 push 报告成功、引用却没落盘。这里在引用不等于新 tip 时直接写文件兜底。
    """
    rc, cur = git("rev-parse", "--verify", "-q", "origin/data")
    if rc == 0 and cur.strip() == new_sha:
        return ""
    d = os.path.join(ROOT, ".git", "refs", "remotes", "origin")
    try:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "data"), "w", encoding="ascii", newline="") as f:
            f.write(new_sha + "\n")
    except OSError:
        return ""
    return "已补齐本地 origin/data 引用（[gone] 显示问题的兜底）"


def run(args):
    """主流程。返回退出码：0 正常（含无新增）/ 1 出错。"""
    log("=" * 64)
    log("  采集补提交（data 分支）· %s" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    log("=" * 64)

    # ---------- 0 前置检查 ----------
    if git("rev-parse", "--is-inside-work-tree")[0] != 0:
        log("[!] %s 不是 git 仓库，无法提交。" % ROOT)
        return 1
    if not ensure_identity():
        log("[!] git 没有配置提交身份，无法自动提交。先执行：")
        log('      git config --global user.name "你的名字"')
        log('      git config --global user.email "你的邮箱"')
        return 1
    ok, note = handle_index_lock()
    if note:
        log("[i] %s" % note)
    if not ok:
        return 1
    rc, out = git("ls-files", "--unmerged")
    if rc != 0 or out.strip():
        log("[!] 仓库有未解决的合并冲突，先处理再跑：")
        for line in (out or "").splitlines()[:10]:
            log("      " + line)
        return 1
    staged, err = staged_changes()
    if staged is None:
        log("[!] git diff --cached 失败：%s" % err)
        return 1
    if staged:
        log("[!] 暂存区里已有别的改动（%d 个文件），先处理掉再跑——"
            "别把人工暂存的改动带进 data 分支提交：" % len(staged))
        for line in staged[:10]:
            log("      " + line)
        return 1

    # ---------- 1 取回 data 分支队列 ----------
    log("\n[1/6] 取回 origin/data 上的采集队列")
    rc, have_data, note = fetch_origin_data()
    if note:
        for line in note.splitlines():
            log("      " + line)
    if rc != 0:
        log("[!] 取回队列失败，本次不采集也不提交。")
        return 1
    ok, notes = materialize_queue(have_data)
    for line in notes:
        log("      " + line)
    if not ok:
        log("[!] 写回队列文件失败，本次不采集也不提交。")
        return 1

    # ---------- 2 采集 ----------
    log("\n[2/6] 采集素材（source=%s, limit=%d%s）"
        % (args.source, args.limit, ", dry-run" if args.dry_run else ""))
    rc, out = run_harvest(args.source, args.limit, args.max_inbox, args.dry_run)
    for line in (out or "").splitlines():
        log("      " + line)
    if rc != 0:
        log("[!] 采集失败（rc=%d），本次不提交。" % rc)
        return 1
    report = read_report()

    # ---------- 3 校验 ----------
    log("\n[3/6] 校验 data/*.json")
    ok_json, lines = validate_json()
    for line in lines:
        log(line)
    if not ok_json:
        log("[!] data/*.json 校验失败，本次不提交（远程保持原样）。")
        return 1

    changed, err = data_status()
    if changed is None:
        log("[!] git status 失败：%s" % err)
        return 1
    if changed:
        log("[!] 被追踪的 data/ 文件被改动了，采集不该碰这些，放弃本次提交（远程保持原样）：")
        for line in changed[:10]:
            log("      " + line)
        return 1
    log("      被追踪的 data/ 文件无改动，校验通过。")

    if args.dry_run:
        log("\n--dry-run：演练结束，不暂存、不提交、不推送。")
        return 0

    # ---------- 4 造提交 ----------
    log("\n[4/6] 造提交（父 = origin/data）")
    message = commit_subject(report)
    status, info = stage_and_commit(have_data, message)
    if status == "error":
        log("[!] %s" % info)
        return 1
    if status in ("nochange", "nothing"):
        log("      %s" % info)
        return 0
    new_sha = info
    log("      新提交 %s  %s" % (new_sha[:12], message))
    if have_data:
        parent = git("rev-parse", "--short", "origin/data")[1]
        log("      父提交 origin/data = %s" % parent)
    else:
        log("      首建 data 分支（无父提交）")

    # ---------- 5 推送 ----------
    log("\n[5/6] 推送 data 分支")
    rc, out = push_data(new_sha)
    for line in (out or "").splitlines():
        log("      " + line)
    if rc != 0:
        log("[!] 推送失败：远程 data 分支保持原样（新提交对象只留在本地，不影响任何分支）。")
        log("      若是 non-fast-forward，说明期间 data 被外部推进，下次运行会基于新 tip 重来。")
        return 1
    note = heal_remote_data_ref(new_sha)
    if note:
        log("      %s" % note)
    log("      已推送 %s -> origin/data（main 未动、本地索引已恢复）" % new_sha[:12])

    # ---------- 6 汇报 ----------
    log("\n[6/6] 完成")
    log("=" * 64)
    log("  完成：新增 %s 条，采集队列 %s 条，已推到 origin/data"
        % (report.get("added", "?"), report.get("inbox_total", "?")))
    top = report.get("top") or []
    if top:
        log("\n  本次最值得先看的 %d 条：" % len(top))
        for t in top[:5]:
            log("    · %-28s [%s] %s" % ((t.get("name") or "")[:28],
                                          t.get("source") or "",
                                          t.get("headline") or ""))
    log("=" * 64)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="取回 data 队列 → 采集 → 校验 → 推 data 分支")
    ap.add_argument("--source", default="all",
                    help="采集源，透传给 harvest.py（默认 all）")
    ap.add_argument("--limit", type=int, default=40,
                    help="单源条数上限，透传给 harvest.py（默认 40）")
    ap.add_argument("--max-inbox", type=int, default=None,
                    help="采集队列上限，透传给 harvest.py（默认用 harvest 自己的值）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只演练：harvest.py 加 --dry-run，不写文件、不提交、不推送")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Exception:
        log("[!] 未预期错误：\n%s" % traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
