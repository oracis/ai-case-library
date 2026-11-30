#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量把公众号主台账缺的 url 补进三表（默认干跑）。

背景
----
全量核对发现 54 篇线上已发表文章在 `wechat_published.json` 老行里没有 `url`
字段（db / manifest 同样缺）。清单 `tmp/wx_missing_url_20261130.tsv` 逐条给了
case_id / appmsg_id / 线上真实 content_url。本脚本按清单顺序取前 N 个（默认
10），逐条现场核对后补三表。

严格判据（任一不满足整体 refuse，不猜、不写）：
  1. 现场 9222 拉已发表列表成功；
  2. 每个 case 的 appmsg_id 线上唯一命中、content_url 与清单逐字一致、
     is_deleted=false；
  3. 主台账 JSON 行存在且 status=published，appmsgid / published_appmsgid
     有一个等于清单 appmsg_id；
  4. 三表（JSON / db / manifest）当前 url 要么为空，要么已等于清单 url；
     非空且不等 ⇒ refuse，绝不覆盖既有值；
  5. manifest 的 (cid, wechat) 节点存在。

写盘口径（红线）：
  · wechat_published.json：indent=2 + CRLF + 无尾换行，走 atomicio；
  · db.platform_posts：只 UPDATE url 列（一条 SQL），不碰其他字段；
  · publish_manifest.json：state.patch_manifest_one 单条 patch，不整本重刷；
  · 三表写前各自备份到 tmp/。

用法::
    python scripts/_oneoff/backfill_batch_url_20261130.py              # 干跑前10
    python scripts/_oneoff/backfill_batch_url_20261130.py --apply      # 备份后写盘
    python scripts/_oneoff/backfill_batch_url_20261130.py --limit 20   # 指定条数
