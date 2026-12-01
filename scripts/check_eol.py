# -*- coding: utf-8 -*-
"""守住「仓库行尾统一 LF」这条线（CHANGELOG #289）。

背景（2026-12-01）：`data/verifications.json` 是 CRLF、`data/cases.json` 是 LF，
用户问「这种格式问题一直反复出现，修过很多次，能不能从源头解决」。查下去发现
**不是 agent 写错**（实测写文件工具原样落 LF，探针 `line1\\nline2\\nline3\\n` 零 CRLF），
而是三条链路叠加：

  1. 裸 `open(path, "w")` 在 Windows 文本模式下把 `\\n` 翻成 `\\r\\n`。
     `sync_longtail.py` 写 `data/longtail_sync.json`（1258 处 CRLF）、
     `bili_draft_sync.py` 写 `data/bili_drafts.json`（220 处）、
     `make_article.py` 写 `out/articles/*.html`（20 个文件）—— 行数逐一命中。
  2. `atomicio.detect_newline()` **跟随原文件行尾** ⇒ 一旦被写成 CRLF，之后所有
     写入继续 CRLF（自我固化）；手修的 LF 下次跑脚本又被覆盖回 CRLF。
  3. `.gitattributes` 的 `* text=auto eol=lf` 让 git 比较时把工作区 CRLF 规范化
     成 LF 再比 blob ⇒ `git status` 干净 ⇒ `i/lf w/crlf` 是「看起来健康」的状态，
     没人报错、没人发现。**这才是「修过很多次还反复」的机械原因。**

第 1、2 条已在同批改动里堵住（裸写补 `newline=""`、写台账不再跟随）。
这个脚本是第 3 条的兜底：把「工作区行尾与 attributes 声明不符」变成可执行判据。
裸写点全仓有 221 处，不可能逐个改完；**闸是唯一能覆盖全部写入路径的手段**。

判据（`git ls-files --eol` 是唯一权威源：比逐文件读快，且与 git 同口径）
  FAIL   attr 要 `eol=lf`，工作区是 `w/crlf` 或 `w/mixed`
         → 会触发 detect 跟随、第三方 diff 全红、部署 MD5 对不上
  WARN   attr 要 `eol=crlf`（`*.bat` / `*.cmd`），工作区是 `w/lf`
         → cmd 处理 LF 批处理有坑，但不拦提交（避免闸被无视）
  跳过   二进制（`attr/-text`）、空文件（`w/none`）、无明确 eol 声明、
         index 里不存在（已删除）

`--fix` 为什么要自己改字节、而不是让 git 重写：
  实测（2026-12-01）`git checkout-index -f` 与 `git checkout --` 对
  `i/lf w/crlf` 的文件**都是 no-op** —— mtime 一点都不变。因为 git 比较时把
  工作区 CRLF 规范化成 LF 后与 index 相等，它认为「没有工作要做」。这正是这个
  问题能活这么久的原因，也意味着**没人能指望 git 自己修**。
  所以这里按字节归一：`\\r\\n` → `\\n`（`want=crlf` 时再反向转回去）。
  纯字节替换不做编码转换，对 UTF-8 / GBK 都安全（0x0D 0x0A 不会出现在 GBK 双字节
  里）；写完回读验证，不通过就算失败。

`--fix` 的覆盖安全性：
  逐个先判 `git diff --name-only -- <path>`：非空 = 有真实内容改动 ⇒ 跳过并提示，
  绝不覆盖。注意「只有行尾不同」的文件 `git diff` 恰好返回空（规范化后相等）——
  正是我们要重写的那批，判据天然吻合。

用法：
  python -X utf8 scripts/check_eol.py                  # 全量检查，有 FAIL 即 rc=1
  python -X utf8 scripts/check_eol.py --staged         # 只看本次提交的文件（pre-commit）
  python -X utf8 scripts/check_eol.py --fix            # 修（跳过有真实改动的）
  python -X utf8 scripts/check_eol.py --fix --dry-run  # 看会修哪些，不动盘
  python -X utf8 scripts/check_eol.py --json           # 机器可读
退出码：0 干净（或仅 WARN）｜1 有 FAIL｜2 环境错误（不是 git 仓库等）
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# `git ls-files --eol` 单行形状（tab 前是状态，tab 后是路径）：
#   i/lf    w/crlf  attr/text=auto eol=lf \tdata/foo.json
#   i/lf    w/lf    attr/text eol=crlf    \tscripts/x.bat
#   i/-text w/-text attr/-text            \tassets/logo.png
FAIL_STATES = {"crlf", "mixed"}


def _run(args, cwd=None):
    """跑 git 命令，返回 (rc, stdout_bytes)。不抛异常，由调用方判 rc。"""
    p = subprocess.run(args, cwd=str(cwd or ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    return p.returncode, p.stdout


def parse_eol_line(line):
    """解析 `git ls-files --eol` 的一行 → dict 或 None（解析不了就跳过）。

    返回 {'path','index','worktree','attr','want'}：
      index/worktree ∈ {'lf','crlf','mixed','none','-text'}
      want ∈ {'lf','crlf',None}   attributes 明确要求的行尾；None = 无要求
    """
    head, sep, path = line.partition("\t")
    if not sep or not path:
        return None
    toks = head.split()
    index = worktree = None
    attr = ""
    for i, t in enumerate(toks):
        if t.startswith("i/"):
            index = t[2:]
        elif t.startswith("w/"):
            worktree = t[2:]
        elif t.startswith("attr/"):
            # `attr/text=auto eol=lf` 是**两段**：eol= 不带 attr/ 前缀，
            # 必须把 attr/ 之后的 token 全部收进来，否则 want 恒为 None。
            attr = " ".join([t[5:]] + toks[i + 1:])
            break
    if worktree is None:
        return None
    want = None
    if "eol=crlf" in attr:
        want = "crlf"
    elif "eol=lf" in attr:
        want = "lf"
    return {"path": path, "index": index, "worktree": worktree,
            "attr": attr, "want": want}


def classify(entry):
    """把一条解析结果判成 ('ok'|'fail'|'warn'|'skip', 原因)。"""
    if entry is None:
        return "skip", "解析失败"
    wt, want = entry["worktree"], entry["want"]
    if wt in ("-text", "none"):
        return "skip", "二进制或空文件"
    if want is None:
        return "skip", "attributes 无 eol 声明"
    if wt == want:
        return "ok", "符合"
    if want == "lf" and wt in FAIL_STATES:
        return "fail", "attributes 要 LF，工作区是 %s" % wt.upper()
    if want == "crlf" and wt == "lf":
        return "warn", "attributes 要 CRLF，工作区是 LF"
    return "fail", "工作区是 %s，与 attributes 的 %s 都不符" % (wt.upper(), want.upper())


def scan(paths_filter=None):
    """跑一次 `git ls-files --eol`，返回 (entries, 环境错误信息或 None)。

    paths_filter 为 None 时扫全仓；否则只保留集合内的路径。
    """
    rc, out = _run(["git", "ls-files", "--eol"])
    if rc != 0:
        return [], "git ls-files --eol 失败（不在 git 仓库里？）"
    entries = []
    for raw in out.decode("utf-8", "replace").split("\n"):
        e = parse_eol_line(raw)
        if not e:
            continue
        if paths_filter is not None and e["path"] not in paths_filter:
            continue
        entries.append(e)
    return entries, None


def summarize(entries):
    """分组：{'fail':[(path,reason)], 'warn':[...], 'skip':n, 'ok':n}"""
    res = {"fail": [], "warn": [], "ok": 0, "skip": 0}
    for e in entries:
        verdict, why = classify(e)
        if verdict == "ok":
            res["ok"] += 1
        elif verdict == "skip":
            res["skip"] += 1
        else:
            res[verdict].append((e["path"], why))
    return res


def staged_paths():
    """本次 staged 的路径集合（去重）；失败返回 None。"""
    rc, out = _run(["git", "diff", "--cached", "--name-only", "-z"])
    if rc != 0:
        return None
    return {p for p in out.decode("utf-8", "replace").split("\0") if p}


def dirty_paths(paths):
    """工作区相对 index 有**真实内容改动**的路径集合。

    「只有行尾不同」不算：git 规范化后相等，diff 为空 —— 这正是要重写的对象。
    """
    if not paths:
        return set()
    rc, out = _run(["git", "diff", "--name-only", "-z", "--"] + sorted(paths))
    if rc != 0:
        return set(paths)          # 判不出来就当作全脏，宁可不修
    return {p for p in out.decode("utf-8", "replace").split("\0") if p}


def normalize_file(path, want):
    """按 want 重写单个文件的行尾（纯字节，不做编码转换）。

    返回 (是否改动, 错误信息或 None)。`want` 只接受 'lf' / 'crlf'；
    'mixed' 一律先归一到 LF 再按 want 转，避免残留孤立 CR。
    """
    p = ROOT / path
    try:
        raw = p.read_bytes()
    except OSError as exc:
        return False, "读取失败：%s" % exc
    lf = raw.replace(b"\r\n", b"\n")
    new = lf.replace(b"\n", b"\r\n") if want == "crlf" else lf
    if new == raw:
        return False, None
    tmp = p.with_name(p.name + ".eoltmp")
    try:
        tmp.write_bytes(new)
        os.replace(tmp, p)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, "写入失败：%s" % exc
    return True, None


def fix(entries, dry_run=False):
    """按 attributes 重写工作区行尾。返回 (修好, 跳过, 失败)。"""
    targets = [e["path"] for e in entries if classify(e)[0] in ("fail", "warn")]
    if not targets:
        return [], [], []
    dirty = dirty_paths(targets)
    fixed, skipped, failed = [], [], []
    for e in entries:
        p = e["path"]
        if classify(e)[0] not in ("fail", "warn"):
            continue
        if p in dirty:
            skipped.append((p, "有未提交的内容改动，跳过（请先提交或 stash）"))
            continue
        want = e["want"]
        if dry_run:
            fixed.append((p, "会重写为 %s" % (want or "lf").upper()))
            continue
        changed, err = normalize_file(p, want)
        if err:
            failed.append((p, err))
        elif changed:
            fixed.append((p, "已重写为 %s" % want.upper()))
        else:
            skipped.append((p, "读到的行尾已经符合，未改动"))
    return fixed, skipped, failed


def verify_fixed(paths):
    """回读：修完再扫一次，返回仍未通过的文件。『修好了』必须自己证明。"""
    if not paths:
        return []
    entries, err = scan(set(paths))
    if err:
        return [(p, err) for p in paths]
    return [(e["path"], classify(e)[1]) for e in entries
            if classify(e)[0] == "fail"]


def main():
    ap = argparse.ArgumentParser(
        description="检查工作区行尾是否与 .gitattributes 声明一致（默认要 LF）")
    ap.add_argument("--staged", action="store_true",
                    help="只检查本次 staged 的文件（pre-commit 钩子用）")
    ap.add_argument("--fix", action="store_true",
                    help="按 index+attributes 重写工作区行尾（跳过有真实改动的）")
    ap.add_argument("--dry-run", action="store_true", help="配合 --fix，只看会动哪些")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args()

    flt = None
    if args.staged:
        flt = staged_paths()
        if flt is None:
            print("[ERROR] 取不到 staged 文件列表（git diff --cached 失败）")
            return 2
        if not flt:
            if args.json:
                print(json.dumps({"fail": [], "warn": [], "ok": 0, "skip": 0}))
            return 0

    entries, err = scan(flt)
    if err:
        print("[ERROR] %s" % err)
        return 2

    res = summarize(entries)
    fixed = skipped = failed = []
    if args.fix:
        fixed, skipped, failed = fix(entries, dry_run=args.dry_run)
        if fixed and not args.dry_run:
            still = verify_fixed([p for p, _ in fixed])
            if still:
                failed.extend(still)
            # 修完重新扫一次，输出以新状态为准
            entries, err = scan(flt)
            res = summarize(entries)

    if args.json:
        print(json.dumps({
            "fail": res["fail"], "warn": res["warn"],
            "ok": res["ok"], "skip": res["skip"],
            "fixed": fixed, "skipped_dirty": skipped, "failed": failed,
        }, ensure_ascii=False, indent=2))
    else:
        if fixed:
            verb = "将重写" if args.dry_run else "已重写"
            print("%s %d 个文件的换行：" % (verb, len(fixed)))
            for p, why in fixed[:20]:
                print("  · %s  %s" % (p, why))
            if len(fixed) > 20:
                print("  …共 %d 个" % len(fixed))
            print()
        if skipped:
            print("跳过 %d 个（有未提交的内容改动，不覆盖）：" % len(skipped))
            for p, why in skipped[:10]:
                print("  ! %s  %s" % (p, why))
            print()
        if failed:
            print("修复后仍未通过 %d 个：" % len(failed))
            for p, why in failed[:10]:
                print("  ✗ %s  %s" % (p, why))
            print()
        if res["fail"]:
            print("FAIL %d 个文件的行尾与 .gitattributes 不符：" % len(res["fail"]))
            for p, why in res["fail"][:25]:
                print("  ✗ %s  %s" % (p, why))
            if len(res["fail"]) > 25:
                print("  …共 %d 个" % len(res["fail"]))
        if res["warn"]:
            print()
            print("WARN %d 个（不拦提交）：" % len(res["warn"]))
            for p, why in res["warn"][:10]:
                print("  ! %s  %s" % (p, why))
        if res["fail"]:
            print()
            print("──────────────────────────────────────────────────────────")
            print("修法：python -X utf8 scripts/check_eol.py --fix")
            print("（按 .gitattributes 重写工作区行尾；有真实内容改动的文件会被跳过）")
            print("──────────────────────────────────────────────────────────")
        elif not fixed and not args.fix:
            print("[OK] 行尾全部符合 .gitattributes（检查 %d 个，跳过 %d 个，警告 %d 个）"
                  % (res["ok"], res["skip"], len(res["warn"])))

    return 1 if (res["fail"] or failed) else 0


if __name__ == "__main__":
    sys.exit(main())
