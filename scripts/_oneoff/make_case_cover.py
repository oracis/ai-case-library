#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给单个 AI case 出 case 专属横版封面（稳定名复用，禁带日期）。

版式复用 `toutiao_publish.tt_cover_html()`（项目名 + 一句话介绍，不含金额），
无头 Chrome 离线渲染（同 gen_case_covers_20261201.py 手法）。产物：
  · out/toutiao/<cid>/cover.png      头条/B站封面位正统路径（3840x2160）
  · out/articles/<cid>-cover.png     四平台实际读的路径（publish_guard.cover_of）

用法：
    python -X utf8 scripts/_oneoff/make_case_cover.py --case fit-it-on --desc "把商品图变成模特上身图"
    python -X utf8 scripts/_oneoff/make_case_cover.py --case fit-it-on --desc "..." --go
"""
import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import toutiao_publish as TT    # noqa: E402
import wechat_cover_render as WCR  # noqa: E402
import publish_guard as PG      # noqa: E402


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(33)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("不是 PNG：%s" % path)
    return struct.unpack(">II", head[16:24])


def render(case, out_path):
    html = TT.tt_cover_html(case)
    tmp = tempfile.mkdtemp(prefix="cov_")
    hp = os.path.join(tmp, "cover.html")
    with open(hp, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    cmd = [WCR.pick_chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--force-device-scale-factor=2",
           "--window-size=%d,%d" % (TT.TT_COVER_W, TT.TT_COVER_H),
           "--screenshot=" + out_path,
           "file:///" + hp.replace("\\", "/").lstrip("/")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if not os.path.isfile(out_path):
        raise SystemExit("Chrome 没出图：%s\n%s" % (r.returncode, (r.stderr or "")[-300:]))
    shutil.rmtree(tmp, ignore_errors=True)
    return png_size(out_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--desc", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    cases = {c["id"]: c for c in json.load(open(
        os.path.join(ROOT, "data", "cases.json"), encoding="utf-8"))}
    c = dict(cases.get(a.case) or {})
    if not c:
        raise SystemExit("cases.json 里没有 %s" % a.case)
    ck = dict(c.get("cover_kv") or {})
    if a.desc:
        ck["desc"] = a.desc
    if a.name:
        ck["name"] = a.name
    c["cover_kv"] = ck
    desc = TT.tt_cover_desc(c)
    print("case=%s | name=%s | desc=%s" % (a.case, c.get("name"), desc))
    if not a.go:
        print("（干跑）加 --go 才落盘")
        return 0
    tt_path = os.path.join(ROOT, "out", "toutiao", a.case, "cover.png")
    art_path = os.path.join(ROOT, "out", "articles", a.case + "-cover.png")
    os.makedirs(os.path.dirname(tt_path), exist_ok=True)
    w, h = render(c, tt_path)
    shutil.copy2(tt_path, art_path)
    w2, h2 = png_size(art_path)
    ph = PG.is_placeholder_cover(art_path)
    print("落盘 %s (%dx%d) + %s (%dx%d) | 占位判据命中=%s | %.2f MB"
          % (tt_path, w, h, art_path, w2, h2, ph, os.path.getsize(art_path) / 1048576))
    return 0 if (w >= 1600 and not ph) else 1


if __name__ == "__main__":
    sys.exit(main())
