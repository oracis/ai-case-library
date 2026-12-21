#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""漂移探针：在临时库里真实跑三条写入路径 + verify，看哪些平台会漂移。

为什么需要它
------------
审核态复核的 `verify()` 回读三样：state / published_at / remote_id。
三条写入路径（cloud / bili / 头条 ledger.mark）各自写法不同，理论上都不该漂移，
但「理论上」不等于「跑一遍」。本脚本用临时库把三条路径真实跑一遍，再调**真实**
`verify()` 判定，输出平台级漂移表。

隔离（红线：绝不碰真账）
----------------------
1. `LEDGER_DB` 环境变量 → 临时库（db.get_conn 全程走它）。
2. `yun_state.DB_PATH` → 临时库（record_publish 用 sqlite3.connect 直连，不走 get_conn）。
3. `yun_state.judge` → 假裁判（不联网，verdict='published' 仍会调 judge）。
4. `ledger.DATA` → 临时目录（JSON 写临时）；`ledger._db_enabled` → True
   （默认 DATA 不在 ROOT/data 就不写 db，这里强制写，才能模拟真实头条路径）。
5. 运行前后对真库 + 真 JSON 做 sha256，末尾打印「真账未变」自证。

用法::

    python -X utf8 scripts/audit_drift_probe.py
"""
from __future__ import print_function

import hashlib
import os
import sqlite3
import sys
import tempfile

# 统一入口样板（P1-1）：先设 LEDGER_DB 再 import 任何项目模块
from _bootstrap import DATA, ROOT, SCRIPTS                        # noqa: E402

_TMP = tempfile.mkdtemp(prefix="audit_drift_")
_TMPDB = os.path.join(_TMP, "ledger.db")
os.environ["LEDGER_DB"] = _TMPDB

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import db                                                       # noqa: E402
import ledger as L                                              # noqa: E402
import yun_state as Y                                           # noqa: E402
import audit_pending_recheck as AR                              # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = """
create table platform_posts(
  id integer primary key autoincrement,
  case_id text, platform text, state text, remote_id text, url text,
  title text, draft_id text, attempt integer default 0,
  published_at text, updated_at text, note text);
