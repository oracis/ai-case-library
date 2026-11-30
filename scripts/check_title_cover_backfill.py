#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抽查公众号台账补登值是否与线上一致（#247 / #248 / #249）。

为什么要它（2026-11-30）
------------------------
#247-#249 把三批值写进台账，但写入后**没有任何现有判据会再读它们**：
  * `wechat_published.json.published_appmsgid`（12 条）—— `wechat_sync`
    认亲只用 `appmsgid`（草稿镜像），完全不读这个字段；
  * `wechat_published.json.url`（12 条）—— 全仓只有写入方，没有校验；
  * `db.platform_posts.remote_id` 真 id（12 条）—— `reconcile_verdict`
    走标题、`wechat_sync` 走 `appmsgid`，没人拿真 id 对线上；
  * `wechat_title_overrides.titles` / `cover_readback.wechat`（5 条）——
    AI 标题表被人工表盖住、`cover_verify` 对 wechat 走能力表 mode=none
    直接返回不读台账。
也就是说这些字段写错了也不会被发现。本脚本补上独立只读回读。

判据（全部拿线上已发表列表逐条比对）
------------------------------------
A. 对 #247 补真 id 的全部 12 条：
   1. `published_appmsgid` 在线上已发表列表**唯一命中**、未删除；
   2. `wechat_published.json.url` == 线上 `content_url`；
   3. `db.platform_posts.remote_id` == `published_appmsgid`。
B. 对其中 #248 补了两表的 5 条 wx- 稿，额外查：
   4. `wechat_title_overrides.titles[真case]` 与线上 title **逐字一致**；
   5. `cover_readback[真case].wechat` 的 `state=none`、`remote_id=真id`、
      `evidence` 含同一 appmsgid 与线上 URL、`source` 为补登标记。

线上来源：默认读 `tmp/wx_publist_backfill_20261130.json`（补登时现场拉的），
`--live` 现场重拉（需 9222 在线、公众号后台登录态有效）。

用法::
    python scripts/check_title_cover_backfill.py
    python scripts/check_title_cover_backfill.py --live

