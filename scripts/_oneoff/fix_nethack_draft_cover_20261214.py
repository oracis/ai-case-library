#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 B站草稿「游戏厅：NetHack」(article_id=349471) 补封面。

草稿在 9223（chrome-debug-profile，B站一号登录态）。封面原本为空
（image_urls=None），同系列其它「游戏厅：」草稿都有封面。

链路（复用已验证通道）：
  1) view_draft(349471) 读完整草稿，opus 原样保留（正文段落不动）
  2) upload_cover() 把本地 PNG 传 B站图床 → CDN URL
  3) save_draft(arg + image_urls=[url]) 更新原草稿（article_id 不变）
  4) 独立回读 view_draft，确认 image_urls 命中新图 + 标题/正文没变

封面源：tmp/covers/ext-ep-006-nethack.png（2160x920 / 357KB，< 5MB 上限）。
wide 版 6MB 超上限不用。

用法：
  python -X utf8 scripts/_oneoff/fix_nethack_draft_cover_20261214.py        # dry
  python -X utf8 scripts/_oneoff/fix_nethack_draft_cover_20261214.py --go
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import wechat_publish as wp          # noqa: E402
import bili_draft_api as B           # noqa: E402

AID = "349471"
COVER = os.path.join(ROOT, "tmp", "covers", "ext-ep-006-nethack.png")
PORT = 9223


def build_arg(d, images):
    """按 _bili_retitle 的已验证形状造 arg：opus 原样、只补 image_urls。"""
    opus = d.get("opus")
    if not isinstance(opus, dict):
        raise RuntimeError("draft opus 格式异常")
    arg = {
        "type": d.get("type") or 4,
        "template_id": int(d.get("template_id") or 1),
        "category_id": (d.get("category") or {}).get("id")
                       if isinstance(d.get("category"), dict) else B.CATEGORY_ID,
        "title": d.get("title") or "",
        "private_pub": d.get("private_pub", 2),
        "reprint": d.get("reprint", 1),
        "original": d.get("original", 0),
        "list_id": 0,
        "comment_selected": 0,
        "up_closed_reply": 0,
        "timer_pub_time": 0,
        "only_fans_level": 0,
        "only_fans_dnd": 0,
        "summary": d.get("summary") or "",
        "article_id": int(AID),
        "opus": opus,
        "image_urls": list(images)[:1],
    }
    return arg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    if not os.path.isfile(COVER):
        raise SystemExit("✗ 封面源不存在：%s" % COVER)

    cdp = wp.CDP(PORT)
    B._bili_tab(cdp)
    d = B.view_draft(cdp, AID)
    title = d.get("title") or ""
    old = d.get("image_urls") or d.get("origin_image_urls") or []
    paras = len(((d.get("opus") or {}).get("content") or {}).get("paragraphs") or [])
    print("草稿 aid=%s「%s」段落=%d 现封面=%s" % (
        AID, title, paras, (old[0][:90] if old else "（空）")))
    if not a.go:
        print("[dry] 将上传 %s → save_draft 只补封面。加 --go 执行。"
              % os.path.relpath(COVER, ROOT))
        return 0

    url = B.upload_cover(cdp, COVER)
    print("✓ 封面已传：%s" % str(url)[:150])
    if not str(url).startswith("http"):
        raise SystemExit("✗ upcover 没回 http 地址：%r" % (url,))

    arg = build_arg(d, [url])
    r = B.save_draft(cdp, arg)
    print("save_draft: code=%s msg=%s" % (
        r.get("code"), r.get("message") or r.get("msg")))
    if r.get("code") != 0:
        return 1

    # 独立回读
    after = B.view_draft(cdp, AID)
    now = after.get("image_urls") or after.get("origin_image_urls") or []
    after_title = after.get("title") or ""
    after_paras = len(((after.get("opus") or {}).get("content") or {}).get("paragraphs") or [])
    print("回读：标题「%s」段落=%d 封面=%s" % (
        after_title, after_paras, (now[0][:120] if now else "（空）")))
    hit = any(str(url).split("?")[0] in str(x) for x in now)
    print("命中新图=%s | 标题未变=%s | 段落未变=%s" % (
        hit, after_title == title, after_paras == paras))
    return 0 if (hit and after_title == title and after_paras == paras) else 1


if __name__ == "__main__":
    sys.exit(main())
