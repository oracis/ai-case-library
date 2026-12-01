#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立回读腾讯云草稿 355125（aesty 2026-12-01）——打开草稿编辑页读正文。

判据：标题命中 + 正文首段/末段特征命中（不是脚本自报的「导入MD 已载入」）。
同一条命令内起 9228 + 回读，避免本机后台进程被回收。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)

DRAFT = "355125"
TITLE = "跳过衣物数字化的搭配服务：输入约束转移后的设计取舍"
FIRST = "把公开可核实的形态当作一组工程约束来看"
LAST = "本文只讨论公开可核实的形态"


def main():
    os.environ["NO_PROXY"] = "*"
    import yun_draft_cdp as Y
    import yun_cdp as C

    proc, cdp = Y._connect()
    print("[cdp] %s" % ("复用常驻" if proc is None else "本次新起"), flush=True)
    url = "https://cloud.tencent.com/developer/article/write-new?draftId=" + DRAFT
    C.open_page(cdp, url, settle=6)
    js = """JSON.stringify({
      url: location.href,
      title: (document.querySelector('textarea[placeholder*=标题]')||{}).value
             || (document.querySelector('#title')||{}).value || '',
      body: (document.querySelector('.cm-content')||{}).innerText || '',
      bodyLen: ((document.querySelector('.cm-content')||{}).innerText||'').length
    })"""
    r = cdp.eval(js)
    import json
    d = json.loads(r) if isinstance(r, str) else r
    body = d.get("body") or ""
    print("[回读] url=%s" % d.get("url"), flush=True)
    print("[回读] title=%s (%d字)" % (d.get("title"), len(d.get("title") or "")), flush=True)
    print("[回读] body=%d字" % len(body), flush=True)
    print("[回读] 首段命中=%s 末段命中=%s" %
          (FIRST in body, LAST in body), flush=True)
    ok = (TITLE[:12] in (d.get("title") or "")) and (FIRST in body) and (LAST in body)
    print("[判定] %s" % ("PASS 草稿是新稿" if ok else "FAIL 草稿不是新稿，禁止发表"), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
