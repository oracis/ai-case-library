#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号两类「已犯过」错误的**静态回归闸**（2026-12-04，CHANGELOG #297）。

背景
----
12-04 公众号 promptmonitor 那篇，读者打开看到的第一屏是编辑器工具栏：

    「正文不能有违反公众平台协议、相关法律法规和政策内容，请重新编辑」
    「继续保存下一处」「当前为开放转载文章，不支持修改」「12px 14px 15px」

两条根因，都是**一次性的临时脚本**造成的，正式流程本身没写错：

  ① **取正文时读了 `#js_editor` 整个容器的 innerHTML**。容器里除了正文，
     还挂着工具栏、提示层、面包屑 —— 一起被当正文写回去了。
     正式读法是 `wechat_publish.read_draft_body()`（`_BODY_SCAN_JS` +
     `pick_body_from_blocks`，按块挑、还带 expect_title 校验）。
  ② **短链被手工转录时少了一个字符**：台账写 `.../s/Xfz39M6I-Tcs-d8wFxT0G`，
     正确是 `...FxT0Gw`。少一个字符，微信直接回「参数错误」，用它回读正文
     永远是 0 字 —— 于是「正文为空」和「页面参数错误」两个假象同时成立，
     排查方向被带偏很久。

判据
----
本脚本**不判内容**（内容形态归 `publish_guard.scan_content`，含
`editor_ui_residue` 那条 block），只判「两类事故的成因还在不在」：

  ① 代码反模式：`scripts/**.py` 里同一行同时出现 `#js_editor` 与 `innerHTML`
     ⇒ 有把整容器当正文读/写的写法。确需如此时在该行或其上方 3 行写
     `wx-body-allow: 原因`，脚本认这行豁免。
  ② 台账短链：`data/wechat_published.json` / `data/publish_manifest.json` 里
     所有 `mp.weixin.qq.com/s/<id>` 的 `<id>` 必须是 22 个 `[A-Za-z0-9_-]`
     ⇒ 手工转录少字会在这儿被抓住。
  ③ 存量体检（warn，不拦）：`status/state=published` 却记着 9 位草稿 id
     （`1000xxxxx`）—— 真发表 id 是 10 位（`2247xxxxxx`）。这是历史欠账，
     一上来就 block 等于把提交全堵死，先报数。

用法
----
    python -X utf8 scripts/check_wechat_regress.py           # 全仓扫描
    python -X utf8 scripts/check_wechat_regress.py --staged  # pre-commit 用
    python -X utf8 scripts/check_wechat_regress.py --json

退出码：0 全过（warn 不影响）｜1 有 FAIL｜2 环境问题（git 不可用等）
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 公众号 /s/ 短链的 id 段：实测 22 字符（含 - 与 _）。今天少一个字符就是 21。
WX_SHORT = re.compile(r"mp\.weixin\.qq\.com/s/([A-Za-z0-9_-]+)")
SHORT_LEN = 22

# 9 位 = 草稿 id（1000xxxxx）；10 位 = 已发表 id（2247xxxxxx）
DRAFT_ID = re.compile(r"^1000\d{5}$")
PUBLISHED_STATES = ("published", "auditing", "审核中")

LEDGERS = ("data/wechat_published.json", "data/publish_manifest.json",
           "data/wechat_standalone.json")

# 反模式要两个记号同时出现才算（分开写是为了本文件不自撞）
NEEDLE_CONTAINER = "#js_" + "editor"
NEEDLE_INNER = "inner" + "HTML"
ALLOW_MARK = "wx-body-allow:"

SKIP_DIRS = ("_backups", "tmp", "fixtures", "__pycache__", ".git",
             "node_modules", "_oneoff")


def _read(path):
    with io.open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _rel(path):
    try:
        return os.path.relpath(path, ROOT)
    except ValueError:
        return path


def _allowed(lines, idx):
    """该行或上方 3 行里有 `wx-body-allow:` 就豁免。"""
    for j in range(max(0, idx - 3), idx + 1):
        if ALLOW_MARK in lines[j]:
            return True
    return False


def _skipped(path):
    """归档/临时目录不参与「现行代码」审计。

    `scripts/_oneoff/` 里躺的正是本次事故的凶器（`fix_wx_promptmonitor.py`
    第 15 行、`rewrite_wx_promptmonitor.py` 第 27 行就是那两句 `#js_editor`
    取 innerHTML）。它们是**留证**用的历史脚本，不是流水线代码 —— 一律审计
    等于每次提交都被自己的历史堵死，闸就变成摆设了。
    """
    rel = _rel(path).replace("\\", "/")
    return any(part in SKIP_DIRS for part in rel.split("/"))


