"""游戏厅小红书配图：从该期专属封面裁 3:4 竖版（1080x1440），稳定名复用。

用法：
    python -X utf8 scripts/_oneoff/make_xhs_game_card.py ext-ep-006-nethack \
        out/toutiao/ext-ep-006-nethack/csdn-700w-cover.png
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from _oneoff.scale_preview import read_png, write_png  # noqa: E402
import atomicio as A  # noqa: E402
import platform_shape_guard as PSG  # noqa: E402  配图形态红线单一源

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GAMES = "D:/open-source-games"


def crop_3_4(w, h, ch, rows):
    """取中心 3:4 区域，再双线性缩放到 1080x1440。"""
    target_ratio = 3.0 / 4.0
    if w / h > target_ratio:
        nw = max(1, round(h * target_ratio))
        x0 = (w - nw) // 2
        crop = [r[x0 * ch:(x0 + nw) * ch] for r in rows]
    else:
        nh = max(1, round(w / target_ratio))
        y0 = (h - nh) // 2
        crop = rows[y0:y0 + nh]
    cw, ch_ = len(crop[0]) // ch, len(crop)
    tw, th = 1080, 1440
    out = []
    for y in range(th):
        sy = max(0.0, min(ch_ - 1.0, (y + 0.5) * ch_ / th - 0.5))
        y0 = max(0, int(sy))
        y1 = min(ch_ - 1, y0 + 1)
        fy = sy - y0
        row = bytearray()
        for x in range(tw):
            sx = max(0.0, min(cw - 1.0, (x + 0.5) * cw / tw - 0.5))
            x0 = max(0, int(sx))
            x1 = min(cw - 1, x0 + 1)
            fx = sx - x0
            for c in range(ch):
                v00 = crop[y0][x0 * ch + c]
                v01 = crop[y0][x1 * ch + c]
                v10 = crop[y1][x0 * ch + c]
                v11 = crop[y1][x1 * ch + c]
                row.append(int((v00 * (1 - fx) + v01 * fx) * (1 - fy)
                               + (v10 * (1 - fx) + v11 * fx) * fy))
        out.append(bytes(row))
    return tw, th, ch, out


def _color_count(rows, w, ch):
    """40x40 网格采样唯一 RGB 色数，识别纯色/近纯色占位图。"""
    colors = set()
    for y in range(0, len(rows), max(1, len(rows) // 40)):
        r = rows[y]
        for x in range(0, w, max(1, w // 40)):
            colors.add(tuple(r[x * ch:x * ch + 3]))
    return len(colors)


def check_not_flat(path):
    """纯色占位图守卫（2026-12-26 ext-ep-019 纯深蓝底图事故）。"""
    w, h, ch, rows = read_png(path)
    n = _color_count(rows, w, ch)
    if n < 100 or os.path.getsize(path) < PSG.MIN_IMAGE_BYTES:
        raise SystemExit("⛔ 疑似纯色占位图：%s（%d 色 / %d bytes），拒绝使用"
                         % (path, n, os.path.getsize(path)))
    return n


def main():
    cid, cover = sys.argv[1], sys.argv[2]
    slug = cid[4:] if cid.startswith("ext-") else cid
    cover = cover if os.path.isabs(cover) else os.path.join(ROOT, cover)
    check_not_flat(cover)
    w, h, ch, rows = read_png(cover)
    tw, th, ch, out = crop_3_4(w, h, ch, rows)
    n = _color_count(out, tw, ch)
    if n < 100:
        raise SystemExit("⛔ 3:4 裁切结果是纯色（%d 色），拒绝写盘，换真封面" % n)
    dsts = [os.path.join(GAMES, "content", slug, "xhs-1.png"),
            os.path.join(ROOT, "out", "xhs", cid, "xhs-1.png")]
    for p in dsts:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        write_png(p, tw, th, ch, out)
    note = os.path.join(ROOT, "out", "xhs", cid, "note.json")
    d = json.load(open(note, encoding="utf-8"))
    d["images"] = ["xhs-1.png"]
    A.write_text(note, json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    print("OK", cid, tw, th, len(d["images"]), "image(s)")


if __name__ == "__main__":
    main()
