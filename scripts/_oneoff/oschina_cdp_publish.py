#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开源中国 / 思否 / 51CTO 草稿页 CDP 操作（专用调试 profile，登录态落盘复用）。

用法：
  python -X utf8 scripts/_oneoff/oschina_cdp_publish.py --mode login
      → 起专用 Chrome 窗口（端口 9333）并打开三家登录页，等待人工登录一次；
        登录态落盘在 PROFILE，后续命令复用同一 profile，不用再登。
  python -X utf8 scripts/_oneoff/oschina_cdp_publish.py --mode probe
      → 复用 9333（若未起则起）探测草稿页 DOM / 式样，写 tmp/oschina_probe.json。
  python -X utf8 scripts/_oneoff/oschina_cdp_publish.py --mode publish
      → 探测后置发布（未验真前不点按钮）。
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from juejin_publish import _CDP      # noqa: E402

PORT = 9333
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PROFILE = os.path.join(os.environ["USERPROFILE"], "chrome-oschina-profile")
DRAFT_URL = "https://my.oschina.net/u/9772446/blog/ai-write/draft/3389009"
LOGIN_URLS = [
    DRAFT_URL,
    "https://segmentfault.com/write",
    "https://51cto.com/",
]
PROBE_OUT = os.path.join(ROOT, "tmp", "oschina_probe.json")
DOMAINS = ("oschina.net", "segmentfault.com", "51cto.com")

PROBE_JS = r"""
JSON.stringify({
  url: location.href,
  title: document.title,
  ready: document.readyState,
  textLen: (document.body.innerText || '').length,
  head: (document.body.innerText || '').slice(0, 800),
  fileInputs: document.querySelectorAll('input[type=file]').length,
  inputs: [...document.querySelectorAll('input,textarea')]
    .map(e => ({tag:e.tagName, type:e.type, ph:e.placeholder||'', name:e.name||'',
                id:e.id||'', val:(e.value||'').slice(0,60)})).slice(0,25),
  editables: [...document.querySelectorAll('[contenteditable=true]')]
    .map(e => ({cls:String(e.className||''), id:e.id||'', len:(e.innerText||'').length})).slice(0,10),
  buttons: [...document.querySelectorAll('button,[role=button],a.btn')]
    .map(b => ({t:(b.textContent||'').trim().replace(/\s+/g,' ').slice(0,40),
                cls:String(b.className||'').slice(0,60), id:b.id||''}))
    .filter(b => b.t && b.t.length <= 30).slice(0,80),
  imgs: [...document.querySelectorAll('img')]
    .map(i => ({src:(i.src||'').slice(0,120), alt:i.alt||'', cls:String(i.className||'').slice(0,50)}))
    .slice(0,20),
  structure: {
    h1: document.querySelectorAll('h1').length,
    h2: document.querySelectorAll('h2').length,
    h3: document.querySelectorAll('h3').length,
    pre: document.querySelectorAll('pre').length,
    code: document.querySelectorAll('code').length,
    table: document.querySelectorAll('table').length,
    img: document.querySelectorAll('img').length,
    blockquote: document.querySelectorAll('blockquote').length,
    visibleComment: /&lt;!--|调性体检/.test(document.body.innerText || '')
  },
  bodyText: (document.body.innerText || '').slice(0, 3000)
})
"""


def clear_proxy():
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
              "ALL_PROXY", "all_proxy"):
        os.environ.pop(k, None)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"


def cdp_alive(port=PORT):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        op.open("http://127.0.0.1:%d/json/version" % port, timeout=1).read()
        return True
    except Exception:
        return False


def start_chrome(urls):
    clear_proxy()
    args = [CHROME, "--remote-debugging-port=%d" % PORT,
            "--user-data-dir=" + PROFILE, "--no-first-run",
            "--no-default-browser-check", "--no-proxy-server",
            "--window-size=1440,900"] + list(urls)
    p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        if cdp_alive():
            print("CDP ready on", PORT, flush=True)
            return p
        time.sleep(0.5)
    raise SystemExit("CDP 没起来")


def domain_cookie_counts(cdp):
    """页面级 Network.getAllCookies（browser target 上 Chrome 159 返回空）。"""
    if cdp.ws is None:
        cdp.send_browser("Network.enable")
        cdp.open(LOGIN_URLS[0])
    cdp.send("Network.enable")
    r = cdp.send("Network.getAllCookies")
    items = (r.get("result") or {}).get("cookies") or []
    return {d: sum(1 for c in items if d in (c.get("domain") or ""))
            for d in DOMAINS}


def wait_dom(cdp):
    info = {}
    for i in range(80):
        d = cdp.eval(PROBE_JS)
        try:
            info = json.loads(d) if isinstance(d, str) else (d or {})
        except Exception:
            info = {}
        if i % 10 == 0:
            print("poll", i, "url:", info.get("url"), "title:", info.get("title"),
                  "textLen:", info.get("textLen"), flush=True)
        if (info.get("ready") == "complete" and info.get("textLen", 0) > 100
                and "/draft/" in (info.get("url") or "")):
            print("DOM ready at poll", i, flush=True)
            return info
        if i == 30 and "/draft/" not in (info.get("url") or ""):
            print("WARN: 未进入草稿页，当前 url:", info.get("url"), flush=True)
            break
        time.sleep(0.5)
    return info


def do_login(args):
    if not cdp_alive():
        start_chrome(LOGIN_URLS)
    else:
        print("复用已在运行的 CDP 端口", PORT, flush=True)
    cdp = _CDP(PORT)
    try:
        deadline = time.time() + args.wait
        last = None
        ready_since = None
        while time.time() < deadline:
            try:
                cnt = domain_cookie_counts(cdp)
            except Exception as e:
                print("cookie poll err:", str(e)[:120], flush=True)
                cnt = None
            if cnt != last:
                print("cookies:", cnt, flush=True)
                last = cnt
            if cnt and all(cnt.values()):
                if ready_since is None:
                    ready_since = time.time()
                    print("三家登录态均检测到，保持窗口供后续 CDP 接管", flush=True)
                # 登录完成后继续保活，直到外部命令用完或 wait 到期
            time.sleep(10)
        print("login window wait finished", flush=True)
    finally:
        cdp.close()


def do_probe(args):
    if not cdp_alive():
        proc = start_chrome([DRAFT_URL])
    else:
        proc = None
    cdp = _CDP(PORT)
    try:
        cdp.open(DRAFT_URL)
        print("cookies:", domain_cookie_counts(cdp), flush=True)
        info = wait_dom(cdp)
        os.makedirs(os.path.dirname(PROBE_OUT), exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8", newline="") as f:
            json.dump(info, f, ensure_ascii=False, indent=1)
        print(json.dumps(info, ensure_ascii=False, indent=1), flush=True)
        if args.mode == "publish":
            print("PUBLISH_STEP_NOT_READY", flush=True)
    finally:
        cdp.close()
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["login", "probe", "publish"], default="probe")
    ap.add_argument("--wait", type=int, default=1800)
    args = ap.parse_args()
    if args.mode == "login":
        do_login(args)
    else:
        do_probe(args)


if __name__ == "__main__":
    main()
