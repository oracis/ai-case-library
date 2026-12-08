#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性：把 harperai 平台草稿正文按台账裁定修正（2026-12-08）。

问题：FIFO 队首 harperai（appmsgid=100000415）旧草稿带四处硬伤：
  1) 副标题「MRR 为 $6,232.07」——被台账 corrections 否定的旧值；
  2) 「定价：$267,000」——台账无依据（挂牌是 $199,000 / 2.3x）；
  3) 「Stripe 网关实测」——台账 metric_note 记的是支付网关 API 直读，不写具体家；
  4) 两条内部核验注记混进正文（被抄错的说法 / 实际情况）；
  并且缺数据时点行。用户 2026-12-08 裁定「按台账裁定修全」。

做法：读本地已修正的 out/articles/harperai.html，走 wp._set_body（官方 API
优先，自带 editor_ui_residue 闸）整篇替换草稿正文，点「保存为草稿」，再独立
回读平台正文断言新值命中、旧值清零。只改正文，不新建草稿、不动封面/原创。

用法（必须在起好 9222 headed 的同一条命令内跑）：
    python scripts/_oneoff/fix_wechat_harper_body_20261208.py --dry
    python scripts/_oneoff/fix_wechat_harper_body_20261208.py --go
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "all_proxy", "ALL_PROXY", "ftp_proxy", "FTP_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402

AID = "100000415"
TITLE = "把英国公开抵押记录连成一张网，然后卖给贷款经纪"
HTML = os.path.join(ROOT, "out", "articles", "harperai.html")

MUST_HAVE = ["数据时点", "支付网关实测", "把公开抵押记录连成一张网"]
MUST_GONE = ["6,232", "267,000", "7,138", "Stripe 网关", "被抄错", "实际情况"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--port", type=int, default=9222)
    args = ap.parse_args()
    if not (args.dry or args.go):
        raise SystemExit("需 --dry 或 --go")

    html = open(HTML, encoding="utf-8", newline="").read()
    for bad in MUST_GONE:
        if bad in html:
            raise SystemExit("本地 html 仍含旧值 %r，先修本地" % bad)
    for good in MUST_HAVE:
        if good not in html:
            raise SystemExit("本地 html 缺新值 %r" % good)
    print("[precheck] 本地 html 干净：%d 字节，新值齐全、旧值清零" % len(html))
    if args.dry:
        print("[dry] 不会写平台草稿")
        return 0

    cdp = wp.CDP(args.port)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("✗ 拿不到 token")
    tid = wp._open_draft_editor(cdp, AID, tok, timeout=45, strict=True)
    print("[editor] 已打开草稿 %s" % AID)

    r = wp._set_body(cdp, html)
    print("[set_body] %s" % r)
    rs = str(r)
    if rs.startswith(("POLLUTED:", "GUARD_UNAVAILABLE:")):
        wp.cdp_close(cdp, tid) if hasattr(wp, "cdp_close") else cdp.close_target(tid)
        raise SystemExit("✗ 拒绝写入：脏正文 %s" % rs)
    if not (rs.startswith("API_OK:") or rs.startswith("FALLBACK_OK:")):
        cdp.close_target(tid)
        raise SystemExit("✗ 正文注入失败：%s" % rs)

    rc = wp._click_by_text(cdp, "保存为草稿")
    if not (isinstance(rc, str) and rc.startswith("CLICKED")):
        cdp.close_target(tid)
        raise SystemExit("✗ 保存点击失败：%s" % rc)
    saved = False
    for _ in range(20):
        time.sleep(1)
        if "appmsgid=" in (wp._tab_url(cdp, tid) or ""):
            saved = True
            break
    print("[save] %s" % ("OK" if saved else "超时"))
    try:
        cdp.close_target(tid)
    except Exception:
        pass
    if not saved:
        raise SystemExit("✗ 保存超时，请回读草稿箱核实，勿重跑")

    # 独立回读：重开编辑页读平台正文（不复用发布进程的任何状态）
    time.sleep(2)
    cdp2 = wp.CDP(args.port)
    _t2, tok2 = wp._connect_mp(cdp2)
    body = wp.read_draft_body(cdp2, tok2, AID, expect_title=TITLE)
    got = body or ""
    print("[readback] 平台正文 %d 字" % len(got))
    for good in MUST_HAVE:
        if good not in got:
            raise SystemExit("✗ 回读缺新值 %r" % good)
    for bad in MUST_GONE:
        if bad in got:
            raise SystemExit("✗ 回读仍含旧值 %r" % bad)
    print("✓ 双回读通过：新值齐全、旧值清零，草稿正文已按台账裁定修正")
    return 0


if __name__ == "__main__":
    sys.exit(main())
