# -*- coding: utf-8 -*-
"""把公众号草稿 100000255 的内容换成 NetHack（保留草稿编号，不断档）。

用法：
    python scripts/_oneoff/swap_wx_divine_to_nethack_1203.py swap   # 灌稿+保存+回读
    python scripts/_oneoff/swap_wx_divine_to_nethack_1203.py send   # 发表（扫码）
    python scripts/_oneoff/swap_wx_divine_to_nethack_1203.py all    # 一步到位

只动这一条草稿，不新建、不删稿。发表仍走 send_one 的完整确认链。
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
          "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"

import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402

AID = "100000255"
TITLE = "游戏厅：NetHack"
ARTICLE = os.path.join(ROOT, "out", "articles", "ext-ep-006-nethack.html")


def conn():
    wp._autostart_chrome_if_needed(port=9222)
    cdp = wp.CDP(9222)
    tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("✗ 拿不到 token")
    return cdp, tid, tok


def stage_swap(cdp, tok):
    ex = wp.extract_article(ARTICLE)
    body = wp.pm_safe_body(ex["body_html"])
    print("源稿 %s ｜ 正文 %d 字" % (os.path.relpath(ARTICLE, ROOT),
                                 len(wp.strip_tags(body))))
    tid = wp._open_draft_editor(cdp, AID, tok, strict=True)
    try:
        rt = wp._set_editor(cdp, 0, TITLE, mode="text") or ""
        print("标题: %s [%s]" % (TITLE, rt.split("(")[0]))
        rb = wp._set_body(cdp, body)
        print("正文: %s" % rb)
        if not str(rb).startswith(("API_OK", "FALLBACK_OK")):
            raise SystemExit("✗ 正文没灌进去，停止（未发表）")
        time.sleep(2)
        rc = wp._click_by_text(cdp, "保存为草稿")
        saved = False
        for _ in range(30):
            time.sleep(1)
            if "appmsgid=" in (wp._tab_url(cdp, tid) or ""):
                saved = True
                break
        print("保存: %s (%s)" % ("OK" if saved else "超时", rc))
        if not saved:
            raise SystemExit("✗ 草稿未确认保存，停止（未发表）")
    finally:
        try:
            cdp.close_target(tid)
        except Exception:
            pass

    stage_check(cdp, tok)
    return 0


def stage_check(cdp, tok):
    # ⚠ 关掉草稿 tab 后原 WS 已失效，必须重新连回首页 tab 再发同步 XHR
    _home2, tok2 = wp._connect_mp(cdp)
    drafts, ok = ws.fetch_draft_remote(cdp, tok2)
    d = drafts.get(AID) or {}
    print("回读草稿 appmsgid=%s title=%r ok=%s" % (AID, d.get("title"), ok))
    if TITLE not in (d.get("title") or ""):
        raise SystemExit("✗ 服务端标题不是 NetHack，停止")
    tid = wp._open_draft_editor(cdp, AID, tok2, strict=True)
    try:
        n = wp._body_len(cdp)
        print("服务端正文长度 = %s 字" % n)
        if not isinstance(n, int) or n < 500:
            raise SystemExit("✗ 服务端正文异常，停止（未发表）")
    finally:
        try:
            cdp.close_target(tid)
        except Exception:
            pass
    return 0


def stage_send(cdp, home_tid, tok):
    # 台账位置不变（id=divine-widgets），但标题走 NetHack，不能被旧手改标题盖掉
    wp._manual_title = lambda cid: TITLE
    c = {
        "id": "divine-widgets",
        "name": TITLE,
        "one_liner": "1987 年的 Roguelike 经典：随机地牢与复杂交互模拟",
        "footer_text": "",
    }
    print("发表：沿用台账编号 divine-widgets / 草稿 %s，标题《%s》" % (AID, TITLE))
    res = wp.send_one(cdp, c, AID, tok, home_tid=home_tid,
                      notify=False, timeout=900)
    print("发表结果: %s" % json.dumps(res, ensure_ascii=False))
    return 0 if res.get("status") == "ok" else 2


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("swap", "check", "send", "all"):
        raise SystemExit("usage: ... swap|check|send|all")
    stage = sys.argv[1]
    cdp, home_tid, tok = conn()
    if stage == "check":
        stage_check(cdp, tok)
    if stage in ("swap", "all"):
        stage_swap(cdp, tok)
    if stage in ("send", "all"):
        stage_send(cdp, home_tid, tok)
    return 0


if __name__ == "__main__":
    sys.exit(main())
