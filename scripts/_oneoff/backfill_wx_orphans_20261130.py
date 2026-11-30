#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补登 4 条公众号线上孤儿到主台账（默认干跑）。

背景（CHANGELOG #251）
----------------------
`wechat_sync.match_remote` 只认 `data/wechat_published.json` 这条主台账。
现场 70 条已发表里有 4 条只存在于 `data/wechat_standalone.json`，主台账、
db、manifest 都没有 ⇒ 一直报 PUB_ORPHAN。本脚本把这 4 条按现场证据补进去。

严格判据（任一不满足整体 refuse，不猜、不写）：
  1. 现场 9222 拉公众号已发表列表成功；
  2. 每条按 appmsg_id 唯一命中，线上 title 与 content_url 与预期逐字一致；
     `is_deleted` 必须为 false；
  3. `wechat_standalone.json` 有对应旁证（标题 + 草稿/真 id）；
  4. 主台账 / db / manifest 中要么没有该 key 的 wechat 行，要么已与预期
     完全一致（幂等）；冲突则 refuse。

写盘口径（照 #245/#247/#250 的既定规矩）：
  · wechat_published.json：indent=2 + CRLF + 无尾换行（原格式）；
  · publish_manifest.json：走 multiplatform.state 的统一格式（LF + 尾换行）；
  · db.platform_posts：只 INSERT 新行，`note` 留空（审计说明只写平台 JSON）；
  · wechat_standalone.json：只把 ep-004-quake 从 draft 改正为 published。

用法::
    python scripts/_oneoff/backfill_wx_orphans_20261130.py          # 干跑
    python scripts/_oneoff/backfill_wx_orphans_20261130.py --apply  # 备份后写盘
