# -*- coding: utf-8 -*-
"""改头条已发布文章 0 A.D.（gid=7717510913762378259）的正文：674 字薄稿→2073 字厚稿。
2026-12-10 用户要求「薄稿重写，不发薄稿」。

路径（复用 toutiao_retitle + tt_body_fill 的实测逻辑）：
  作品管理页点「修改」→ /graphic/publish?from=edit&pgc_id=<gid> 编辑页
  → 全选清空正文 → insertHTML 灌新正文 → 点「发布」重新提交 → 回读已发表列表
⚠ 改已发布正文会重新进审核，期间文章可能短暂不可见。

用法（必须在 9223 headed 同一条命令内跑）：
  python scripts/_oneoff/update_0ad_published_body_20261210.py --dry
  python scripts/_oneoff/update_0ad_published_body_20261210.py --go
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402
import toutiao_publish as tp  # noqa: E402
import toutiao_retitle as tr  # noqa: E402

GID = "7717510913762378259"
TARGET_TITLE = "0 A.D.，开源版帝国时代"
BODY_FILE = os.path.join(ROOT, "out", "toutiao", "ext-ep-013-0-a-d", "article.html")
SEL = json.dumps(tp.SEL["body"])

_CLEAR = """(function(){var e=document.querySelector(%s);
  if(!e) return 'noeditor';e.focus();
  var r=document.createRange();r.selectNodeContents(e);
  var s=getSelection();s.removeAllRanges();s.addRange(r);return 'selected';})(%s)"""
_READ = """(function(){var e=document.querySelector(%s);
  if(!e) return 'NOT FOUND';return JSON.stringify({text:(e.innerText||'').length});})(%s)"""


def read_len(cdp):
    raw = cdp.eval(_READ % (SEL, SEL))
    try:
        return json.loads(raw).get("text") if raw and raw.startswith("{") else None
    except ValueError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    if not (a.dry or a.go):
        raise SystemExit("需 --dry 或 --go")

    full = open(BODY_FILE, encoding="utf-8").read()
    # 剥掉第一行 h1（标题单独在标题框），灌正文
    body = full.split("\n", 1)[1] if full.startswith("<h1") else full
    want = len(re.sub(r"<[^>]+>", "", body))
    print("[precheck] 新正文 %d 字（目标标题 %s）" % (want, TARGET_TITLE), flush=True)
    assert want >= 2000, "新稿不足 2000 字"

    cdp = wp.CDP(tp.CDP_PORT)
    tid, url = tr.find_edit_tab(cdp, GID)
    if tid:
        print("[edit] 复用编辑页 %s" % url, flush=True)
    else:
        print("[edit] 作品管理点「修改」…", flush=True)
        tid = tr.open_edit_tab(cdp, GID)
        if not tid:
            raise SystemExit("✗ 打不开编辑页")
        print("[edit] 编辑页已开", flush=True)
    cdp.connect_target(tid)
    time.sleep(6)
    try:
        cdp.send("Emulation.setDeviceMetricsOverride",
                 {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    except Exception:
        pass
    time.sleep(2)

    before = read_len(cdp)
    print("[read] 改前正文 %s 字" % before, flush=True)
    if a.dry:
        print("[dry] 未改正文、未发布", flush=True)
        return 0

    # 清空 + 灌入
    if cdp.eval(_CLEAR % (SEL, SEL)) != "selected":
        raise SystemExit("✗ 正文全选失败")
    time.sleep(0.4)
    for ty in ("keyDown", "keyUp"):
        cdp.send("Input.dispatchKeyEvent", {"type": ty, "key": "a", "code": "KeyA",
                                            "modifiers": 2, "windowsVirtualKeyCode": 65})
    time.sleep(0.3)
    for ty in ("keyDown", "keyUp"):
        cdp.send("Input.dispatchKeyEvent", {"type": ty, "key": "Delete", "code": "Delete",
                                            "windowsVirtualKeyCode": 46})
    time.sleep(1)
    mid = read_len(cdp)
    print("[clear] 清空后 %s 字" % mid, flush=True)

    cdp.eval("(function(){document.querySelector(%s).focus();return 'ok';})()" % SEL)
    cdp.send("Runtime.evaluate", {
        "expression": "document.execCommand('insertHTML', false, %s)" % json.dumps(body, ensure_ascii=False),
        "returnByValue": True})
    time.sleep(3)
    after = read_len(cdp)
    print("[fill] 灌入后 %s 字（期望≈%d）" % (after, want), flush=True)
    if after is None or abs(after - want) > max(80, want // 5):
        raise SystemExit("✗ 灌入字数不符，未发布")

    # 点发布（提交修改，重新进审核）
    print("[submit] 点「发布」提交修改…", flush=True)
    ok = tr.real_click(cdp, """(()=>{var b=[...document.querySelectorAll('button')]
      .find(function(x){return (x.textContent||'').trim().replace(/\\s+/g,'')==='发布';});
      return b||null;})()""")
    if not ok:
        raise SystemExit("✗ 没找到「发布」按钮")
    for i in range(10):
        time.sleep(3)
        # 二次确认弹窗（若有）
        cdp.eval("""(function(){var b=[...document.querySelectorAll('button')]
          .find(function(x){var t=(x.textContent||'').trim();return t==='确认'||t==='确定';});
          if(b){b.click();return 'confirmed';}return 'none';})()""")
    print("[done] 已提交修改，请独立回读已发表列表 + 公开页确认", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
