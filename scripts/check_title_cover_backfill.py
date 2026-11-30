#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抽查 wechat_title_overrides / cover_readback 的补登值是否与线上一致。

为什么要有它（2026-11-30，接 #248）
----------------------------------
补登脚本 `_oneoff/backfill_title_cover_20261130.py` 的值取自线上已发表列表，
但补进去之后**没有任何判据会再读它**：`ai_title_overrides()` 只是把 AI 表当
兜底（人工表已覆盖 5 个 case），`cover_verify.verify('wechat')` 走能力表
`mode=none` 直接返回、不读台账。也就是说这两批补登写错也不会被发现。
本脚本补上这个独立只读回读：拿线上真值逐条比对两表。

判据
----
1. 标题：`wechat_title_overrides.titles[case]` 与线上已发表列表按
   `published_appmsgid` 唯一命中的 title **逐字一致**。
2. 封面：`cover_readback[case].wechat` 同时满足
   * `state == 'none'`（公众号不上封面，绝不许写成 `ok` 假绿）
   * `remote_id == published_appmsgid`（证据钉在同一篇上）
   * `evidence` 含同一个 appmsgid 与线上 `content_url`
   * `source == 'case-id-backfill-20261130'`（确认是这批补登）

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
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

TITLE = os.path.join(ROOT, "data", "wechat_title_overrides.json")
COVER = os.path.join(ROOT, "data", "cover_readback.json")
PUB = os.path.join(ROOT, "data", "wechat_published.json")
CACHE = os.path.join(ROOT, "tmp", "wx_publist_backfill_20261130.json")
EXPECTED_SOURCE = "case-id-backfill-20261130"

# 真 case → wx- 假 id（承接 #247 / 09b4202 / #248 的认回结论）
PAIRS = {
    "uplinked-b-v": "wx-100000267",
    "startclaw": "wx-100000212",
    "meerkats-ai": "wx-100000204",
    "wpconvert-ai-convert-ai-sites-to-wordpress": "wx-wpconvert-clean",
    "coral": "wx-100000530",
}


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="现场重拉已发表列表（缺省读缓存）")
    args = ap.parse_args()

    titles = atomicio.read_json(TITLE, {}).get("titles", {})
    cover = atomicio.read_json(COVER, {})
    pub = atomicio.read_json(PUB, {})
    remote = live_pull() if args.live else atomicio.read_json(CACHE, [])

    byid = {}
    for x in remote or []:
        if isinstance(x, dict) and x.get("appmsg_id"):
            byid.setdefault(str(x["appmsg_id"]), []).append(x)

    try:
        src_label = os.path.relpath(CACHE, ROOT)
    except ValueError:                      # 跨盘符（如测试用的临时目录），退化为绝对路径
        src_label = CACHE
    print("线上来源: %s（%d 条）" %
          ("现场拉取" if args.live else src_label, len(remote or [])))
    print("%-48s %-8s %-8s %s" % ("case", "标题", "封面", "线上 appmsgid"))
    print("-" * 82)

    problems, no_evidence = [], []
    for case, wx in PAIRS.items():
        aid = str((pub.get(wx) or {}).get("published_appmsgid") or "")
        hits = byid.get(aid, [])
        if not aid or len(hits) != 1:
            no_evidence.append((case, "appmsgid=%s 线上命中 %d 条" % (aid, len(hits))))
            print("%-48s %-8s %-8s %s" % (case, "?", "?", aid or "(无)"))
            continue
        hit = hits[0]
        online_title = str(hit.get("title") or "").strip()
        url = str(hit.get("content_url") or "").strip()

        # ① 标题
        local_title = str(titles.get(case) or "").strip()
        title_ok = bool(local_title) and local_title == online_title
        if not title_ok:
            problems.append((case, "标题不一致", "本地=%r" % local_title,
                             "线上=%r" % online_title))

        # ② 封面
        rec = (cover.get(case) or {}).get("wechat") or {}
        cov_errs = []
        if rec.get("state") != "none":
            cov_errs.append("state=%r（应为 none）" % rec.get("state"))
        if str(rec.get("remote_id") or "") != aid:
            cov_errs.append("remote_id=%r（应为 %s）" % (rec.get("remote_id"), aid))
        if rec.get("source") != EXPECTED_SOURCE:
            cov_errs.append("source=%r" % rec.get("source"))
        ev = str(rec.get("evidence") or "")
        if aid not in ev:
            cov_errs.append("evidence 缺 appmsgid")
        if url and url not in ev:
            cov_errs.append("evidence 缺线上 URL")
        if cov_errs:
            problems.append((case, "封面不符", "; ".join(cov_errs), ""))
        if hit.get("is_deleted"):
            problems.append((case, "线上已删除", aid, ""))

        print("%-48s %-8s %-8s %s" %
              (case, "OK" if title_ok else "FAIL",
               "OK" if not cov_errs else "FAIL", aid))

    print("-" * 82)
    if no_evidence:
        print("⚠ 线上证据不足（无法判定）%d 条:" % len(no_evidence))
        for case, why in no_evidence:
            print("  %-46s %s" % (case, why))
    if problems:
        print("✗ 不一致 %d 项:" % len(problems))
        for case, kind, a, b in problems:
            print("  %-46s %s %s %s" % (case, kind, a, b))
        return 1
    if no_evidence:
        return 2
    print("✓ 两表补登 %d 条：标题逐字一致、封面 state/remote_id/evidence 全对" % len(PAIRS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
