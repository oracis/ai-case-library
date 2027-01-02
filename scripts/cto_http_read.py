#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""51CTO 创作中心纯 HTTP 读路径（不占 9333 浏览器、不进串行 lane）。

为什么需要它
------------
51CTO 匿名公开页被 EdgeOne JS 挑战拦住（`Security Verification` /
`TEOJsChallenge`），正文回读无法自动化；历史上审核态只能靠人工开 9333 的
`creative-center/manager` 看「公开列表按标题命中 + 待审核(0)/未通过(0)」
再手工改台账（`tmp/51cto_backend_1231.txt` 就是这种手工抓取产物）。
而 9333 是开源中国 / 思否 / 51CTO 三家共用、需要串行调度的 lane，拿它开
tab 读列表既慢又排队。

2027-01-02 A/B 试点（6 轮交替，见 `.workbuddy/memory/2027-01-02.md`）：
CDP 读 DOM 0.78–0.95s vs 纯 HTTP（list API + manager SSR 计数）0.28–0.40s，
2.46x，6/6 轮标题集合与五类计数逐字一致。cookie 只在一开始经一次
`Network.getAllCookies` 取得（0.02s，不开 tab、不导航、不落盘）。

判据（与 `yun_state.judge` 同口径：证据不足绝不推进）
----------------------------------------------------
* `POST https://blog.51cto.com/creative-center-ajax/list` 拉后台列表，
  `status==1` 才算拿到；每条取 `blog_id` / `title` / `type` / `is_hide`。
* `GET https://blog.51cto.com/creative-center/manager` 的 SSR 计数
  「全部 / 待审核 / 公开 / 私密 / 未通过」；有挑战页或计数缺失算失败。
* 标题**唯一**命中（经 `title_match` 归一化）+ 待审核=0 + 未通过=0
  + `is_hide` 非隐藏 + `type` 非待审/驳回态 ⇒ `published`；
  否则 `auditing`。cookie 失效 / 挑战页 / 9333 无登录态 ⇒ `manual`，
  由 `audit_pending_recheck` 报「需人工」，绝不据「没取到」硬推进。
* 匿名公开页的 EdgeOne 挑战**不是**判据，也不再当失败理由。

用法::

    python -X utf8 scripts/cto_http_read.py              # 只读诊断
    python -X utf8 scripts/cto_http_read.py --json       # 机器可读摘要
