#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号草稿原位改稿（稳定名复用，禁带日期）：改标题 + 整篇替换正文。

背景：游戏稿的公众号草稿记在 `data/wechat_standalone.json`，不在
`wechat_publish.refresh` 的 cases.json 范围里；FIFO 发表前若草稿仍是旧标题 /
薄稿，只能按红线 #28/#39「原地改、不删旧建新」走官方编辑器改。

做法：
  1) 读本地 html（out/articles/<cid>.html）做前置断言（标题一致、厚度够）；
  2) `_open_draft_editor` 打开 appmsgid 对应草稿；
  3) `_set_editor(0, title, 'text')` 改标题，`_set_body` 整篇替换正文；
  4) 点「保存为草稿」，`read_draft_body` 独立回读标题与正文断言新值命中。

用法：
    python scripts/_oneoff/wechat_draft_rewrite.py --aid 100001274 \\
        --case ext-ep-010-cataclysm-dark-days-ahead --dry
    python scripts/_oneoff/wechat_draft_rewrite.py --aid 100001274 \\
        --case ext-ep-010-cataclysm-dark-days-ahead --go
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "all_proxy", "ALL_PROXY", "ftp_proxy", "FTP_PROXY"):
    os.environ.pop(_k, None)

import gen_platform_md as GM   # noqa: E402
import wechat_publish as wp    # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True, help="草稿 appmsgid")
    ap.add_argument("--case", required=True, help="ext-ep-xxx 案例 id")
    ap.add_argument("--html", default="", help="默认 out/articles/<case>.html")
    ap.add_argument("--title", default="", help="默认读 data/toutiao_titles.json")
    ap.add_argument("--port", type=int, default=9222)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry", action="store_true")
    g.add_argument("--go", action="store_true")
    a = ap.parse_args()

    html_path = a.html or os.path.join(ROOT, "out", "articles", a.case + ".html")
    html = open(html_path, encoding="utf-8", newline="").read()
    title = a.title
    if not title:
        titles = json.load(open(os.path.join(ROOT, "data", "toutiao_titles.json"),
                                encoding="utf-8"))
        title = titles[a.case]["title"]
    if GM.html_visible_char_count(html) < GM.MIN_THICK_CHARS:
        raise SystemExit("本地 html 太薄：%d 字" % GM.html_visible_char_count(html))
    if title not in re.sub(r"<[^>]+>", "", html[:600]):
        raise SystemExit("本地 html 首个 h1 与目标标题不一致：%r" % title)
    print("[precheck] html=%s | %d 字 | 标题=%s"
          % (os.path.relpath(html_path, ROOT), GM.html_visible_char_count(html), title),
          flush=True)
    if a.dry:
        print("[dry] 不写平台草稿", flush=True)
        return 0

    cdp = wp.CDP(a.port)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("✗ 拿不到 token：确认 9222 窗口 mp.weixin.qq.com 已登录")
    wp._open_draft_editor(cdp, a.aid, tok, timeout=45, strict=True)
    print("[editor] 已打开草稿 %s" % a.aid, flush=True)

    rt = wp._set_editor(cdp, 0, title, mode="text")
    print("[title] %s" % rt, flush=True)
    rb = wp._set_body(cdp, html)
    print("[body] %s" % rb, flush=True)
    if str(rb).startswith(("POLLUTED:", "GUARD_UNAVAILABLE:")):
        raise SystemExit("✗ 拒绝写入：%s" % rb)
    if not str(rb).startswith(("API_OK:", "FALLBACK_OK:", "OK:")):
        raise SystemExit("✗ 正文注入失败：%s" % rb)

    rc = wp._click_by_text(cdp, "保存为草稿")
    print("[save] %r" % (rc,), flush=True)
    time.sleep(3)

    body = wp.read_draft_body(cdp, tok, a.aid, expect_title=title, timeout=60)
    text = re.sub(r"<[^>]+>", "", body or "")
    plain_title = title.replace(" ", "")
    miss = [x for x in (plain_title[:6],) if x not in text.replace(" ", "")]
    print("[verify] 平台正文 %d 字 | 标题片段命中=%s" % (len(text), not miss), flush=True)
    if len(text) < GM.MIN_THICK_CHARS:
        raise SystemExit("✗ 回读正文过短：%d" % len(text))
    if miss:
        raise SystemExit("✗ 回读未见目标标题：%s" % miss)
    print("[OK] 草稿 %s 已原地改为目标标题 + 厚稿" % a.aid, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
