#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""知乎草稿台账：把与 db / 线上不一致的 status 纠回真值（2 行）。

## 为什么会有这两行

`zhihu_ledger_sync.py` 从 2026-11-05 起 `_write()` 只写 SQLite（"db 是唯一事实源、
JSON 快照不再更新"），读侧 `_read()` 又「db 非空字段覆盖 JSON」——于是**内存里
的视图是对的，磁盘上的 `zhihu_drafts.json` 却停在旧状态**。凡是「同步之后再没
人写过这篇」的行，JSON 里就一直留着旧 status：

| case | JSON status | db state | 真相 |
|---|---|---|---|
| `ep-001-super-mario-bros` | draft | deleted | 文章 404，早已删（旧 case 改名 `ext-ep-001-*` 的遗留） |
| `ext-ep-002-2048` | draft | published | 11-25 07:27 已发表 |

影响面：`zhihu_retitle_drafts.py` 直接读这个文件（不吃 db 投影），
`publish_slot` 的 fallback 也读它。一行挂着 `draft` 的幽灵稿会让人以为
「草稿箱里还有一篇」，实际箱子只有 6 篇、和 db 一致。

## 判据（不猜：每条都要有独立证据）

* `draft → published`：**线上已发表列表里有这个 article_id**（现场拉，不看 db
  自证），且 db 也记 published；`published_ts` 取线上时点。
* `draft → deleted`：`VERIFIED_GONE` 白名单里有它 —— 2026-11-30 匿名访客视角
  实测 `GET /api/v4/articles/<id>` 返回 404 / `code=4041 ResourceNotFoundException`，
  且该 id 不在线上已发表列表里。

不满足一律 `refuse`，只报告不改。

## 口径

只改 **status / published_ts / verified_at / note** 四个字段，`article_id`、`title`、
`url`、`ts` 一律不动（`ts` 是建稿/更新时点，不是本次修复时点）。
文件按磁盘现状（LF / indent=2 / 无尾换行）原子写，不整本重排。

用法：

    python scripts/_oneoff/fix_zhihu_ledger_status_20261130.py          # 干跑
    python scripts/_oneoff/fix_zhihu_ledger_status_20261130.py --apply
