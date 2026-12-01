#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 CSDN **已发布**文章重设封面（saveArticle 带 cover_images，不新建文章）。

2026-12-01 踩坑记录（本脚本存在的全部理由）：
  第一次用 `csdn_set_cover.py --publish` 走抽屉 UI，日志显示「发布成功！正在审核中」，
  但线上 `og:image` 一直是 `dd521c59…png`——那是 CSDN 的**默认封面占位图**
  （600×360 / 2511B）。真面目是 `JS_PREVIEW` 的回退分支按 DOM 顺序取第一张
  csdnimg 图，命中了占位图，于是 saveArticle 把占位图当封面写了进去。
  已修：改为「按 naturalWidth 取最大」（真封面 3840 宽，占位图 600 宽）。

链路：
  1) 起 Chrome（CSDN profile，端口默认 9226 —— 别和 B站二号占的 9224 抢）
  2) 空白编辑器开抽屉 → `upload_cover_url()` 真传一次 → 拿 3840 宽的真 URL
  3) `save_article(..., article_id=<aid>, cover_images=[url], cover_type="1")`
     —— 字段名是 `id`（函数内部已处理），传 articleId 会新建一篇
  4) 独立回读：匿名 GET 文章页 `og:image`，且下载该图核 naturalWidth ≥ 1000

用法：
  python -X utf8 scripts/_oneoff/csdn_cover_fix_20261201.py \
      --aid 171703098 --md drafts/newbatch/csdn/advanced-gsc-mcp.md \
      --cover out/toutiao/advanced-gsc-mcp/cover.png
  ... --go
"""
import argparse
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import csdn_publish as C          # noqa: E402
import csdn_set_cover as SC       # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def og_image(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        h = r.read().decode("utf-8", "replace")
    m = re.search(r'property="og:image"\s+content="([^"]+)"', h)
    return (m.group(1) if m else ""), h


def img_width(url, timeout=30):
    """下载封面 PNG 读宽（不依赖 Pillow），返回 (width, bytes)。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    w = 0
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        w = int.from_bytes(raw[16:20], "big")
    elif raw[:2] == b"\xff\xd8":
        w = SC.image_size_bytes(raw)[0] if hasattr(SC, "image_size_bytes") else 0
    return w, len(raw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True)
    ap.add_argument("--md", required=True)
    ap.add_argument("--cover", required=True)
    ap.add_argument("--port", type=int, default=int(os.environ.get("CSDN_FIX_PORT") or 9226))
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()

    md = open(a.md, encoding="utf-8").read()
    title, body = C.split_md(md)
    body = body.replace("$", "\\$") if False else body     # 原文里没 $ 就保持原样
    print("稿件「%s」正文 %d 字 → articleId=%s" % (title[:50], len(body), a.aid))

    if not a.go:
        print("[dry] 将上传 %s 并 saveArticle(id=%s, cover_images=[url])。加 --go 执行。"
              % (a.cover, a.aid))
        return 0

    proc = SC.open_cdp(port=a.port)
    proc, cdp = proc
    try:
        url, err = SC.upload_cover_url(cdp, os.path.abspath(a.cover))
        if err:
            raise SystemExit("✗ 封面上传失败：%s" % err)
        print("✓ 封面真 URL：%s" % url)
        if "dd521c59" in url:
            raise SystemExit("✗ 又拿到默认占位图 hash（dd521c59），中止")

        aid, u, t = C.save_article(title, body, pub=True, article_id=a.aid,
                                   via="browser", cover_images=[url],
                                   cover_type="1")
        print("✓ saveArticle 返回 id=%s url=%s" % (aid, u))
    finally:
        proc.terminate()

    print("… 等 25s 再独立回读")
    time.sleep(25)
    link = u or ("https://blog.csdn.net/sinat_32396037/article/details/%s" % a.aid)
    got, _ = og_image(link)
    print("① 公开页 og:image：%s" % got)
    if got:
        try:
            w, n = img_width(got)
            print("② 该图宽=%d 字节=%d（≥1000 才算真封面，600 是占位图）" % (w, n))
            ok = w >= 1000
        except Exception as e:                              # noqa: BLE001
            print("② 下载封面失败：%r" % (e,))
            ok = False
    else:
        ok = False
    print("结论：%s" % ("✅ 封面已落" if ok else "❌ 封面仍未落，别当成功"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
