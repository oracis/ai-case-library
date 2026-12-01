#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给已发布的博客园文章补「真封面」——走 MetaWeblog 官方 XML-RPC，零 CDP。

博客园没有独立封面字段（MetaWeblog struct 只有 title/description/categories/
mt_keywords/mt_excerpt），列表缩略图取的是**正文第一张图**。所以补封面 =
把 case 专属封面图传进博客园图床，再在正文开头插一行 Markdown 图片。

链路：
  1) newMediaObject 上传 cover.png → img2024.cnblogs.com URL
  2) 正文开头插 `![封面](url)`（其余正文逐字不动，不重渲染）
  3) editPost 原地更新（URL / 评论 / 阅读数不变）
  4) 独立回读两处：getPost 正文以该图为第一行 + 匿名 GET 公开页首图命中

幂等：正文第一个非空行已经是 `![...](https://img2024.cnblogs.com/...)` ⇒ 跳过，
不重复插图（重复插图会把正文越插越长）。

用法：
  python -X utf8 scripts/_oneoff/cnblogs_cover_fix_20261201.py \
      --post-id 23834943 --case blawgy-com            # 干跑
  ... --go                                            # 真写
"""
import argparse
import os
import re
import sys
import time
import urllib.request
import xmlrpc.client

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import cnblogs_publish as C          # noqa: E402


def public_first_img(url, timeout=25):
    """匿名读公开页，返回 #cnblogs_post_body 里第一张图 src。失败返回 ''。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0.0.0 Safari/537.36"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            h = r.read().decode("utf-8", "replace")
    except Exception as e:                                   # noqa: BLE001
        print("  ⚠ 公开页读取失败: %r" % (e,))
        return "", h if "h" in dir() else ""
    m = re.search(r'id="cnblogs_post_body"(.*?)<div id="blog_post_info', h, re.S)
    body = m.group(1) if m else ""
    imgs = re.findall(r'<img[^>]*src="([^"]+)"', body)
    return (imgs[0] if imgs else ""), h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post-id", required=True)
    ap.add_argument("--case", required=True, help="用于定位 out/toutiao/<case>/cover.png")
    ap.add_argument("--cover", default="")
    ap.add_argument("--url", default="", help="文章公开 URL（用于独立回读）")
    ap.add_argument("--go", action="store_true", help="真写；不带只干跑")
    a = ap.parse_args()

    cover = a.cover or os.path.join(ROOT, "out", "toutiao", a.case, "cover.png")
    if not os.path.isfile(cover):
        raise SystemExit("✗ 找不到封面源图 %s" % cover)

    cfg = C.load_config()
    cur = C.get_post(cfg, a.post_id)
    title = cur.get("title") or ""
    body = cur.get("description") or ""
    link = cur.get("link") or cur.get("permalink") or a.url
    print("文章 %s「%s」正文 %d 字" % (a.post_id, title, len(body)))
    print("公开页 %s" % link)

    lines = body.splitlines()
    head = ""
    for ln in lines:
        if ln.strip():
            head = ln.strip()
            break
    if head.startswith("![") and "img2024.cnblogs.com" in head:
        print("ℹ 正文首行已是博客园图床封面图，跳过（幂等）：%s" % head[:90])
        return 0

    if not a.go:
        print("[dry] 将上传 %s（%d 字节）并在正文开头插一行 Markdown 图"
              % (os.path.relpath(cover, ROOT), os.path.getsize(cover)))
        print("[dry] 未提交。加 --go 执行。")
        return 0

    bits = open(cover, "rb").read()
    st = {"name": os.path.basename(cover), "type": "image/png",
          "bits": xmlrpc.client.Binary(bits)}
    res = C._call(cfg, "metaWeblog.newMediaObject", "",
                  cfg["username"], cfg["token"], st)
    img_url = (res or {}).get("url") or ""
    if not img_url.startswith("http"):
        raise SystemExit("✗ 图床上传没回 URL: %r" % (res,))
    print("✓ 图床 %s" % img_url)

    new_body = "![封面](%s)\n\n%s" % (img_url, body)
    struct = {
        "title": title,
        "description": new_body,
        "categories": list(cur.get("categories") or []),
        "mt_keywords": cur.get("mt_keywords") or "",
        "mt_excerpt": cur.get("mt_excerpt") or "",
    }
    C.edit_post(cfg, a.post_id, struct, publish=True)
    time.sleep(3)

    after = C.get_post(cfg, a.post_id)
    ab = after.get("description") or ""
    ok_body = ab.startswith("![封面](%s)" % img_url)
    print("① 回读正文首行 = 新封面图: %s（%d 字 → %d 字）"
          % (ok_body, len(body), len(ab)))

    first, page = public_first_img(link or "")
    ok_page = img_url in (first or "")
    print("② 公开页首图 = %s" % (first[:100] or "（无图）"))
    print("   命中新封面: %s" % ok_page)
    if not (ok_body and ok_page):
        print("✗ 两处回读未全过，别当成功")
        return 1
    print("✓ 博客园封面已补：%s" % a.post_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
