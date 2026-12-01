#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公开页 / 图片回读的分类守卫 —— 专拦「HTTP 200 但内容不是那篇」的假绿。

为什么要有这个文件（2026-12-01 一天撞了三次）
------------------------------------------------
三种形态不同、本质相同：**状态码与平台自报都不是证据**。

  ① B站公开页 `curl` 返回 **HTTP 200**，实际只有 1.3KB，`<title>验证码_哔哩哔哩</title>`，
     没有 `og:image`、没有正文。拿它跑关键词回读 → 「关键词全缺」→
     会被误判成「文章没发出去」，然后重发一遍（真发过的）。
  ② CSDN 封面走抽屉 UI，日志写「发布成功！正在审核中」，线上 `og:image` 却是
     `600×360 / 2511B` 的**默认占位图**；接口照样 200。
  ③ 腾讯云封面设好后 `.editor-publish-drawer__img-cover` 仍带 `is-empty` class，
     只有 `img.src` 真的换了才算数 —— 看 class 名等于看平台自报。

所以回读必须**先判页面是什么**，再谈关键词命中。本模块提供两个纯函数：

  classify(href, title, text, html="") → ok / captcha / login / notfound / shell / empty
  image_verdict(path)                 → 尺寸是否像真图（占位图一律 600×360 这类小尺寸）

⚠ 五种「不是 ok」必须分开报，因为下一步动作完全不同：
  captcha —— 被 WAF 拦，等几分钟 / 换登录态浏览器；
  shell   —— SPA 空壳，抓取方式不对，换浏览器就有；
  login   —— 登录墙，要先登录；
  notfound—— 真 404，才是「文章不在了」；
  empty   —— 其余读不出正文的情况（未渲染完）。
  混成一个「回读失败」会让人反复重发 —— 12-01 差点就是这个结果。

⚠ 本模块**只做判定、不发请求**（`--url` 的抓取在 CLI 层单独做，便于单测）。

用法
----
  python -X utf8 scripts/page_guard.py --url https://www.bilibili.com/read/cv54165760
  python -X utf8 scripts/page_guard.py --image out/toutiao/uizze/cover.png
  python -X utf8 scripts/page_guard.py --text-file tmp/page.html --title "xxx"

退出码：0 判定为 ok / 1 可疑（不是那篇文章）/ 2 取不到内容
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 标题命中即判拦截页 —— 这些词不会出现在正经文章标题里
CAPTCHA_TITLES = (
    "验证码", "安全验证", "滑动验证", "人机验证", "访问过于频繁",
    "access denied", "just a moment", "attention required",
)
# 正文命中即判拦截页（比标题宽，但都足够特异）
CAPTCHA_TEXTS = (
    "请完成安全验证", "拖动滑块", "按住左边按钮", "访问验证",
    "请输入验证码", "环境异常", "完成验证后继续", "请求过于频繁",
    "滑动验证", "拖动下方滑块",
)
# 只在 URL 上判登录墙 —— 正文里出现「登录」太常见（讲登录系统的文章）
LOGIN_URL_MARKERS = ("passport.", "/login", "signin", "sso.", "account/login")
NOTFOUND_TITLES = ("404", "页面不存在", "内容不存在", "文章不见了", "已被删除")
NOTFOUND_TEXTS = ("页面不存在", "内容不存在", "文章已被删除", "该文章已删除")

# SPA 空壳页特征：正文由 JS 渲染，静态抓取永远只有这几 KB
SHELL_MARKERS = ("data-n-head", "__NUXT__", "window.__INITIAL_STATE__",
                 'id="app"', "id='app'", "window.__NUXT__")
SHELL_MAX_BYTES = 40000       # 空壳页典型 3–15KB；正常文章 HTML 几十上百 KB

DEFAULT_MIN_CHARS = 400       # 低于此字数不可能是正文（verify_page 同口径）
DEFAULT_MIN_W = 1200          # 占位图典型 600×360；真封面 3840×2160
DEFAULT_MIN_H = 600


def _verdict(kind, reason, **extra):
    d = {"verdict": kind, "reason": reason}
    d.update(extra)
    return d


