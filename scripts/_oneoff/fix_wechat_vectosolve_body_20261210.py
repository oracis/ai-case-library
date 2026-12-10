# -*- coding: utf-8 -*-
"""一次性：把 VectoSolve 平台草稿正文按干净本地稿整篇替换（2026-12-10）。

问题：FIFO 队首 VectoSolve（appmsgid=100000432）平台草稿正文是旧版，
混进内部核验注记（corrections / 这批候选 / 要价不是收入）⇒ 形态闸拦下。
按 11-08 裁定在旧稿上改稿，不另起新稿、不跳下一条。

做法：读干净的 out/articles/vectosolve.html，走 wp._set_body（官方 API，
自带 editor_ui_residue 闸）整篇替换草稿正文，点「保存为草稿」，再独立回读
平台正文断言新值命中、旧注记清零。只改正文，不新建草稿、不动封面/标题。

用法（必须在起好 9222 headed 的同一条命令内跑）：
    python scripts/_oneoff/fix_wechat_vectosolve_body_20261210.py --dry
    python scripts/_oneoff/fix_wechat_vectosolve_body_20261210.py --go
"""
import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "all_proxy", "ALL_PROXY", "ftp_proxy", "FTP_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402

AID = "100000432"
TITLE = "VectoSolve"
HTML = os.path.join(ROOT, "out", "articles", "vectosolve.html")

MUST_HAVE = ["数据时点", "2026-11-24", "格式流水线", "急活"]
MUST_GONE = ["corrections", "这批候选", "要价不是收入", "这批样本", "设有不同快照"]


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
            raise SystemExit("本地 html 仍含旧注记 %r" % bad)
    for good in MUST_HAVE:
        if good not in html:
            raise SystemExit("本地 html 缺新值 %r" % good)
    print("[precheck] 本地 html 干净：%d 字节，新值齐全、旧注记清零" % len(html), flush=True)
    if args.dry:
        print("[dry] 不会写平台草稿", flush=True)
        return 0

    cdp = wp.CDP(args.port)
    _tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("✗ 拿不到 token")
    editor_tid = wp._open_draft_editor(cdp, AID, tok, timeout=45, strict=True)
    print("[editor] 已打开草稿 %s" % AID, flush=True)

    r = wp._set_body(cdp, html)
    print("[set_body] %s" % r, flush=True)
    rs = str(r)
    if rs.startswith(("POLLUTED:", "GUARD_UNAVAILABLE:")):
        raise SystemExit("✗ 拒绝写入：脏正文 %s" % rs)
    if not (rs.startswith("API_OK:") or rs.startswith("FALLBACK_OK:")):
        raise SystemExit("✗ 正文注入失败：%s" % rs)

    rc = wp._click_by_text(cdp, "保存为草稿")
    if not (isinstance(rc, str) and rc.startswith("CLICKED")):
        print("[save] 保存按钮点击返回 %r（继续回读确认）" % rc, flush=True)
    import time
    time.sleep(2)

    # 独立回读平台正文
    body = wp.read_draft_body(cdp, tok, AID, expect_title=TITLE, timeout=45)
    text = re.sub(r"<[^>]+>", "", body)
    miss = [g for g in MUST_HAVE if g not in text]
    leftover = [b for b in MUST_GONE if b in text]
    print("[verify] 平台正文 %d 字，缺新值=%s，旧注记残留=%s" % (len(text), miss, leftover), flush=True)
    if miss or leftover:
        raise SystemExit("✗ 双回读失败：新值不全或旧注记未清")
    print("[OK] VectoSolve 平台草稿正文已替换为干净稿，可继续 FIFO 发表", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