"""
import argparse
import csv
import datetime
import json
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402
import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402
from multiplatform import state  # noqa: E402

PUB_JSON = os.path.join(ROOT, "data", "wechat_published.json")
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")
LEDGER = os.path.join(ROOT, "data", "ledger.db")
TSV = os.path.join(ROOT, "tmp", "wx_missing_url_20261130.tsv")
TMP = os.path.join(ROOT, "tmp")


def load_rows(limit):
    """从清单取前 limit 个 (cid, pid, url)，跳过表头与空行。"""
    with open(TSV, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter="\t"))[1:]
    out = []
    for r in rows:
        if not r or not r[0]:
            continue
        out.append((r[0], r[3], r[4]))
        if len(out) >= limit:
            break
    return out


def live_published():
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY",
              "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)
    os.environ["no_proxy"] = "127.0.0.1,localhost"
    cdp = wp.CDP(wp.CDP_PORT)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise RuntimeError("拿不到公众号后台 token：确认 9222 profile 已登录")
    remote, ok = ws.fetch_published_remote(cdp, tok)
    if not ok:
        raise RuntimeError("现场拉已发表列表失败，禁止往下判")
    return remote


def load_db_urls(cids):
    """只读这些 case 的 (remote_id, url)；不存在返回空 dict。"""
    if not cids:
        return {}
    c = sqlite3.connect("file:%s?mode=ro" % LEDGER.replace("\\", "/"), uri=True)
    try:
        marks = ",".join("?" for _ in cids)
        sql = ("select case_id, remote_id, url from platform_posts "
               "where platform='wechat' and case_id in (%s)" % marks)
        return {r[0]: (r[1], r[2]) for r in c.execute(sql, tuple(cids))}
    finally:
        c.close()


def check(remote, rows, pub, mf, dburls):
    """返回 (plan, errors)。plan: [(cid, pid, url, need_json, need_db, need_mf)]。"""
    errors = []
    byid = {}
    for r in remote or []:
        byid.setdefault(str(r.get("appmsg_id") or ""), []).append(r)

    plan = []
    for cid, pid, url in rows:
        hits = byid.get(pid, [])
        if len(hits) != 1:
            errors.append("%s: 线上 %s 命中 %d 条（须唯一）" % (cid, pid, len(hits)))
            continue
        hit = hits[0]
        if (hit.get("content_url") or "") != url:
            errors.append("%s: 线上 content_url=%r != 清单 %r"
                          % (cid, hit.get("content_url"), url))
        if hit.get("is_deleted") is not False:
            errors.append("%s: is_deleted=%r（须 false）" % (cid, hit.get("is_deleted")))

        rec = pub.get(cid) or {}
        if not rec:
            errors.append("%s: 主台账无此行" % cid)
            continue
        if rec.get("status") != "published":
            errors.append("%s: status=%r（须 published）" % (cid, rec.get("status")))
        ids = {str(rec.get("appmsgid") or ""), str(rec.get("published_appmsgid") or "")}
        if pid not in ids:
            errors.append("%s: 台账 id %r 不含 %s" % (cid, ids, pid))

        node = ((mf.get(cid) or {}).get("wechat") or {})
        if not node:
            errors.append("%s: manifest 无 wechat 节点" % cid)

        jurl = rec.get("url")
        drow = dburls.get(cid) or (None, None)
        durl = drow[1]
        murl = node.get("url")
        for label, got in (("JSON", jurl), ("db", durl), ("manifest", murl)):
            if got and got != url:
                errors.append("%s: %s.url=%r != 清单 %r（拒覆盖）"
                              % (cid, label, got, url))

        plan.append((cid, pid, url, not bool(jurl), not bool(durl), not bool(murl)))
    return plan, errors


def backup(stamp):
    os.makedirs(TMP, exist_ok=True)
    paths = []
    for p in (PUB_JSON, MANIFEST):
        bak = os.path.join(TMP, "%s.bak-%s" % (os.path.basename(p), stamp))
        shutil.copy2(p, bak)
        paths.append(bak)
    dbbak = os.path.join(TMP, "ledger.db.bak-%s" % stamp)
    src = sqlite3.connect(LEDGER)
    dst = sqlite3.connect(dbbak)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    paths.append(dbbak)
    for p in paths:
        print("  [backup] %s" % p)
    return paths


def apply_changes(plan):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup(stamp)

    # 1) JSON 主台账（超集）：只补 url，走 atomicio 原格式
    pub = atomicio.read_json(PUB_JSON, {})
    for cid, pid, url, nj, nd, nm in plan:
        if nj:
            pub[cid]["url"] = url
    atomicio.write_json(PUB_JSON, pub, indent=2, sort_keys=False,
                        newline="\r\n", trailing_newline=False)

    # 2) db：一条 UPDATE 只写 url，不碰其他字段
    conn = sqlite3.connect(LEDGER)
    try:
        for cid, pid, url, nj, nd, nm in plan:
            if not nd:
                continue
            cur = conn.execute(
                "update platform_posts set url=? "
                "where platform='wechat' and case_id=? and (url is null or url='')",
                (url, cid))
            if cur.rowcount != 1:
                raise RuntimeError("db 更新 %s 影响 %d 行（预期 1）" % (cid, cur.rowcount))
        conn.commit()
    finally:
        conn.close()

    # 3) manifest：单条 patch，不整本重刷
    for cid, pid, url, nj, nd, nm in plan:
        if nm:
            state.patch_manifest_one(cid, "wechat", {"url": url}, path=MANIFEST)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="备份后真正写盘")
    ap.add_argument("--limit", type=int, default=10, help="从清单取前 N 条（默认 10）")
    args = ap.parse_args()

    rows = load_rows(args.limit)
    if not rows:
        raise SystemExit("清单为空，无事可做")
    remote = live_published()
    pub = atomicio.read_json(PUB_JSON, {})
    mf = state.load_manifest_json(MANIFEST)
    dburls = load_db_urls([r[0] for r in rows])
    plan, errors = check(remote, rows, pub, mf, dburls)

    print("现场已发表 %d 条；清单前 %d 个 case：" % (len(remote), len(rows)))
    for cid, pid, url, nj, nd, nm in plan:
        need = "+".join(x for x, flag in (("JSON", nj), ("db", nd), ("mf", nm)) if flag) or "已全"
        print("  %-22s %s | %s" % (cid, pid, need))
    if errors:
        print("\n✗ 证据不足，整体 refuse：")
        for e in errors:
            print("  - " + e)
        raise SystemExit(2)

    total = sum(1 for _, _, _, nj, nd, nm in plan if nj or nd or nm)
    if total == 0:
        print("\n✓ 三表 url 均已是预期值，0 变更。")
        return
    if not args.apply:
        print("\n干跑：需补 %d 项。确认后加 --apply。" % total)
        return

    apply_changes(plan)
    print("\n✓ 已补 %d 项（%d 个 case）" % (total, len(plan)))


if __name__ == "__main__":
    main()