"""

REAL_DB = os.path.join(DATA, "ledger.db")
REAL_JSON = [os.path.join(DATA, f) for f in
             ("toutiao_drafts.json", "toutiao_published.json")]


def sha(path):
    if not os.path.isfile(path):
        return "MISSING"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fake_judge(*args, **kw):
    """两朵云假裁判：永远 published，带合法 url（record_publish 回读要 http 开头）。

    两种调用签名都要兼容：
      · plan() 里 cloud_judge(row)           → args[0] 是 row dict
      · record_publish 里 judge(aid, title)  → args[0]=aid, args[1]=title
    """
    first = args[0] if args else None
    if isinstance(first, dict):
        aid = first.get("remote_id")
        title = first.get("title", "")
        plat = first.get("platform")
    else:
        aid = first
        title = args[1] if len(args) > 1 else kw.get("title", "")
        plat = kw.get("platform")
    return {"state": "published", "url": "https://example.com/a/%s" % aid,
            "code": 200, "bytes": 1200, "title": title,
            "title_ok": True, "banner": False, "unverified": False,
            "evidence": "探针假裁判", "article_id": str(aid),
            "platform": plat, "tries": 1}


def main():
    before = {p: sha(p) for p in [REAL_DB] + REAL_JSON}

    # 1. 临时库（get_conn 首次调用自动建表）+ 四行 auditing（覆盖三条写入路径）
    conn = db.get_conn()
    conn.execute("PRAGMA foreign_keys=OFF")   # 探针只造临时行，不建 cases 父行
    rows = [
        {"platform": "aliyun", "case_id": "probe-ali", "remote_id": "1800001",
         "draft_id": "9", "title": "探针阿里云", "updated_at": "2026-12-01 10:00",
         "published_at": None, "url": "", "state": "auditing"},
        {"platform": "tencentcloud", "case_id": "probe-tc", "remote_id": "2800001",
         "draft_id": "8", "title": "探针腾讯云", "updated_at": "2026-12-02 11:00",
         "published_at": None, "url": "", "state": "auditing"},
        {"platform": "toutiao", "case_id": "probe-tt", "remote_id": "",
         "draft_id": "", "title": "探针头条标题", "updated_at": "2026-12-03 12:00",
         "published_at": None, "url": "", "state": "auditing"},
        {"platform": "bilibili2", "case_id": "probe-bili", "remote_id": "350233",
         "draft_id": "350233", "title": "探针B站标题", "updated_at": "2026-12-04 13:00",
         "published_at": None, "url": "", "state": "auditing"},
    ]
    for r in rows:
        conn.execute(
            "insert into platform_posts(case_id,platform,state,remote_id,draft_id,"
            "title,updated_at,published_at) values(?,?,?,?,?,?,?,?)",
            (r["case_id"], r["platform"], "auditing", r["remote_id"],
             r["draft_id"], r["title"], r["updated_at"], None))
    conn.commit()

    # 2. 隔离：cloud 走临时库 + 假裁判；头条 JSON 写临时目录但强制写 db
    Y.DB_PATH = _TMPDB
    Y.judge = fake_judge
    L.DATA = _TMP
    L._db_enabled = lambda: True

    # 3. 真实跑全链路
    acts = AR.plan(rows, judge=fake_judge,
                   pubs={"771111": "探针头条标题：唯一命中"},
                   bili_pubs={"53920577": "探针B站标题：唯一命中"},
                   today="2026-12-21")
    done, fail = AR.apply_actions(acts, do_write=True)
    bad = AR.verify(done)

    # 4. 平台级漂移表（从临时库重新读真实落盘值）
    #    ledger._db_sync 末尾会 close_conn()，线程本地连接已失效，重开同一个临时库
    conn = db.get_conn()
    conn.execute("PRAGMA foreign_keys=OFF")
    print("=" * 100)
    print("%-14s %-10s %-19s %-19s %-11s %-22s %s"
          % ("平台", "动作", "期望 published_at", "实际 published_at", "state",
             "remote_id(写前→写后)", "判定"))
    print("-" * 100)
    before_id = {r["case_id"]: r["remote_id"] for r in rows}
    for a in done:
        r = conn.execute(
            "select state,remote_id,published_at from platform_posts "
            "where case_id=? and platform=?", (a["case"], a["platform"])).fetchone()
        has_bad = any(b["case"] == a["case"] and b["platform"] == a["platform"] for b in bad)
        rid_change = "%s → %s" % (before_id.get(a["case"], "") or "空",
                                  r["remote_id"] if r else "NULL")
        print("%-14s %-10s %-19s %-19s %-11s %-22s %s"
              % (a["platform"], a.get("via", "?"), a["at"],
                 r["published_at"] if r else "NULL",
                 r["state"] if r else "NULL",
                 rid_change,
                 "<<< 漂移" if has_bad else "OK"))
    print("-" * 100)

    # 4b. B站 aid 替换专项：证明「按标题命中换真 id」真实发生，且 verify 能抓到没换
    bili_action = next((a for a in done if a["platform"] == "bilibili2"), None)
    if bili_action:
        draft_aid = before_id.get(bili_action["case"])          # 350233（草稿 aid）
        true_aid = bili_action["remote_id"]                     # 53920577（线上真 id，plan 命中）
        cur = conn.execute(
            "select remote_id from platform_posts where case_id=? and platform='bilibili2'",
            (bili_action["case"],)).fetchone()
        landed_id = cur["remote_id"] if cur else None
        print("\n【B站 aid 替换专项】")
        print("  草稿 aid(写前台账) : %s" % draft_aid)
        print("  公开列表标题命中   : %s（plan 据此定 remote_id）" % true_aid)
        print("  写入后 db 实际     : %s" % landed_id)
        ok_swapped = (str(draft_aid) != str(true_aid) and str(landed_id) == str(true_aid))
        print("  替换真的发生了     : %s（草稿≠真 id 且落库=真 id）" % ("是 ✅" if ok_swapped else "否 ❌"))

        # 反例：故意把线上行改回旧草稿 aid，verify 必须报 remote_id 漂移
        conn.execute("update platform_posts set remote_id=? "
                     "where case_id=? and platform='bilibili2'",
                     (draft_aid, bili_action["case"]))
        conn.commit()
        bad2 = AR.verify(done)
        caught = any(b.get("why") == "remote_id 漂移"
                     and b["platform"] == "bilibili2" for b in bad2)
        print("  反例(故意不换回 %s)：verify %s" % (draft_aid, "报 remote_id 漂移 ✅" if caught else "没抓到 ❌"))
        for b in bad2:
            if b["platform"] == "bilibili2":
                print("      got=%s want=%s" % (b.get("got"), b.get("want")))
        # 恢复真 id，保持表数据一致
        conn.execute("update platform_posts set remote_id=? "
                     "where case_id=? and platform='bilibili2'",
                     (true_aid, bili_action["case"]))
        conn.commit()
        print("-" * 100)
    if fail:
        for f in fail:
            print("写盘失败 %s/%s：%s" % (f["platform"], f["case"], f["error"]))
    if bad:
        for b in bad:
            print("回读不一致 %s/%s：%s got=%s want=%s"
                  % (b["platform"], b["case"], b["why"], b.get("got"), b.get("want")))

    # 5. 自证没碰真账
    after = {p: sha(p) for p in before}
    untouched = all(before[p] == after[p] for p in before)
    print("=" * 92)
    print("真账未变：%s（真库 + 2 个头条 JSON 前后 sha256 一致）" % ("是 ✅" if untouched else "否 ❌"))
    print("结论：%d 条写入，%d 条漂移，%d 条写盘失败"
          % (len(done), len(bad), len(fail)))
    if not untouched:
        for p in before:
            if before[p] != after[p]:
                print("  ⚠ 真文件被改：%s" % p)
    return 1 if (bad or fail or not untouched) else 0


if __name__ == "__main__":
    sys.exit(main())