退出码：0 = 全部一致；1 = 有不一致；2 = 线上证据不足（无法判定）。
"""
import argparse
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

TITLE = os.path.join(ROOT, "data", "wechat_title_overrides.json")
COVER = os.path.join(ROOT, "data", "cover_readback.json")
PUB = os.path.join(ROOT, "data", "wechat_published.json")
DB = os.path.join(ROOT, "data", "ledger.db")
CACHE = os.path.join(ROOT, "tmp", "wx_publist_backfill_20261130.json")
EXPECTED_SOURCE = "case-id-backfill-20261130"

# #247 补真 appmsgid 的全部 12 条（wechat_published.json 的 key）
PUB_IDS = (
    "macwall", "nutria-9e3eaa", "pet-plus-us", "podawaa",
    "white-glove-content", "voklit", "wx-100000212", "wx-100000204",
    "wx-wpconvert-clean", "wx-100000530", "ext-ep-005-supertux",
    "wx-100000267",
)
# #248 补了两表的 5 条：真 case → wx- 假 id（台账 key）
PAIRS = {
    "uplinked-b-v": "wx-100000267",
    "startclaw": "wx-100000212",
    "meerkats-ai": "wx-100000204",
    "wpconvert-ai-convert-ai-sites-to-wordpress": "wx-wpconvert-clean",
    "coral": "wx-100000530",
}
WX_TO_CASE = {wx: real for real, wx in PAIRS.items()}


def live_pull():
    """现场拉已发表列表（去代理，走 9222 登录态）。"""
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY",
              "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)
    os.environ["no_proxy"] = "127.0.0.1,localhost"
    import wechat_publish as wp
    import wechat_sync as ws
    cdp = wp.CDP(wp.CDP_PORT)
    _tid, tok = wp._connect_mp(cdp)
    remote, ok = ws.fetch_published_remote(cdp, tok)
    if not ok:
        raise RuntimeError("现场拉取已发表列表失败")
    return remote


def load_db_remote_ids():
    """只读查 db 的公众号 remote_id。只读 URI，绝不写盘。"""
    if not os.path.isfile(DB):
        return {}
    uri = "file:%s?mode=ro" % DB.replace("\\", "/")
    conn = sqlite3.connect(uri, uri=True)
    try:
        rows = conn.execute(
            "select case_id, remote_id from platform_posts "
            "where platform='wechat'").fetchall()
    finally:
        conn.close()
    return {str(r[0]): str(r[1] or "") for r in rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="现场重拉已发表列表（缺省读缓存）")
    args = ap.parse_args()

    titles = atomicio.read_json(TITLE, {}).get("titles", {})
    cover = atomicio.read_json(COVER, {})
    pub = atomicio.read_json(PUB, {})
    db_ids = load_db_remote_ids()
    remote = live_pull() if args.live else atomicio.read_json(CACHE, [])

    byid = {}
    for x in remote or []:
        if isinstance(x, dict) and x.get("appmsg_id"):
            byid.setdefault(str(x["appmsg_id"]), []).append(x)

    try:
        src_label = os.path.relpath(CACHE, ROOT)
    except ValueError:                      # 跨盘符（测试临时目录），退化为绝对路径
        src_label = CACHE
    print("线上来源: %s（%d 条）" %
          ("现场拉取" if args.live else src_label, len(remote or [])))
    print("%-36s %-6s %-6s %-6s %-6s %-6s %s" %
          ("case", "id命中", "url", "db真id", "标题", "封面", "appmsgid"))
    print("-" * 92)

    problems, no_evidence = [], []
    for cid in PUB_IDS:
        j = pub.get(cid) or {}
        aid = str(j.get("published_appmsgid") or "")
        hits = byid.get(aid, [])
        if not aid or len(hits) == 0:
            # 线上列表是全量（70 条），台账 id 查无此篇 ⇒ 明确的不一致，
            # 不是「证据不足」。写错 id 是最该被抓出的错误。
            problems.append((cid, "线上未命中",
                             "台账 published_appmsgid=%r" % aid, "线上无此 id"))
            print("%-36s %-6s %-6s %-6s %-6s %-6s %s" %
                  (cid[:36], "FAIL", "?", "?", "?", "?", aid or "(无)"))
            continue
        if len(hits) > 1:
            # 同一 id 命中多篇 = 线上数据本身有歧义，无法判定归属
            no_evidence.append((cid, "appmsgid=%s 线上命中 %d 条（需唯一）" %
                                (aid, len(hits))))
            print("%-36s %-6s %-6s %-6s %-6s %-6s %s" %
                  (cid[:36], "?", "?", "?", "?", "?", aid))
            continue
        hit = hits[0]
        online_title = str(hit.get("title") or "").strip()
        online_url = str(hit.get("content_url") or "").strip()

        # A. 三个通用字段
        id_hit_ok = True
        if hit.get("is_deleted"):
            problems.append((cid, "线上已删除", aid, ""))
            id_hit_ok = False
        local_url = str(j.get("url") or "").strip()
        url_ok = bool(local_url) and local_url == online_url
        if not url_ok:
            problems.append((cid, "url 不一致", "本地=%r" % local_url,
                             "线上=%r" % online_url))
        db_ok = db_ids.get(cid) == aid
        if not db_ok:
            problems.append((cid, "db remote_id 不一致",
                             "db=%r" % db_ids.get(cid), "应为 %s" % aid))

        # B. 5 条 wx- 稿的标题 / 封面补登
        real = WX_TO_CASE.get(cid)
        title_ok = cov_ok = None
        if real:
            local_title = str(titles.get(real) or "").strip()
            title_ok = bool(local_title) and local_title == online_title
            if not title_ok:
                problems.append((real, "标题不一致", "本地=%r" % local_title,
                                 "线上=%r" % online_title))

            rec = (cover.get(real) or {}).get("wechat") or {}
            cov_errs = []
            if rec.get("state") != "none":
                cov_errs.append("state=%r（应为 none）" % rec.get("state"))
            if str(rec.get("remote_id") or "") != aid:
                cov_errs.append("remote_id=%r（应为 %s）" %
                                (rec.get("remote_id"), aid))
            if rec.get("source") != EXPECTED_SOURCE:
                cov_errs.append("source=%r" % rec.get("source"))
            ev = str(rec.get("evidence") or "")
            if aid not in ev:
                cov_errs.append("evidence 缺 appmsgid")
            if online_url and online_url not in ev:
                cov_errs.append("evidence 缺线上 URL")
            if cov_errs:
                problems.append((real, "封面不符", "; ".join(cov_errs), ""))
            cov_ok = not cov_errs

        print("%-36s %-6s %-6s %-6s %-6s %-6s %s" %
              (cid[:36], "OK" if id_hit_ok else "FAIL",
               "OK" if url_ok else "FAIL", "OK" if db_ok else "FAIL",
               "-" if title_ok is None else ("OK" if title_ok else "FAIL"),
               "-" if cov_ok is None else ("OK" if cov_ok else "FAIL"), aid))

    print("-" * 92)
    if no_evidence:
        print("⚠ 线上证据不足（无法判定）%d 条:" % len(no_evidence))
        for cid, why in no_evidence:
            print("  %-46s %s" % (cid, why))
    if problems:
        print("✗ 不一致 %d 项:" % len(problems))
        for cid, kind, a, b in problems:
            print("  %-46s %s %s %s" % (cid, kind, a, b))
        return 1
    if no_evidence:
        return 2
    print("✓ 全部 %d 条：id 命中 / url / db 真 id 一致；其中 %d 条标题+封面补登一致" %
          (len(PUB_IDS), len(PAIRS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
