#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""等阿里云文章复审结束、编辑页解禁后，原地修复被截断的简介并双回读。

用法：
    python -X utf8 scripts/_oneoff/aliyun_abstract_wait.py --aid 1805549 \
        --abstract "..." --expect-desc "按月订阅交付" --poll-wait 3600 --captcha-wait 900

背景：阿里云发表后可能进入「内容审核中，暂不支持编辑」，此时匿名公开页已 200
但编辑页禁用。硬点发布只会提交旧内容、刷新 last-modified，简介不变。
所以先只读轮询编辑页解禁，再调 aliyun_set_abstract.py（滑块人工拖）。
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
from cdp_core import CDP                                      # noqa: E402
import aliyun_set_abstract as A                                # noqa: E402

PORT = 9228
EDIT_JS = """(() => {
  const b=[...document.querySelectorAll('button')].find(e=>(e.textContent||'').trim()==='发布文章');
  return JSON.stringify({banner:document.body.innerText.includes('内容审核中，暂不支持编辑'),
    pubDis:b?b.disabled:null,
    titleDis:(document.querySelector('#title')||{}).disabled===true});
})()"""


def find_edit_tab():
    c = CDP(PORT)
    for t in c.list_targets():
        if t.get("type") == "page" and "publish=" in t.get("url", ""):
            return c, t["id"]
    return c, None


def editable(c, tid):
    c.connect_target(tid)
    c.send("Page.reload", {"ignoreCache": True})
    time.sleep(6)
    try:
        d = json.loads(c.eval(EDIT_JS))
    except Exception:
        return False, "页面未就绪"
    ok = (not d.get("banner")) and (not d.get("pubDis")) and (not d.get("titleDis"))
    return ok, json.dumps(d, ensure_ascii=False)


def public_desc(aid):
    url = "https://developer.aliyun.com/article/%s" % aid
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    r = op.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                timeout=20)
    raw = r.read()
    if r.headers.get("Content-Encoding") == "gzip":
        import gzip
        raw = gzip.decompress(raw)
    return A.parse_public_desc(raw.decode("utf-8", "replace"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True)
    ap.add_argument("--abstract", required=True)
    ap.add_argument("--expect-desc", required=True)
    ap.add_argument("--poll-wait", type=int, default=3600)
    ap.add_argument("--captcha-wait", type=int, default=900)
    ap.add_argument("--interval", type=int, default=60)
    args = ap.parse_args()

    deadline = time.time() + args.poll_wait
    c, tid = find_edit_tab()
    if not tid:
        raise SystemExit("✗ 9228 未找到 publish= 编辑页，请先打开编辑页")
    print("[wait] 等编辑页解禁（最多 %ds，每 %ds 只读刷新）" %
          (args.poll_wait, args.interval), flush=True)
    while True:
        ok, info = editable(c, tid)
        print("[poll] editable=%s %s" % (ok, info), flush=True)
        if ok:
            break
        if time.time() > deadline:
            raise SystemExit("TIMEOUT: 编辑页仍审核中，简介未改")
        time.sleep(args.interval)

    cmd = [sys.executable, "-X", "utf8",
           os.path.join(ROOT, "scripts", "aliyun_set_abstract.py"),
           "--aid", args.aid, "--abstract", args.abstract,
           "--expect-desc", args.expect_desc,
           "--captcha-wait", str(args.captcha_wait)]
    rc = subprocess.call(cmd)
    if rc != 0:
        raise SystemExit(rc)
    desc, lm = public_desc(args.aid)
    print("[verify] desc_len=%d desc=%s lastmod=%s" % (len(desc), desc, lm), flush=True)
    if args.expect_desc not in desc:
        raise SystemExit("✗ 公开页简介仍未命中 %r" % args.expect_desc)
    print("[OK] 简介已原地修复并公开页回读通过", flush=True)


if __name__ == "__main__":
    main()
