# -*- coding: utf-8 -*-
"""一次性（2026-12-15，已归档进 scripts/_oneoff/）：把 ep-017 的三套厚 md 转成 content.py 模板同款的 inline-style HTML。

不改 content.py（它的 generate() 会从数据重渲染把厚 md 覆盖回薄模板）。
样式常量与 inline_html/esc 复刻自 publish/content.py。
"""
import os
import re
import sys

from _bootstrap import ROOT, SCRIPTS  # noqa: E402  统一入口样板（仓库根 = ai-case-library）

GAMES = "D:/open-source-games"   # 游戏仓（ep-017 内容所在）
SLUG = "ep-017-shattered-pixel-dungeon"
CDIR = os.path.join(GAMES, "content", SLUG)

H1_STYLE = "font-size:22px;line-height:1.45;color:#111;margin:0 0 18px;font-weight:bold"
H2_STYLE = ("font-size:18px;line-height:1.5;color:#111;margin:30px 0 12px;"
            "padding-left:10px;border-left:4px solid #2f6fed")
P_STYLE = "line-height:1.75;font-size:16px;color:#333;margin:0 0 16px"
SUB_STYLE = ("line-height:1.7;font-size:15px;color:#555;margin:0 0 22px;"
             "padding:12px 14px;background:#f5f7fb;border-radius:6px")
META_STYLE = "line-height:1.7;font-size:14px;color:#888;margin:0 0 6px"
A_STYLE = "color:#2f6fed;text-decoration:none;word-break:break-all"


def esc(s):
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def inline_html(text):
    parts = str(text or "").split("**")
    buf = []
    for i, seg in enumerate(parts):
        if not seg:
            continue
        buf.append("<strong>%s</strong>" % esc(seg) if i % 2 else esc(seg))
    return "".join(buf)


LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def rich(text):
    """markdown 链接 + **加粗** + 转义。"""
    out, pos = [], 0
    for m in LINK_RE.finditer(text):
        out.append(inline_html(text[pos:m.start()]))
        out.append('<a href="%s" style="%s">%s</a>'
                   % (esc(m.group(2)), A_STYLE, inline_html(m.group(1))))
        pos = m.end()
    out.append(inline_html(text[pos:]))
    return "".join(out)


def convert(md_text, desc):
    lines = md_text.replace("\r\n", "\n").split("\n")
    out = []
    seen_title = False
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("# ") and not seen_title:
            seen_title = True
            out.append('<h1 style="%s">%s</h1>' % (H1_STYLE, inline_html(line[2:].strip())))
        elif line.startswith("> "):
            out.append('<p style="%s">%s</p>' % (SUB_STYLE, rich(line[2:].strip())))
            # 模板同位：标题 + 导语 + 栏目说明，其后进入正文
            out.append('<p style="%s">开源游戏拆解 · 它用的是什么技术</p>' % META_STYLE)
        elif line.startswith("## "):
            out.append('<h2 style="%s">%s</h2>' % (H2_STYLE, inline_html(line[3:].strip())))
        elif line.startswith("- "):
            out.append('<p style="%s">· %s</p>' % (P_STYLE, rich(line[2:].strip())))
        else:
            out.append('<p style="%s">%s</p>' % (P_STYLE, rich(line.strip())))
    out.append('<p style="%s">%s</p>' % (META_STYLE, esc(desc)))
    return "\n".join(out) + "\n"


def main():
    pairs = [("article-game.md", "article.html"),
             ("article-free.md", "article-free.html"),
             ("article.md", "article-tech.html")]
    sys.path.insert(0, os.path.join(GAMES, "publish"))
    import content as C
    meta = None
    import json
    with open(os.path.join(CDIR, "meta.json"), encoding="utf-8") as f:
        meta = json.load(f)
    desc = meta["desc"]
    for mdn, htmln in pairs:
        with open(os.path.join(CDIR, mdn), encoding="utf-8") as f:
            md = f.read()
        html = convert(md, desc)
        hp = os.path.join(CDIR, htmln)
        C.write_text(hp, html)
        body_chars = len(re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", html)))
        print("wrote %s  %d bytes  %d chars  h2=%d  h1=%d" % (
            htmln, len(html.encode("utf-8")), body_chars,
            html.count("<h2"), html.count("<h1")))


if __name__ == "__main__":
    main()
