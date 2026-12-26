#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云草稿箱删重复稿（真实鼠标点卡片「删除」+ 文案确认弹窗）。

背景（2026-12-26）：腾讯云 CodeMirror「导入MD」字数收敛后，一次建稿流程
在 1 秒内落了两条内容完全一致的草稿（370090 / 370090+1）。`tc_manage.py`
只管已发布文章的删除，草稿箱的卡片 href 是 `write-new?draftId=<id>`。

用法：
  python scripts/_oneoff/tc_delete_draft.py <draftId> [--dry]
"""
import argparse
import json
import sys
import time

ROOT = __file__.rsplit("/scripts/", 1)[0] if "/scripts/" in __file__ else \
    __file__.rsplit("\\scripts\\", 1)[0]
sys.path.insert(0, ROOT + "/scripts")

import ui_wait as W                                           # noqa: E402
from juejin_publish import _CDP                                # noqa: E402

URL = "https://cloud.tencent.com/developer/creator/article?type=draft"

POS_JS = r"""
JSON.stringify((function(id){
  const a = [...document.querySelectorAll('a[href*="draftId=' + id + '"]')]
    .filter(e => e.offsetParent !== null)[0];
  if (!a) return {err: 'no-link'};
  let box = a;
  for (let i = 0; i < 8 && box.parentElement; i++) {
    box = box.parentElement;
    if (/删除/.test(box.textContent || '')) break;
  }
  const del = [...box.querySelectorAll('span.cdc-svg-icon-con')]
    .filter(e => e.offsetParent !== null && (e.textContent || '').trim() === '删除')[0];
  if (!del) return {err: 'no-del-btn'};
  const r = del.getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2,
          title: (a.textContent || '').trim().slice(0, 60)};
})(__ID__))
"""

CONFIRM_JS = r"""
JSON.stringify((function(){
  return [...document.querySelectorAll('button, span.cdc-btn, a')]
    .filter(e => e.offsetParent !== null
      && /^(确定删除|确定|确认)$/.test((e.textContent || '').trim()))
    .map(e => { const r = e.getBoundingClientRect();
      return {txt: (e.textContent || '').trim(),
              x: r.x + r.width / 2, y: r.y + r.height / 2,
              w: Math.round(r.width)}; });
})())
"""

EXISTS_JS = ("String(!![...document.querySelectorAll('a[href*=\"draftId=__ID__\"]')]"
             ".filter(e => e.offsetParent !== null).length)")


def click(cdp, x, y):
    for tp in ("mouseMoved", "mousePressed", "mouseReleased"):
        cdp.send("Input.dispatchMouseEvent",
                 {"type": tp, "x": x, "y": y, "button": "left", "clickCount": 1})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("draft_id")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    cdp = _CDP(9228)
    tid = cdp.open(URL)
    try:
        W.wait_js(cdp, "!!document.querySelector('a[href*=\"draftId=\"]')",
                  12.0, gap=0.25)
        pos = json.loads(cdp.eval(POS_JS.replace("__ID__", a.draft_id)) or "{}")
        if "err" in pos:
            print("✗ %s" % pos["err"])
            return 1
        print("目标：draftId=%s ｜ %s" % (a.draft_id, pos["title"]))
        if a.dry:
            print("（预演，未点击）")
            return 0
        click(cdp, pos["x"], pos["y"])
        W.wait_until(lambda: any(b["w"] > 20
                                 for b in json.loads(cdp.eval(CONFIRM_JS) or "[]")),
                     2.0, gap=0.15)
        btns = [b for b in json.loads(cdp.eval(CONFIRM_JS) or "[]") if b["w"] > 20]
        if not btns:
            print("✗ 没弹确认框，未删除")
            return 1
        print("  确认按钮：%s" % btns[0]["txt"])
        click(cdp, btns[0]["x"], btns[0]["y"])
        W.wait_until(lambda: str(cdp.eval(
            EXISTS_JS.replace("__ID__", a.draft_id))) != "true", 4.0, gap=0.2)
        still = cdp.eval(EXISTS_JS.replace("__ID__", a.draft_id))
        print("  回读卡片存在：%s" % still)
        return 0 if still != "true" else 1
    finally:
        try:
            cdp.send_browser("Target.closeTarget", {"targetId": tid})
        finally:
            cdp.close()


if __name__ == "__main__":
    sys.exit(main())