"""
from __future__ import print_function

import argparse
import gzip
import json
import os
import re
import sys
import urllib.parse
import urllib.request

from _bootstrap import DATA, ROOT, SCRIPTS                 # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PORT = int(os.environ.get("CDP_OSCHINA_PORT", 9333))      # 9333 登录态所在端口
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/154.0.0.0 Safari/537.36")
MANAGER = "https://blog.51cto.com/creative-center/manager"
API_LIST = "https://blog.51cto.com/creative-center-ajax/list"
LIST_DATA = {"type": 0, "blog_type": 0, "year": "", "month": "",
             "ccid": "", "flag": False, "level": ""}
COUNT_KEYS = ("全部", "待审核", "公开", "私密", "未通过")
COUNT_RE = re.compile(
    r"全部\s*\(\s*(\d+)\s*\)\s*待审核\s*\(\s*(\d+)\s*\)\s*公开\s*"
    r"\(\s*(\d+)\s*\)\s*私密\s*\(\s*(\d+)\s*\)\s*未通过\s*"
    r"\(\s*(\d+)\s*\)")
CHALLENGE_MARKERS = ("TEOJsChallenge", "Security Verification",
                     "EO-Bot-Captcha", "aliyunCaptcha")
BLOG_UID = "17834927"                                     # 本账号 51CTO 博客 uid


def _opener():
    """绕开本机代理，直连（与 longtail_publish._fetch_public 同口径）。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _read_http(req, timeout=20, opener=None):
    op = opener or _opener()
    with op.open(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return r.status, raw.decode("utf-8", "replace")


def _is_challenge(text):
    low = (text or "").lower()
    return any(m.lower() in low for m in CHALLENGE_MARKERS)


# ------------------------------------------------------------------ cookie
def harvest_cookies(port=None, opener=None):
    """从 9333 浏览器取 51cto.com 域 cookie（一次短 WS，不开 tab、不排队）。

    只在内存里返回，**绝不落盘**（红线：不存 secrets）。日志只报 cookie 个数，
    不打印任何键值。9333 未在线或无登录态时抛 RuntimeError。
    """
    port = int(port or PORT)
    op = opener or _opener()
    with op.open("http://127.0.0.1:%d/json/version" % port, timeout=5) as r:
        ver = json.loads(r.read().decode("utf-8"))
    from cdp_core import WS
    ws = WS(ver["webSocketDebuggerUrl"])
    try:
        ws.sock.settimeout(5)
        # Chrome 154 实测：browser 级 Network.getAllCookies 恒返回空（已废弃），
        # 新 API 是 Storage.getCookies；保留旧调用做老版本兜底。
        ws.send_text(json.dumps({"id": 1, "method": "Network.enable"}))
        ws.send_text(json.dumps({"id": 2, "method": "Network.getAllCookies"}))
        ws.send_text(json.dumps({"id": 3, "method": "Storage.getCookies"}))
        cks = None
        for _ in range(30):
            try:
                m = json.loads(ws.recv_text())
            except Exception:                              # noqa: BLE001
                break
            if m.get("id") == 2:
                cks = (m.get("result") or {}).get("cookies") or None
            elif m.get("id") == 3:
                new = (m.get("result") or {}).get("cookies")
                if new:                                    # 新 API 有货则覆盖
                    cks = new
                break
    finally:
        try:
            ws.close()
        except Exception:                                  # noqa: BLE001
            pass
    keep = {c["name"]: c["value"] for c in (cks or [])
            if "51cto.com" in (c.get("domain") or "") and c.get("name")}
    if not keep:
        raise RuntimeError("9333 未取得 51cto.com 登录 cookie（登录态失效？）")
    return keep


def cookie_header(cookies):
    return "; ".join("%s=%s" % (k, v) for k, v in (cookies or {}).items())


# ------------------------------------------------------------------ 纯 HTTP 读
def read_list(ck, timeout=20, opener=None):
    """POST 创作中心文章列表。返回 {ok, items, err, status}。"""
    if not ck:
        return {"ok": False, "items": [], "err": "无 cookie", "status": 0}
    data = urllib.parse.urlencode(
        {"data": json.dumps(LIST_DATA, separators=(",", ":"))}).encode()
    req = urllib.request.Request(API_LIST, data=data, headers={
        "User-Agent": UA, "Referer": MANAGER,
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Accept": "*/*", "Cookie": ck})
    try:
        st, txt = _read_http(req, timeout=timeout, opener=opener)
    except Exception as e:                                 # noqa: BLE001
        return {"ok": False, "items": [], "err": "%s: %s" % (type(e).__name__, e),
                "status": 0}
    try:
        d = json.loads(txt)
    except ValueError as e:
        return {"ok": False, "items": [], "err": "JSON 解析失败 %s" % e,
                "status": st}
    if d.get("status") != 1:
        return {"ok": False, "items": [],
                "err": "status=%r msg=%r" % (d.get("status"), d.get("msg")),
                "status": st}
    items = (d.get("data") or {}).get("list") or []
    if not isinstance(items, list):
        return {"ok": False, "items": [],
                "err": "列表结构异常：data.list 非 list", "status": st}
    return {"ok": True, "items": items, "err": "", "status": st}


def read_manager(ck, timeout=20, opener=None):
    """GET 创作中心 manager 页，解析 SSR 五类计数。返回 {ok, counts, err}。"""
    if not ck:
        return {"ok": False, "counts": {}, "err": "无 cookie"}
    req = urllib.request.Request(MANAGER, headers={
        "User-Agent": UA, "Cookie": ck, "Accept": "text/html"})
    try:
        st, html = _read_http(req, timeout=timeout, opener=opener)
    except Exception as e:                                 # noqa: BLE001
        return {"ok": False, "counts": {}, "err": "%s: %s" % (type(e).__name__, e)}
    if st != 200 or _is_challenge(html):
        return {"ok": False, "counts": {},
                "err": "manager status=%s / 命中挑战页" % st}
    m = COUNT_RE.search(re.sub(r"<[^>]+>", "", html))
    if not m:
        return {"ok": False, "counts": {},
                "err": "manager 未解析到五类计数（登录态失效或改版？）"}
    counts = dict(zip(COUNT_KEYS, [int(x) for x in m.groups()]))
    return {"ok": True, "counts": counts, "err": ""}


def read(ck=None, port=None, opener=None, harvest=True):
    """一次读齐列表 + 计数（不占用浏览器 tab）。

    `ck` 可传现成的 Cookie 头；缺省时经 `harvest_cookies()` 从 9333 取。
    返回 {ok, items, counts, err, manual}：`manual=True` 表示登录态/挑战页问题，
    应报「需人工」而不是「仍审核」。
    """
    if ck is None:
        if not harvest:
            return {"ok": False, "items": [], "counts": {},
                    "err": "未提供 cookie 且禁止采集", "manual": True}
        try:
            ck = cookie_header(harvest_cookies(port=port, opener=opener))
        except Exception as e:                             # noqa: BLE001
            return {"ok": False, "items": [], "counts": {},
                    "err": "采集 cookie 失败：%s: %s" % (type(e).__name__, e),
                    "manual": True}
    li = read_list(ck, opener=opener)
    mg = read_manager(ck, opener=opener)
    err = "；".join(x for x in (li["err"], mg["err"]) if x)
    ok = bool(li["ok"] and mg["ok"])
    manual = bool(not ok and ("登录" in err or "请先登录" in err
                              or "挑战" in err or "cookie" in err.lower()))
    return {"ok": ok, "items": li["items"], "counts": mg["counts"],
            "err": err, "manual": manual}


# ------------------------------------------------------------------ 字段辅助判态
def _truthy(v):
    return str(v).strip().lower() in ("1", "true", "yes", "y")


def item_state(item):
    """用 `type` / `is_hide` 辅助判断单条列表项状态（不改判据主体）。

    已确认语义：`is_hide` 0=公开、1=私密/隐藏；`type` 是列表筛选/内容类型字段，
    当它带出明确的非公开字面量（private/hidden/draft/pending/rejected）时拦下，
    其余只作佐证写进 detail，**不臆测数字 type 的审核含义**。
    """
    item = item or {}
    if _truthy(item.get("is_hide")):
        return "hidden", "is_hide=%r（私密/隐藏）" % item.get("is_hide")
    for k in ("status", "audit_status", "state"):
        v = item.get(k)
        if isinstance(v, str) and any(
                w in v for w in ("待审核", "审核中", "未通过", "驳回")):
            return "pending", "%s=%r" % (k, v)
    t = item.get("type")
    if isinstance(t, str):
        tl = t.strip().lower()
        if tl in ("private", "hidden", "draft", "pending", "rejected"):
            return "pending", "type=%r（非公开）" % t
        if any(w in t for w in ("待审核", "未通过", "私密")):
            return "pending", "type=%r（非公开）" % t
    is_hide = item.get("is_hide", 0)
    return "public", "type=%r is_hide=%r" % (t, is_hide)


def item_url(item, fallback_rid=""):
    rid = str((item or {}).get("blog_id") or (item or {}).get("id")
              or fallback_rid or "")
    if not rid:
        return ""
    u = (item or {}).get("url") or (item or {}).get("blog_url") or ""
    if u.startswith("http"):
        return u
    return "https://blog.51cto.com/u_%s/%s" % (BLOG_UID, rid)


def judge(title, snap=None):
    """纯函数：审核态 → published 判据。

    `snap` 可注入 `read()` 的返回，便于单测不联网。返回
    {ok, state, detail, remote_id, url, counts, manual}；
    `state` ∈ {published, auditing, manual}。
    """
    snap = snap if snap is not None else read()
    if not snap.get("ok"):
        return {"ok": False, "state": "manual" if snap.get("manual") else "auditing",
                "detail": "51CTO 后台读失败：%s" % (snap.get("err") or "无证据"),
                "remote_id": "", "url": "", "counts": snap.get("counts") or {},
                "manual": bool(snap.get("manual"))}
    counts = snap.get("counts") or {}
    title = (title or "").strip()
    if not title:
        return {"ok": False, "state": "manual",
                "detail": "台账与稿件均无标题，无法按标题认亲",
                "remote_id": "", "url": "", "counts": counts, "manual": True}
    c = counts.get("待审核", -1)
    r = counts.get("未通过", -1)
    if c != 0 or r != 0:
        return {"ok": False, "state": "auditing", "manual": False,
                "detail": "51CTO 计数 待审核=%r 未通过=%r（非零⇒不推进）" % (c, r),
                "remote_id": "", "url": "", "counts": counts}
    from title_match import title_match
    cand = [it for it in (snap.get("items") or [])
            if title_match((it or {}).get("title") or "", title)]
    if len(cand) != 1:
        st = "manual" if len(cand) > 1 else "auditing"
        return {"ok": False, "state": st, "manual": st == "manual",
                "detail": "51CTO 公开列表标题命中 %d 条（需唯一命中）" % len(cand),
                "remote_id": "", "url": "", "counts": counts}
    item = cand[0]
    aux, note = item_state(item)
    if aux != "public":
        return {"ok": False, "state": "auditing", "manual": False,
                "detail": "51CTO 列表项辅助判态 %s：%s ⇒ 不推进" % (aux, note),
                "remote_id": "", "url": "", "counts": counts}
    rid = str(item.get("blog_id") or item.get("id") or "")
    return {"ok": True, "state": "published", "manual": False,
            "detail": "51CTO 创作中心纯 HTTP 读：标题唯一命中 %s、待审核=0、"
                      "未通过=0、公开=%s、%s（匿名页 EdgeOne 挑战不作判据）"
                      % (rid, counts.get("公开"), note),
            "remote_id": rid, "url": item_url(item), "counts": counts}


def main(argv=None):
    ap = argparse.ArgumentParser(description="51CTO 创作中心纯 HTTP 读（只读）")
    ap.add_argument("--json", action="store_true", help="输出机器可读摘要")
    ap.add_argument("--port", type=int, default=PORT, help="cookie 来源 CDP 端口")
    a = ap.parse_args(argv)

    snap = read(port=a.port)
    if a.json:
        print(json.dumps({
            "ok": snap["ok"], "manual": snap["manual"], "err": snap["err"],
            "counts": snap["counts"], "titles": [x.get("title") for x in snap["items"]],
        }, ensure_ascii=False, indent=2))
    else:
        print("51CTO 后台 HTTP 读：%s" % ("OK" if snap["ok"] else "FAIL"))
        print("  计数：%s" % snap["counts"])
        print("  文章：%d 条" % len(snap["items"]))
        for it in snap["items"][:12]:
            print("    %-10s %-8s %s" % (it.get("blog_id"),
                                        item_state(it)[0], it.get("title")))
        if snap["err"]:
            print("  错误：%s" % snap["err"])
    return 0 if snap["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