def scan_code(paths):
    """① 代码反模式。paths 为绝对路径列表（只含 .py）。"""
    bad = []
    for p in paths:
        if os.path.basename(p) == os.path.basename(__file__):
            continue                      # 本文件自己就有这两个记号
        if _skipped(p):
            continue                      # 归档/临时目录：历史证据，不审计
        try:
            lines = _read(p).split("\n")
        except (IOError, OSError):
            continue
        for i, ln in enumerate(lines):
            if NEEDLE_CONTAINER not in ln:
                continue
            if NEEDLE_INNER not in ln:
                continue
            if _allowed(lines, i):
                continue
            bad.append({"file": _rel(p), "line": i + 1,
                        "code": ln.strip()[:100]})
    return bad


def scan_ledger_links(paths=None):
    """② 短链长度 + ③ 已发表却记草稿 id。

    paths 缺省用 `LEDGERS`（相对 ROOT）；单测传绝对路径即可（`os.path.join`
    遇到绝对路径会整体替换，见 `test_check_wechat_regress`）。
    """
    bad, warn = [], []
    for rel in (paths or LEDGERS):
        p = os.path.join(ROOT, rel)
        if not os.path.isfile(p):
            continue
        try:
            data = json.loads(_read(p))
        except ValueError as e:
            bad.append({"file": rel, "line": 0,
                        "code": "JSON 解析失败：%s" % e})
            continue
        for path, node in _walk(data):
            if not isinstance(node, dict):
                continue
            url = str(node.get("url") or node.get("content_url") or "")
            for m in WX_SHORT.finditer(url):
                sid = m.group(1)
                if len(sid) != SHORT_LEN:
                    bad.append({
                        "file": rel, "line": 0,
                        "code": "%s 短链 %d 字符（应 %d）：%s"
                                % (path, len(sid), SHORT_LEN, sid)})
            aid = str(node.get("appmsgid") or node.get("remote_id") or "")
            st = str(node.get("status") or node.get("state") or "")
            if aid and st in PUBLISHED_STATES and DRAFT_ID.match(aid):
                warn.append("%s：state=%s 但 appmsgid=%s 是 9 位草稿 id"
                            "（真发表 id 是 10 位）" % (path or rel, st, aid))
    return bad, warn


def _walk(node, path=""):
    """深度遍历，产出 (路径串, 节点)。路径串用于报错定位。"""
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                for item in _walk(v, "%s/%s" % (path, k)):
                    yield item
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, (dict, list)):
                for item in _walk(v, "%s[%d]" % (path, i)):
                    yield item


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
    ap = argparse.ArgumentParser(description="公众号两类历史错误的静态回归闸")
    ap.add_argument("--staged", action="store_true",
                    help="只查 staged 的 .py（pre-commit 用）；台账仍全查")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args(argv)

    try:
        if a.staged:
            files = [p for p in staged_files()
                     if p.endswith(".py") and os.path.isfile(p)]
        else:
            files = all_py()
    except (RuntimeError, OSError) as e:
        print("[wechat 回归闸] 拿不到文件清单：%s" % e)
        return 2

    code_bad = scan_code(files)
    link_bad, link_warn = scan_ledger_links()
    bad = code_bad + link_bad

    if a.json:
        print(json.dumps({"ok": not bad, "bad": bad, "warn": link_warn},
                         ensure_ascii=False, indent=1))
        return 0 if not bad else 1

    print("[wechat 回归闸] 查了 %d 个 .py、%d 本台账" % (len(files), len(LEDGERS)))
    if code_bad:
        print("\n✗ ① 有人把 `#js_editor` 整个容器当正文读/写：")
        for b in code_bad:
            print("   %s:%d  %s" % (b["file"], b["line"], b["code"]))
        print("   ⇒ 改正文只走 `wechat_publish._set_body`；读正文用 "
              "`read_draft_body()`。")
        print("   ⇒ 确需如此，在该行或上方 3 行写 `wx-body-allow: 原因`。")
    if link_bad:
        print("\n✗ ② 台账里的公众号短链/结构不对：")
        for b in link_bad:
            print("   %s  %s" % (b["file"], b["code"]))
        print("   ⇒ 短链少一个字符，微信就回「参数错误」，用它回读正文永远 0 字"
              "（今天排查被带偏就栽在这儿）。")
    if link_warn:
        print("\n⚠ ③ 存量欠账 %d 条（不拦）：" % len(link_warn))
        for w in link_warn[:5]:
            print("   %s" % w)
        if len(link_warn) > 5:
            print("   …其余 %d 条" % (len(link_warn) - 5))

    if bad:
        print("\n合计 FAIL %d 条。" % len(bad))
        return 1
    print("✓ 两类成因都不在了%s。" %
          ("（存量欠账 %d 条见上）" % len(link_warn) if link_warn else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
