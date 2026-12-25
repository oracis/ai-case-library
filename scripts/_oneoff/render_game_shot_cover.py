#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「真实游戏截图 + 案例专属标题」渲染成横版封面（红线 #38 / 判据 C）。

为什么新增这个渲染器（2026-12-25）
--------------------------------
`toutiao_publish.tt_cover_html()` 原本只画「纯色底 + 右上圆弧 + 居中文字」，
游戏仓 ep-013~018 的 cover.png 与案例库 170 张图因此全被判据 C 拦为同模板
占位图。本脚本给 `tt_cover_html()` 传 `cover_image`，走同一套离屏 Chrome
渲染链，但背景换成该游戏的真实截图，叠渐变遮罩保证压字可读：

  · 画面 = 该游戏真实截图（案例专属，非通用几何/同模板）
  · 文字 = 案例库单一源标题 + 游戏仓 cover_desc
  · 产物 = 3840x2160（scale=2），超 5MB 自动用 scale_preview 缩到 1920 宽
  · 落盘后必过 publish_guard.is_placeholder_cover()，命中即删并报错

用法（稳定名，不写日期）：
    python -X utf8 scripts/_oneoff/render_game_shot_cover.py \
        --slug ep-013-0-a-d --image tmp/game-shots/0ad.png \
        --out D:/open-source-games/content/ep-013-0-a-d/cover.png
"""
import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

import publish_guard as PG          # noqa: E402
import toutiao_publish as TT        # noqa: E402
import wechat_cover_render as WCR   # noqa: E402
from scale_preview import scale     # noqa: E402

GAMES = "D:/open-source-games"
TITLES = os.path.join(ROOT, "data", "toutiao_titles.json")
MAX_BYTES = 5 * 1024 * 1024


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("不是 PNG：%s" % path)
    return struct.unpack(">II", head[16:24])


def case_meta(slug):
    meta = json.load(open(os.path.join(GAMES, "content", slug, "meta.json"),
                          encoding="utf-8"))
    titles = json.load(open(TITLES, encoding="utf-8"))
    key = slug if slug.startswith("ext-") else "ext-" + slug
    t = titles.get(key)
    name = t.get("title") if isinstance(t, dict) else t
    return {"id": key, "name": name or meta.get("title", slug),
            "cover_desc": meta.get("cover_desc", "")}


def render(c, out_path, scale_factor=2, tall=False):
    old_w, old_h = TT.TT_COVER_W, TT.TT_COVER_H
    if tall:
        TT.TT_COVER_W, TT.TT_COVER_H = 1080, 1440
    try:
        html = TT.tt_cover_html(c)
    finally:
        TT.TT_COVER_W, TT.TT_COVER_H = old_w, old_h
    tmp = tempfile.mkdtemp(prefix="gameshot_")
    hp = os.path.join(tmp, "cover.html")
    with open(hp, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    cmd = [WCR.pick_chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--force-device-scale-factor=%d" % scale_factor,
           "--window-size=%d,%d" % (old_w if not tall else 1080,
                                    old_h if not tall else 1440),
           "--screenshot=" + out_path,
           "file:///" + hp.replace("\\", "/").lstrip("/")]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not os.path.isfile(out_path):
        raise SystemExit("Chrome 没出图：%s\n%s" % (r.returncode, (r.stderr or "")[-300:]))
    return png_size(out_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True, help="游戏仓期号，如 ep-013-0-a-d")
    ap.add_argument("--image", required=True, help="该游戏真实截图路径")
    ap.add_argument("--out", required=True, help="输出 PNG 路径")
    ap.add_argument("--scale", type=int, default=0, help="Chrome device scale factor（默认横版2/竖版1）")
    ap.add_argument("--tall", action="store_true", help="1080x1440 竖版小红书卡")
    a = ap.parse_args()
    scale_factor = a.scale or (1 if a.tall else 2)

    img = os.path.abspath(a.image)
    if not os.path.isfile(img):
        raise SystemExit("截图不存在：%s" % img)
    c = case_meta(a.slug)
    c["cover_image"] = img
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    w, h = render(c, out, scale_factor, tall=a.tall)
    if os.path.getsize(out) > MAX_BYTES:
        small = out + ".small.png"
        scale(out, small, 1920)
        shutil.move(small, out)
        w, h = png_size(out)
    if PG.is_placeholder_cover(out):
        os.unlink(out)
        raise SystemExit("FAIL 命中占位图判据，已删除：%s" % out)
    stats = PG._png_idat_stats(out)
    print("OK %s | %dx%d | %.2f MB | name=%s | desc=%s | ratio=%.5f uniq=%d"
          % (out, w, h, os.path.getsize(out) / 1048576.0, c["name"],
             c["cover_desc"], stats[3], stats[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