"""
import argparse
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
STANDALONE = os.path.join(ROOT, "data", "wechat_standalone.json")
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")
DB = os.path.join(ROOT, "data", "ledger.db")
TMP = os.path.join(ROOT, "tmp")

# title / url / appmsg_id 全部来自 2026-11-30 13:5x 现场已发表列表；
# draft_id / published_at / file 来自 wechat_standalone.json 的历史旁证。
ROWS = [
    {
        "key": "upvoty",
        "appmsg_id": "2247485022",
        "title": "用户反馈投票板把散落的反馈变成可执行的优先级，Upvoty",
        "url": "https://mp.weixin.qq.com/s/ayeyx1Qra5MAuC6RiJoBgw",
        "draft_id": "100001373",
        "published_at": "2026-11-06 13:52",
        "publish_type": 101,
        "file": "upvoty.html",
        "standalone_id_field": "draft_appmsgid",
        "standalone_id": "100001373",
    },
    {
        "key": "ep-004-quake",
        "appmsg_id": "2247484937",
        "title": "游戏厅：Quake",
        "url": "https://mp.weixin.qq.com/s/HFlha-HnOECaNfS9qYjndQ",
        "draft_id": "100001208",
        "published_at": "2026-10-31 20:44",
        "publish_type": 1,
        "file": "article.html",
        "standalone_id_field": "appmsgid",
        "standalone_id": "100001208",
    },
    {
        "key": "ep-002-2048",
        "appmsg_id": "2247484935",
        "title": "游戏厅：2048",
        "url": "https://mp.weixin.qq.com/s/pzsl1Ly97gtBEFi8FCPwkw",
        "draft_id": "100001186",
        "published_at": "2026-10-31 23:00",
        "publish_type": 1,
        "file": "article.html",
        "standalone_id_field": "published_appmsgid",
        "standalone_id": "2247484935",
    },
    {
        "key": "ep-001-super-mario-bros",
        "appmsg_id": "2247484934",
        "title": "游戏厅：Super Mario Bros",
        "url": "https://mp.weixin.qq.com/s/5Uaek_jjxRtbFm2ux9kKlg",
        "draft_id": "100001164",
        "published_at": "2026-10-31 22:52",
        "publish_type": 1,
        "file": "article.html",
        "standalone_id_field": "published_appmsgid",
        "standalone_id": "2247484934",
    },
]


def live_published():
    """现场拉已发表列表（去代理，走 9222 登录态）。只读。"""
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


def db_rows():
    if not os.path.isfile(DB):
        return {}
    uri = "file:%s?mode=ro" % DB.replace("\\", "/")
    conn = sqlite3.connect(uri, uri=True)
    try:
        out = {}
        for r in conn.execute(
                "select case_id, state, remote_id, draft_id, url, title, "
                "published_at from platform_posts where platform='wechat'"):
            out[r[0]] = r[1:]
        return out
    finally:
        conn.close()


def verify(remote, pub, standalone, manifest, drows):
    """返回 (todo, errors)。todo 为需要写入的行；已一致的行跳过。"""
    todo, errors = [], []
    byid = {}
    for r in remote or []:
        pid = str(r.get("appmsg_id") or "")
        byid.setdefault(pid, []).append(r)

    for row in ROWS:
        key, pid = row["key"], row["appmsg_id"]
        hits = byid.get(pid, [])
        if len(hits) != 1:
            errors.append("%s: 线上 appmsg_id=%s 命中 %d 条（须唯一）"
                          % (key, pid, len(hits)))
            continue
        hit = hits[0]
        if hit.get("title") != row["title"]:
            errors.append("%s: 线上标题 %r != 预期 %r"
                          % (key, hit.get("title"), row["title"]))
        if hit.get("content_url") != row["url"]:
            errors.append("%s: 线上 URL %r != 预期 %r"
                          % (key, hit.get("content_url"), row["url"]))
        if hit.get("is_deleted") is not False:
            errors.append("%s: 线上 is_deleted=%r（须为 false）"
                          % (key, hit.get("is_deleted")))

        sa = standalone.get(key) or {}
        if sa.get("title") != row["title"]:
            errors.append("%s: standalone 标题 %r != 线上 %r"
                          % (key, sa.get("title"), row["title"]))
        if str(sa.get(row["standalone_id_field"]) or "") != row["standalone_id"]:
            errors.append("%s: standalone %s=%r != 预期 %s"
                          % (key, row["standalone_id_field"],
                             sa.get(row["standalone_id_field"]),
                             row["standalone_id"]))

        existing = []
        got = pub.get(key)
        if got:
            existing.append("wechat_published")
            if (str(got.get("published_appmsgid") or "") != pid
                    or got.get("title") != row["title"]):
                errors.append("%s: wechat_published 已有同 key 但值冲突" % key)
        mw = (manifest.get(key) or {}).get("wechat")
        if mw:
            existing.append("manifest")
            if str(mw.get("remote_id") or "") != pid:
                errors.append("%s: manifest 已有同 key 但 remote_id 冲突" % key)
        dr = drows.get(key)
        if dr:
            existing.append("db")
            if str(dr[1] or "") != pid:
                errors.append("%s: db 已有同 key 但 remote_id 冲突" % key)

        if not existing:
            todo.append(row)
        else:
            print("  [skip] %s 已存在于 %s" % (key, " + ".join(existing)))
    return todo, errors


def backup(stamp):
    os.makedirs(TMP, exist_ok=True)
    for p in (PUB_JSON, STANDALONE, MANIFEST, DB):
        bak = os.path.join(TMP, "%s.bak-%s" % (os.path.basename(p), stamp))
        shutil.copy2(p, bak)
        print("  [backup] %s" % bak)


def apply_changes(todo, verified_at):
    if not todo:
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup(stamp)

    # 1) 平台台账（CRLF + 无尾换行，保持原格式）
    pub = atomicio.read_json(PUB_JSON, {})
    for row in todo:
        pub[row["key"]] = {
            "title": row["title"],
            "published_at": row["published_at"],
            "status": "published",
            "appmsgid": row["draft_id"],
            "published_appmsgid": row["appmsg_id"],
            "file": row["file"],
            "publish_type": row["publish_type"],
            "url": row["url"],
            "sent_via": "reconcile",
            "send_reason": "线上已发表但主台账漏登，按 appmsg_id 唯一命中补账",
            "note": "11-30 补账：线上已发表列表命中 + 公开页 URL 一致"
                    "（真 id=%s，草稿镜像=%s）"
                    % (row["appmsg_id"], row["draft_id"]),
            "verified_at": verified_at,
        }
    atomicio.write_json(PUB_JSON, pub, indent=2, sort_keys=False,
                        newline="\r\n", trailing_newline=False)

    # 2) db：只 INSERT，note 留空（审计说明不进 db.note，避免投影成 error）
    conn = sqlite3.connect(DB)
    try:
        for row in todo:
            conn.execute(
                "insert into platform_posts "
                "(case_id, platform, state, remote_id, url, title, draft_id, "
                " attempt, published_at, updated_at, note) "
                "values (?, 'wechat', 'published', ?, ?, ?, ?, 0, ?, ?, '')",
                (row["key"], row["appmsg_id"], row["url"], row["title"],
                 row["draft_id"], row["published_at"], row["published_at"]))
        conn.commit()
    finally:
        conn.close()

    # 3) manifest：统一格式写盘，只加 4 个 wechat 节点
    mf = state.load_manifest_json(MANIFEST)
    for row in todo:
        mf.setdefault(row["key"], {})["wechat"] = {
            "at": row["published_at"],
            "attempt": 0,
            "draft_id": row["draft_id"],
            "published_at": row["published_at"],
            "remote_id": row["appmsg_id"],
            "state": "published",
            "title": row["title"],
            "url": row["url"],
        }
    state.save_manifest_obj(mf, MANIFEST)

    # 4) standalone：只修 Quake 的状态谎言（线上已发表，表里还挂 draft）
    sa = atomicio.read_json(STANDALONE, {})
    quake = next((r for r in todo if r["key"] == "ep-004-quake"), None)
    if quake:
        rec = sa.get("ep-004-quake") or {}
        rec["status"] = "published"
        rec["published_appmsgid"] = quake["appmsg_id"]
        rec["url"] = quake["url"]
        rec["publish_type"] = quake["publish_type"]
        rec["sent_via"] = "reconcile"
        rec["note"] = "11-30 补账：线上已发表列表命中 2247484937，原 status=draft 是历史残留"
        sa["ep-004-quake"] = rec
        atomicio.write_json(STANDALONE, sa, indent=2, sort_keys=False,
                            newline="\r\n", trailing_newline=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="备份后真正写盘")
    args = ap.parse_args()

    remote = live_published()
    pub = atomicio.read_json(PUB_JSON, {})
    standalone = atomicio.read_json(STANDALONE, {})
    manifest = state.load_manifest_json(MANIFEST)
    drows = db_rows()
    print("现场已发表 %d 条，主台账 %d 条" % (len(remote), len(pub)))

    todo, errors = verify(remote, pub, standalone, manifest, drows)
    for row in todo:
        print("  [todo] %s | %s | %s" % (row["key"], row["appmsg_id"], row["title"]))
    if errors:
        print("\n✗ 证据不足，整体 refuse：")
        for e in errors:
            print("  - " + e)
        raise SystemExit(2)
    if not todo:
        print("\n✓ 4 条均已补登，0 变更。")
        return

    if not args.apply:
        print("\n干跑：需补 %d 条。确认后加 --apply。" % len(todo))
        return

    verified_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    apply_changes(todo, verified_at)
    print("\n✓ 已补登 %d 条：%s" % (len(todo), "、".join(r["key"] for r in todo)))


if __name__ == "__main__":
    main()
