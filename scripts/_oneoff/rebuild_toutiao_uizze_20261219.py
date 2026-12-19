#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 drafts/deep/uizze.md（2426字厚稿）重建为头条 article.html。

背景：headless 假成功那次用的是模板拼装薄稿（1118字），且含 meta_scrub
红线（支付网关直读）。deep 稿是干净的工程向厚稿，改用它重建产物。

用法：
    python -X utf8 scripts/_oneoff/rebuild_toutiao_uizze_20261219.py        # dry
    python -X utf8 scripts/_oneoff/rebuild_toutiao_uizze_20261219.py --yes  # 落盘
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import meta_scrub as MS          # noqa: E402
import csdn_publish as CP        # noqa: E402  md_to_html（无外壳纯标签，头条适用）
import gen_platform_md as GM     # noqa: E402  html_visible_char_count
import tt_compliance as TT       # noqa: E402

SRC = os.path.join(ROOT, "drafts", "deep", "uizze.md")
DST = os.path.join(ROOT, "out", "toutiao", "uizze", "article.html")


def main():
    yes = "--yes" in sys.argv
    md = open(SRC, encoding="utf-8").read()

    # 1) meta_scrub：碰见来源元叙述就改掉（红线 #35）
    md2, n_scrub = MS.scrub(md)
    hits = MS.scan(md2)
    print("meta_scrub 改写处数:", n_scrub, "| 余命中:", hits[:5])

    # 2) markdown → HTML 片段
    html = CP.md_to_html(md2).strip()

    # 3) 厚度闸（HTML 可见正文口径，头条 preflight 用这个）
    n = GM.html_visible_char_count(html)
    print("HTML 可见正文:", n, "字（下限 2000）")

    # 4) tt 合规闸
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False,
                                     encoding="utf-8", newline="") as f:
        f.write(html)
        tmp = f.name
    try:
        r = TT.scan(tmp) if hasattr(TT, "scan") else None
        if isinstance(r, dict):
            print("tt scan:", r.get("block"), r.get("warn"))
        elif isinstance(r, list):
            print("tt scan blocks:", len(r))
    finally:
        os.unlink(tmp)

    if n < 2000:
        print("✗ 厚度不足，拒绝落盘")
        return 1
    if hits:
        print("✗ meta_scrub 仍有命中，拒绝落盘")
        return 1
    if yes:
        with open(DST, "w", encoding="utf-8", newline="") as f:
            f.write(html)
        print("[yes] 已重建:", DST)
    else:
        print("[dry] 未落盘。加 --yes 写入。")
        print("HTML 开头:", html[:200])
    return 0


if __name__ == "__main__":
    sys.exit(main())
