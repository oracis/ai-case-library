#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号「已发表却记着 9 位草稿 id」存量欠账一次性补登（2026-12-31）。

同类先例：`wx_published_id_backfill.py`（#290 系，11-30 批 12 条）——
本脚本同一类欠账的 12-31 批 50 条；同类事故按红线 #28 应改既有脚本，
但两批证据来源不同（本批多「真 id 在 note 里」一路），故分开留证、
互相在 docstring 里指路，后续再欠账优先改其中之一，不开第三个文件。

背景
----
红线 #21：群发后公众号 id 会变脸，真 id 另记字段、发完必回填。
`check_wechat_regress.py` 第③条（warn，不拦）数出 50 条欠账：

    state=published 但 appmsgid=1000xxxxx 是 9 位草稿 id，真发表 id 是 10 位。

欠账分布与真 id 来源
--------------------
* `data/wechat_published.json`：50 条。
  - 45 条真 id 已记在同节点 `published_appmsgid`（先例 #247 的字段）；
  - 5 条没有 `published_appmsgid`，但发布自动化当时在 `note` 里写了
    「新 appmsgid=2247xxxxxx」——同一个真 id，从 note 解析。
* `data/ledger.db` `platform_posts`（platform='wechat'）：同一批 50 条
  `remote_id` 也是草稿 id。`draft_id` 列本来就存草稿号，不动。

修法（沿 #247 先例）
--------------------
* JSON：`appmsgid` ← 真 id（10 位 2247xxxxxx），其余字段一律不动；
  `published_appmsgid` 保留作为出处证据。note 追加一句补登标记。
* db：一条 UPDATE 一行，`remote_id` ← 真 id；`draft_id` 不动；
  `updated_at` 刷新。审计说明**不写** `platform_posts.note`（红线 #22）。

写盘走 `atomicio.write_json`（缩进 2、UTF-8、原子替换）。默认干跑，
`--apply` 才落盘；落盘前先把 JSON 和 db 各备份一份到 tmp/。

用法::

    python -X utf8 scripts/_oneoff/backfill_wx_real_appmsgid.py           # 干跑
    python -X utf8 scripts/_oneoff/backfill_wx_real_appmsgid.py --apply   # 落盘

退出码：0 = 干跑/补登成功且复检归零；1 = 有条目解不出真 id 或复检未归零。
"""
import argparse
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

PUB = os.path.join(ROOT, "data", "wechat_published.json")
DB = os.path.join(ROOT, "data", "ledger.db")

# 9 位 = 草稿 id（1000xxxxx）；真发表 id = 10 位 2247xxxxxx（与回归闸同口径）
DRAFT_ID = re.compile(r"^1000\d{5}$")
REAL_ID = re.compile(r"^2247\d{6}$")
REAL_IN_NOTE = re.compile(r"新 appmsgid=(2247\d{6})")
PUBLISHED_STATES = ("published", "auditing", "审核中")
MARK = "2026-12-31 真 appmsgid 回填"


def build_plan(data):
    """扫出待补条目并解出真 id。返回 [(key, node, 草稿id, 真id, 来源)] / [缺证据条目]。"""
    plan, missing = [], []
    for key, node in data.items():
        if not isinstance(node, dict):
            continue
        st = str(node.get("status") or node.get("state") or "")
        aid = str(node.get("appmsgid") or "")
        if st not in PUBLISHED_STATES or not DRAFT_ID.match(aid):
            continue
        pid = str(node.get("published_appmsgid") or "")
        if REAL_ID.match(pid):
            plan.append((key, node, aid, pid, "published_appmsgid"))
            continue
        m = REAL_IN_NOTE.search(str(node.get("note") or ""))
        if m:
            plan.append((key, node, aid, m.group(1), "note"))
        else:
            missing.append((key, aid))
    return plan, missing


def dry_run(data):
    plan, missing = build_plan(data)
    print("[干跑] 待补 %d 条，缺证据 %d 条" % (len(plan), len(missing)))
    for key, _node, aid, pid, src in plan:
        print("  %-32s %s -> %s (%s)" % (key, aid, pid, src))
    for key, aid in missing:
        print("  ✗ %-32s %s 解不出真 id（既无 published_appmsgid，note 也没有）" % (key, aid))
    return plan, missing


def apply_plan(data, plan):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    # 备份先行（改前留退路）
    bak_json = os.path.join(ROOT, "tmp", "wechat_published.json.bak_" + stamp)
    bak_db = os.path.join(ROOT, "tmp", "ledger.db.bak_" + stamp)
    shutil.copy2(PUB, bak_json)
    shutil.copy2(DB, bak_db)
    print("[备份] %s" % bak_json)
    print("[备份] %s" % bak_db)

    # ① JSON：只改 appmsgid，note 追加补登标记，其余字段不动
    for key, node, _aid, pid, src in plan:
        node["appmsgid"] = pid
        note = str(node.get("note") or "")
        node["note"] = (note + ("｜" if note else "") + "%s（出自 %s）" % (MARK, src))
    atomicio.write_json(PUB, data, indent=2, trailing_newline=True)
    print("[JSON] 更新 %d 条 appmsgid -> data/wechat_published.json" % len(plan))

    # ② db：一条 UPDATE 一行，只动 remote_id 与 updated_at
    conn = sqlite3.connect(DB)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for key, _node, aid, pid, _src in plan:
        cur = conn.execute(
            "UPDATE platform_posts SET remote_id=?, updated_at=? "
            "WHERE platform='wechat' AND case_id=? AND remote_id=?",
            (pid, now, key, aid))
        n += cur.rowcount
    conn.commit()
    conn.close()
    print("[db] UPDATE 命中 %d/%d 行（未命中通常是 db 无该 case_id 行）"
          % (n, len(plan)))
    return n


def recheck():
    """复检：重跑回归闸第③条口径，归零才算完成。"""
    import subprocess
    out = subprocess.run(
        [sys.executable, "-X", "utf8",
         os.path.join(ROOT, "scripts", "check_wechat_regress.py"), "--json"],
        capture_output=True, text=True)
    try:
        res = json.loads(out.stdout)
    except ValueError:
        print("[复检] 回归闸输出不可解析：%s" % out.stdout[:200])
        return False
    print("[复检] 回归闸 warn = %d（应归 0）" % len(res.get("warn", [])))
    for w in res.get("warn", [])[:5]:
        print("  仍欠：" + w)
    return not res.get("warn")


def main(argv=None):
    ap = argparse.ArgumentParser(description="公众号真 appmsgid 存量补登")
    ap.add_argument("--apply", action="store_true", help="真落盘（默认干跑）")
    a = ap.parse_args(argv)

    with io.open(PUB, encoding="utf-8") as f:
        data = json.load(f)
    plan, missing = dry_run(data)
    if missing:
        print("\n[中断] %d 条缺真 id 证据，需线上回读（9222 登录态）后再补，"
              "本脚本不猜。" % len(missing))
        return 1
    if not plan:
        print("[无欠账] 无需补登。")
        return 0
    if not a.apply:
        print("\n[干跑] 加 --apply 落盘。")
        return 0
    apply_plan(data, plan)
    ok = recheck()
    print("[完成]" if ok else "[复检未归零]")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
