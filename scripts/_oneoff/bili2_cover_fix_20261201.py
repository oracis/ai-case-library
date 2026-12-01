#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 B站**已发布**专栏换封面（走 edit/opus，不是草稿箱那套 cover_one）。

为什么不用 `bilibili_publish.cover_one`：那条路按标题在**草稿箱**里找
article_id，已发布文章不在草稿箱；而且它只写草稿的 `image_urls`。
已发布图文的封面在 `opus_req.opus.article.cover=[{url}]`，改它要提交
`/x/dynamic/feed/edit/opus`（见 `bili_edit_published` 的抓包定案）。

链路（9224 = 二号，`chrome-bili2-profile`）：
  1) `bili_draft_api.upload_cover()` 传图 → CDN URL（member 域 upcover）
  2) `bili_edit_published.article_view()` 读当前 opus/dyn_id_str/edit_times
  3) `build_edit_arg()` 原样回传正文与标题，**只替换 article.cover**
  4) `edit_opus()` 提交 —— 提交后进审核，几分钟生效
  5) 独立回读：再次 article_view，看 `opus.article.cover[0].url` 是否新图

⚠ 每篇有修改次数上限（edit_times），**只改一次**，失败先看回读别连点。

用法：
  python -X utf8 scripts/_oneoff/bili2_cover_fix_20261201.py --aid 54165760 --case uizze
  ... --go
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import bili_draft_api as ba              # noqa: E402
import bili_edit_published as EP         # noqa: E402
import wechat_publish as wp              # noqa: E402

PORT = int(os.environ.get("CDP_BILI_PORT") or 9224)


def cover_urls(view):
    art = (view.get("opus") or {}).get("article") or {}
    out = []
    for c in (art.get("cover") or []):
        out.append(c.get("url") if isinstance(c, dict) else str(c))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--cover", default="")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    cover = a.cover or os.path.join(ROOT, "out", "toutiao", a.case, "cover.png")
    if not os.path.isfile(cover):
        raise SystemExit("✗ 封面源图不存在 %s" % cover)

    cdp = wp.CDP(PORT)
    ba._bili_tab(cdp)
    view = EP.article_view(cdp, a.aid)
    title = (view.get("opus") or {}).get("title") or ""
    old = cover_urls(view)
    print("aid=%s「%s」edit_times=%s editable=%s" % (
        a.aid, title[:40], view.get("edit_times"), view.get("editable")))
    print("现封面：%s" % (old[0][:120] if old else "（空）"))

    if not a.go:
        print("[dry] 将上传 %s 并提交 edit/opus 只换封面。加 --go 执行。"
              % os.path.relpath(cover, ROOT))
        return 0

    new_url = ba.upload_cover(cdp, cover)
    print("✓ 封面已传：%s" % str(new_url)[:140])
    if not str(new_url).startswith("http"):
        raise SystemExit("✗ upcover 没回 http 地址：%r" % (new_url,))

    try:
        mid = ba.my_mid(cdp)
    except Exception:                                        # noqa: BLE001
        mid = 0
    arg = EP.build_edit_arg(view, mid=mid)
    arg["opus_req"]["opus"]["article"]["cover"] = [{"url": new_url}]
    print("提交 edit/opus（正文 %d 段原样回传）"
          % len(arg["opus_req"]["opus"]["content"]["paragraphs"]))
    r = EP.edit_opus(cdp, arg)
    print("resp: %s" % json.dumps(r, ensure_ascii=False)[:300])
    if r.get("code") != 0:
        print("✗ 提交失败 code=%s" % r.get("code"))
        return 1

    print("… 等 20s 再回读")
    time.sleep(20)
    try:
        ba._bili_tab(cdp)
        after = EP.article_view(cdp, a.aid)
        now = cover_urls(after)
        print("① 回读封面：%s" % (now[0][:140] if now else "（空）"))
        ok = bool(now) and new_url.split("?")[0] in now[0]
        print("   命中新图：%s | edit_times=%s" % (ok, after.get("edit_times")))
        if not ok:
            print("⚠ 回读未命中（可能审核中未生效），人工去专栏页看一眼再决定，别重提交")
        return 0 if ok else 1
    except Exception as e:                                   # noqa: BLE001
        print("⚠ 回读异常（审核中常见）：%r" % (e,))
        return 1


if __name__ == "__main__":
    sys.exit(main())
