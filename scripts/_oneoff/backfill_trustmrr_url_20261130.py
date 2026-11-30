#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 trustmrr 两篇同稿的第二篇 URL 补进主台账（默认干跑）。

背景
----
`trustmrr` 一个 case 对应线上两篇同稿：
  · 2247484801  单篇发表，db.remote_id / 台账 appmsgid 都指向它，url 已有；
  · 2247484067  群发（publish_type=101），标题兜底认亲，台账里没有链接。
用户裁定（2026-11-30）：两篇 URL 都要留，但不能破坏 `url==content_url`
的单 URL 判据 ⇒ 主 `url` 保持 2247484801 不动，第二篇写进 JSON 新增的
`extra_urls` 数组；db.platform_posts 只有单 url 列，不动。

严格判据（任一不满足整体 refuse，不猜、不写）：
  1. 现场 9222 拉已发表列表成功；
  2. 两个 appmsg_id 各唯一命中，标题与主台账一致，is_deleted=false；
  3. 主 url 要么为空（JSON 老行没这字段，db 里已有），要么已等于 2247484801
     的 content_url；冲突才 refuse，绝不覆盖既有值；
  4. 主台账 trustmrr 行存在且 status=published；
  5. extra_urls 要么不存在，要么已等于预期值（幂等）。

写盘口径：
  · wechat_published.json：indent=2 + CRLF + 无尾换行（原格式）；
  · 只补 url（若为空）+ extra_urls 两个键，不动 title/appmsgid/published_at；
  · db.platform_posts.url 已是 2247484801 的链接，完全不写。

用法::
    python scripts/_oneoff/backfill_trustmrr_url_20261130.py
    python scripts/_oneoff/backfill_trustmrr_url_20261130.py --apply
"""
import argparse
import datetime
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402
import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402

PUB_JSON = os.path.join(ROOT, "data", "wechat_published.json")
TMP = os.path.join(ROOT, "tmp")
KEY = "trustmrr"
MAIN_ID = "2247484801"
EXTRA_ID = "2247484067"
EXPECT_TITLE = ("TrustMRR：把「验证收入」本身做成了产品：连 Stripe 才能上榜的"
                "创业公司收入数据库 + 交易市场")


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


def check(remote, pub):
    """返回 (main_url, extra_url, errors)。"""
    errors = []
    byid = {}
    for r in remote or []:
        pid = str(r.get("appmsg_id") or "")
        byid.setdefault(pid, []).append(r)

    urls = {}
    for pid in (MAIN_ID, EXTRA_ID):
        hits = byid.get(pid, [])
        if len(hits) != 1:
            errors.append("线上 %s 命中 %d 条（须唯一）" % (pid, len(hits)))
            continue
        hit = hits[0]
        if hit.get("title") != EXPECT_TITLE:
            errors.append("%s 标题 %r != 预期" % (pid, hit.get("title")))
        if hit.get("is_deleted") is not False:
            errors.append("%s is_deleted=%r（须 false）" % (pid, hit.get("is_deleted")))
        if not (hit.get("content_url") or "").startswith("https://mp.weixin.qq.com/s/"):
            errors.append("%s content_url 异常：%r" % (pid, hit.get("content_url")))
        urls[pid] = hit.get("content_url")

    rec = pub.get(KEY) or {}
    if not rec:
        errors.append("主台账无 %s 行" % KEY)
    else:
        if rec.get("status") != "published":
            errors.append("%s status=%r（须 published）" % (KEY, rec.get("status")))
        if rec.get("appmsgid") != MAIN_ID:
            errors.append("%s appmsgid=%r != %s" % (KEY, rec.get("appmsgid"), MAIN_ID))
        # JSON 老行没有 url（db 里有）⇒ 允许空，由本次补；非空须与线上一致
        if rec.get("url") and MAIN_ID in urls and rec.get("url") != urls[MAIN_ID]:
            errors.append("%s 主 url=%r != 线上 %s 的 %r"
                          % (KEY, rec.get("url"), MAIN_ID, urls[MAIN_ID]))
        existing = rec.get("extra_urls")
        if existing is not None and EXTRA_ID in urls \
                and existing != [urls[EXTRA_ID]]:
            errors.append("%s extra_urls=%r != 预期 [%s]"
                          % (KEY, existing, urls[EXTRA_ID]))
    return urls.get(MAIN_ID), urls.get(EXTRA_ID), errors


def backup(stamp):
    os.makedirs(TMP, exist_ok=True)
    bak = os.path.join(TMP, "wechat_published.json.bak-%s" % stamp)
    shutil.copy2(PUB_JSON, bak)
    print("  [backup] %s" % bak)


def apply_changes(main_url, extra_url):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup(stamp)
    pub = atomicio.read_json(PUB_JSON, {})
    if not pub[KEY].get("url"):
        pub[KEY]["url"] = main_url
    pub[KEY]["extra_urls"] = [extra_url]
    atomicio.write_json(PUB_JSON, pub, indent=2, sort_keys=False,
                        newline="\r\n", trailing_newline=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="备份后真正写盘")
    args = ap.parse_args()

    remote = live_published()
    pub = atomicio.read_json(PUB_JSON, {})
    main_url, extra_url, errors = check(remote, pub)
    print("现场已发表 %d 条；%s 主 url=%s" % (len(remote), KEY, main_url))
    if extra_url:
        print("  待补 extra_urls: [%s]" % extra_url)
    if errors:
        print("\n✗ 证据不足，整体 refuse：")
        for e in errors:
            print("  - " + e)
        raise SystemExit(2)

    rec = pub.get(KEY) or {}
    need_url = not rec.get("url")
    if rec.get("extra_urls") and not need_url:
        print("\n✓ url 与 extra_urls 均已是预期值，0 变更。")
        return
    if not args.apply:
        print("\n干跑：需补 %s%d 项。确认后加 --apply。"
              % ("主 url " if need_url else "", 1 + (1 if need_url else 0)))
        return

    apply_changes(main_url, extra_url)
    print("\n✓ 已补 %s%s" % (KEY, " 主 url + " if need_url else " ")
          + "extra_urls = [%s]" % extra_url)


if __name__ == "__main__":
    main()