def classify(href="", title="", text="", min_chars=DEFAULT_MIN_CHARS, html=""):
    """判定这份页面内容到底是什么。

    返回 {"verdict": ok|captcha|login|notfound|shell|empty, ...}

    ⚠ 顺序有意义：**先判 captcha**。B站拦截页正文只有几百字、标题带「验证码」，
    如果先跑 empty 就会报「正文只有 XXX 字，可能是 404/登录墙」，
    把「被 WAF 拦了」说成「文章没发出去」—— 这正是 12-01 差点重发的原因。
    ⚠ `shell`（SPA 空壳）与 `captcha` 也必须分开：
    空壳是「抓取方式不对，换浏览器就有」，拦截是「等一会儿/换出口」，
    两者的下一步动作完全不同，混成一个 empty 只会让人盲目重试。
    """
    href = href or ""
    title = (title or "").strip()
    body = text or ""
    raw = html or ""
    low_title = title.lower()
    low_href = href.lower()

    for m in CAPTCHA_TITLES:
        if m.lower() in low_title:
            return _verdict("captcha", "标题命中拦截特征「%s」" % m,
                            chars=len(body), title=title)

    for m in CAPTCHA_TEXTS:
        if m in body:
            return _verdict("captcha", "正文命中拦截特征「%s」" % m,
                            chars=len(body), title=title)

    for m in LOGIN_URL_MARKERS:
        if m in low_href:
            return _verdict("login", "URL 被判为登录墙「%s」" % m,
                            chars=len(body), title=title)

    for m in NOTFOUND_TITLES:
        if m.lower() in low_title:
            return _verdict("notfound", "标题命中 404「%s」" % m,
                            chars=len(body), title=title)

    for m in NOTFOUND_TEXTS:
        if m in body:
            return _verdict("notfound", "正文命中 404「%s」" % m,
                            chars=len(body), title=title)

    if len(body) < min_chars:
        # SPA 空壳：HTTP 200、HTML 只有几 KB、正文 0 字、没有标题，
        # 内容全在 JS 里（B站专栏页就是这样，实测 3318B / 0 字 / 无 title）。
        if raw and len(raw) < SHELL_MAX_BYTES:
            for m in SHELL_MARKERS:
                if m in raw:
                    return _verdict(
                        "shell",
                        "SPA 空壳页（%d 字节，命中「%s」）：正文由 JS 渲染，"
                        "静态抓取永远读不到 ⇒ 必须用浏览器回读"
                        % (len(raw), m),
                        chars=len(body), title=title)
        return _verdict(
            "empty",
            "正文只有 %d 字（阈值 %d），既不是正文也不是已知拦截页 —— "
            "多半是空壳页/未渲染完，**不能当通过**" % (len(body), min_chars),
            chars=len(body), title=title)

    return _verdict("ok", "正文 %d 字，未见拦截/登录/404 特征" % len(body),
                    chars=len(body), title=title)


def image_verdict(path, min_w=DEFAULT_MIN_W, min_h=DEFAULT_MIN_H):
    """判定一张图是否像「真封面」而不是默认占位图。

    判据只看**像素尺寸**，不看文件大小：
      · CSDN 占位图 600×360 / 2511B —— 尺寸小得离谱；
      · 真封面 3840×2160（90–130KB 或 200KB+，图床还会重编码，字节数不可靠）。
    ⚠ 图床重编码后 md5 与本地必然不同，**别拿 md5 比**（12-01 已确认）。
    """
    try:
        from csdn_set_cover import image_size
    except Exception as e:                                   # noqa: BLE001
        return _verdict("unknown", "读尺寸的依赖不可用：%r" % (e,), path=path)

    if not os.path.isfile(path):
        return _verdict("unknown", "文件不存在：%s" % path, path=path)

    w, h = image_size(path)
    nbytes = os.path.getsize(path)
    if not w or not h:
        return _verdict("bad", "读不出像素尺寸（不是有效 PNG/JPEG）",
                        path=path, width=w, height=h, bytes=nbytes)

    if w < min_w or h < min_h:
        return _verdict(
            "placeholder",
            "%d×%d 小于 %d×%d，判定为占位图/通用图" % (w, h, min_w, min_h),
            path=path, width=w, height=h, bytes=nbytes)

    return _verdict("ok", "%d×%d 尺寸正常" % (w, h),
                    path=path, width=w, height=h, bytes=nbytes)


def fetch(url, timeout=25):
    """裸抓页面（绕开系统代理）。返回 (http_status, text)。"""
    import urllib.request
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    try:
        with op.open(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except Exception as e:                                   # noqa: BLE001
        return 0, "ERR %r" % (e,)


def _strip_html(html):
    import re
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    body = re.sub(r"<[^>]+>", " ", body)
    body = re.sub(r"&nbsp;?", " ", body)
    body = re.sub(r"\s+", " ", body).strip()
    return title, body


def main():
    ap = argparse.ArgumentParser(description="公开页/图片回读分类守卫")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--url", help="抓取并判定这个 URL")
    g.add_argument("--image", help="判定这张图是不是真封面")
    g.add_argument("--text-file", help="读本地 HTML 文件判定（不联网）")
    ap.add_argument("--title", default="", help="配合 --text-file：页面标题")
    ap.add_argument("--min-chars", type=int, default=DEFAULT_MIN_CHARS)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.image:
        res = image_verdict(a.image)
        rc = 0 if res["verdict"] == "ok" else 1
        print(json.dumps(res, ensure_ascii=False, indent=1) if a.json
              else "[%s] %s" % (res["verdict"], res["reason"]))
        return rc

    if a.text_file:
        with open(a.text_file, encoding="utf-8", errors="replace") as f:
            raw = f.read()
        title, body = _strip_html(raw)
        res = classify("", a.title or title, body, min_chars=a.min_chars)
        res["title"] = a.title or title
        rc = 0 if res["verdict"] == "ok" else 1
        print(json.dumps(res, ensure_ascii=False, indent=1) if a.json
              else "[%s] %s" % (res["verdict"], res["reason"]))
        return rc

    status, raw = fetch(a.url)
    if not status:
        print("[fetch-fail] %s" % raw[:200])
        return 2
    title, body = _strip_html(raw)
    res = classify(a.url, title, body, min_chars=a.min_chars, html=raw)
    res.update({"http": status, "bytes": len(raw), "title": title})
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json
          else "HTTP %d · %d bytes · 标题「%s」\n[%s] %s"
               % (status, len(raw), title[:60], res["verdict"], res["reason"]))
    # ⚠ HTTP 200 + captcha/shell 是最需要警惕的组合：状态码完全正常
    if res["verdict"] == "ok":
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