"""
from __future__ import print_function

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio                                                     # noqa: E402
import ledger as L                                                  # noqa: E402

DATA = os.path.join(ROOT, "data")
TMP = os.path.join(ROOT, "tmp")
DRAFTS = os.path.join(DATA, "zhihu_drafts.json")
DB = os.path.join(DATA, "ledger.db")

# 2026-11-30 匿名访客视角实测（只带 d_c0、不带登录态）：
#   GET https://www.zhihu.com/api/v4/articles/2099555668348949274 -> 404
#   {"error":{"code":4041,"name":"ResourceNotFoundException",
#             "message":"你似乎来到了没有知识存在的荒原"}}
# 且该 id 不在本号线上已发表列表里 ⇒ 这篇文章已经不存在（不是「没发」）。
VERIFIED_GONE = {
    "ep-001-super-mario-bros": "2099555668348949274",
}


def load_remote_published():
    """现场拉线上已发表列表 -> {article_id: published_ts}。失败抛 SystemExit。"""
    import zhihu_creator as ZC
    st, me = ZC.call_json("GET", "/api/v4/me")
    if st != 200:
        raise SystemExit("读不出账号信息（cookie 可能过期）：%s" % (me,))
    token = me.get("url_token")
    out = {}
    for page in range(5):
        path = ("/api/v4/members/%s/articles?limit=50&offset=%d&sort_by=created"
                % (token, page * 50))
        st, d = ZC.call_json("GET", path)
        if st != 200:
            raise SystemExit("读已发表失败（offset=%d）：%s" % (page * 50, d))
        items = d.get("data") or []
        for it in items:
            ts = it.get("created") or it.get("updated")
            out[str(it.get("id"))] = (time.strftime("%Y-%m-%d %H:%M:%S",
                                                    time.localtime(int(ts)))
                                      if isinstance(ts, int) else str(ts or ""))
        if len(items) < 50:
            break
    return out


def db_states():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        return {r["case_id"]: dict(r) for r in conn.execute(
            "select case_id,state,remote_id,published_at,updated_at,note "
            "from platform_posts where platform='zhihu'")}
    finally:
        conn.close()


def plan(drafts, dbs, remote):
    """返回 [(cid, old_status, new_status, published_ts, note)] 与 refuse。

    ⚠ 只修 **status 与 db 状态不一致** 的行。`published` 行缺 `published_ts`
      那种「补时点」属于 `zhihu_ledger_sync.py --apply` 的活，不在本次范围
      （混进来会把 14 行无关 diff 带进来，掩盖真正的两处状态谎言）。
    """
    fixes, refuse = [], []
    for cid, rec in drafts.items():
        if not isinstance(rec, dict):
            continue
        cur = rec.get("status") or ""
        row = dbs.get(cid)
        if not row:
            refuse.append((cid, "db 没有该 case 的 zhihu 行，不认"))
            continue
        state = str(row.get("state") or "")
        aid = str(rec.get("article_id") or "")

        if state == "published":
            if cur == "published":
                continue                      # 状态已对，只差时点的交给 sync 工具
            if aid not in remote:
                refuse.append((cid, "db 记 published 但线上列表没有该 id"))
                continue
            if row.get("remote_id") and str(row["remote_id"]) != aid:
                refuse.append((cid, "db remote_id=%s 与台账 %s 不同"
                               % (row["remote_id"], aid)))
                continue
            fixes.append((cid, cur, "published", remote.get(aid) or row.get("published_at") or "",
                          "11-30 对账：线上已发表列表命中该 article_id，"
                          "台账 status 由 %r 纠为 published" % cur))
            continue

        if state == "deleted":
            if cur == "deleted":
                continue
            if VERIFIED_GONE.get(cid) != aid:
                refuse.append((cid, "db 记 deleted 但没有 404 实测记录"))
                continue
            if aid in remote:
                refuse.append((cid, "台账说已删、线上却在已发表列表里"))
                continue
            fixes.append((cid, cur, "deleted", "",
                          "11-30 核验：匿名访客视角 GET /api/v4/articles/%s "
                          "返回 404（code=4041），且不在线上已发表列表 ⇒ 文章已不存在；"
                          "status 由 %r 纠为 deleted（db 自 11-25 起即为 deleted）"
                          % (aid, cur)))
            continue

        if cur == state:
            continue
        refuse.append((cid, "db state=%s 与台账 status=%r 都不在可自动判定范围"
                       % (state, cur)))
    return fixes, refuse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    _raw, drafts, nl, indent = L._read_file(DRAFTS)
    if not isinstance(drafts, dict):
        print("✗ %s 读不出 dict" % DRAFTS)
        return 2
    dbs = db_states()
    remote = load_remote_published()
    print("台账 %d 条 / db %d 条 / 线上已发表 %d 篇"
          % (len(drafts), len(dbs), len(remote)))

    fixes, refuse = plan(drafts, dbs, remote)
    print("\n待修 %d 条 / 不认 %d 条" % (len(fixes), len(refuse)))
    for cid, old, new, pts, note in fixes:
        print("  %-30s %s → %-9s %s" % (cid[:30], old, new, pts))
    for cid, why in refuse:
        print("  %-30s 跳过：%s" % (cid[:30], why))
    if not fixes:
        print("没有需要修的")
        return 0

    if not a.apply:
        print("\n[干跑] 加 --apply 才写盘")
        return 0

    os.makedirs(TMP, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = os.path.join(TMP, "zhihu_drafts_%s.json" % stamp)
    shutil.copy2(DRAFTS, bak)
    print("\n备份 %s" % os.path.basename(bak))

    now = time.strftime("%Y-%m-%d %H:%M")
    for cid, old, new, pts, note in fixes:
        rec = drafts[cid]
        rec["status"] = new
        if pts:
            rec["published_ts"] = pts
        rec["verified_at"] = now
        rec["note"] = ((rec.get("note") or "") + "｜" + note).lstrip("｜")
    text = json.dumps(drafts, ensure_ascii=False, indent=indent).replace("\n", nl)
    atomicio.write_text(DRAFTS, text, newline="")

    # 写后回读
    after = json.loads(open(DRAFTS, encoding="utf-8").read())
    bad = [(cid, after[cid].get("status")) for cid, _o, new, _p, _n in fixes
           if after[cid].get("status") != new]
    print("回读：%s" % ("全部对上 %d 条" % len(fixes) if not bad else "失败 %s" % bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
