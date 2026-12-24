#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把一期游戏仓母版派生为全平台产物，并同步到案例库（稳定名复用）。

用法：
    python -X utf8 scripts/_oneoff/build_game_pack.py --slug ep-020-endless-sky

约束（红线 #37/#38/#39）：
  * 标题单一源 = 案例库 data/toutiao_titles.json['ext-<slug>']，同步游戏仓
    data/titles.json 与 content/<slug>/meta.json，禁期号；
  * 封面必须案例专属，过 publish_guard.is_placeholder_cover()；
  * 游戏仓先过 platform_drafts，再同步案例库；不绕过 publish_guard 直发。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GAMES = "D:/open-source-games"
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import publish_guard as G  # noqa: E402
import gen_platform_md as GM  # noqa: E402
import meta_scrub as MS  # noqa: E402

H1_STYLE = "font-size:22px;line-height:1.45;color:#111;margin:0 0 18px;font-weight:bold"
H2_STYLE = ("font-size:18px;line-height:1.5;color:#111;margin:30px 0 12px;"
            "padding-left:10px;border-left:4px solid #2f6fed")
P_STYLE = "line-height:1.75;font-size:16px;color:#333;margin:0 0 16px"
SUB_STYLE = ("line-height:1.7;font-size:15px;color:#555;margin:0 0 22px;"
             "padding:12px 14px;background:#f5f7fb;border-radius:6px")
META_STYLE = "line-height:1.7;font-size:14px;color:#888;margin:0 0 6px"


def esc(s):
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def inline_html(s):
    return "".join("<strong>%s</strong>" % esc(seg) if i % 2 else esc(seg)
                   for i, seg in enumerate(str(s).split("**")) if seg)


def md_to_html(md_text, desc):
    lines = md_text.replace("\r\n", "\n").split("\n")
    out, seen_title = [], False
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("<!--"):
            continue
        if line.startswith("# ") and not seen_title:
            seen_title = True
            out.append('<h1 style="%s">%s</h1>' % (H1_STYLE, inline_html(line[2:].strip())))
        elif line.startswith("> "):
            out.append('<p style="%s">%s</p>' % (SUB_STYLE, inline_html(line[2:].strip())))
            out.append('<p style="%s">开源游戏拆解 · 它是什么 / 免费到什么程度</p>' % META_STYLE)
        elif line.startswith("## "):
            out.append('<h2 style="%s">%s</h2>' % (H2_STYLE, inline_html(line[3:].strip())))
        elif line.startswith("- "):
            out.append('<p style="%s">· %s</p>' % (P_STYLE, inline_html(line[2:].strip())))
        else:
            out.append('<p style="%s">%s</p>' % (P_STYLE, inline_html(line.strip())))
    out.append('<p style="%s">%s</p>' % (META_STYLE, esc(desc)))
    return "\n".join(out) + "\n"


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def norm_h1(text, title):
    out, n = re.subn(r"^# .*$", "# " + title, text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("缺 `# ` 标题行：%s" % text[:60])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True, help="游戏仓目录名，如 ep-020-endless-sky")
    a = ap.parse_args()
    slug, cid = a.slug, "ext-" + a.slug
    gdir = os.path.join(GAMES, "content", slug)
    tp = os.path.join(ROOT, "data", "toutiao_titles.json")
    titles = json.loads(read_text(tp))
    if cid not in titles:
        raise SystemExit("案例库标题表缺 %s" % cid)
    title = titles[cid]["title"]
    summary = titles[cid].get("summary", "")
    if G.TITLE_EPISODE.search(title):
        raise SystemExit("标题带期号，拒绝同步：%s" % title)

    # 1) 同步游戏仓标题单一源 + meta.json
    gtp = os.path.join(GAMES, "data", "titles.json")
    gtitles = json.loads(read_text(gtp))
    gtitles[slug] = {"title": title, "subtitle": summary,
                     "xhs_title": titles[cid].get("xhs_title") or "Endless Sky：文本星图沙盒"}
    write_text(gtp, json.dumps(gtitles, ensure_ascii=False, indent=2) + "\n")
    meta = {
        "slug": slug, "title": title, "subtitle": summary, "desc": summary,
        "tags": ["开源游戏", "游戏开发", "GitHub"],
        "juejin_tag_ids": ["6809640536249466893", "6809640419505209358",
                           "6809640375880253447"],
        "juejin_category": "开发工具", "item_count": 1,
        "cover_hint": "星图与飞船示意 16:9", "title_alt": title,
        "cover_desc": "文本定义的星图与飞船",
    }
    write_text(os.path.join(gdir, "meta.json"),
               json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    # 2) 三套取向：母版 article-free.md 已写好；game 复用母版；tech 取腾讯云工程稿
    free = norm_h1(read_text(os.path.join(gdir, "article-free.md")), title)
    game = free
    tech = norm_h1(read_text(os.path.join(gdir, "platform", "tencentcloud.md")), title)
    write_text(os.path.join(gdir, "article-free.md"), free)
    write_text(os.path.join(gdir, "article-game.md"), game)
    write_text(os.path.join(gdir, "article.md"), tech)
    write_text(os.path.join(gdir, "article-free.html"), md_to_html(free, summary))
    write_text(os.path.join(gdir, "article.html"), md_to_html(game, summary))
    write_text(os.path.join(gdir, "article-tech.html"), md_to_html(tech, summary))
    xhs_body = (
        "Endless Sky\n\n"
        "一款把星图、货品、势力和任务全写进文本文件的太空探索沙盒，源码 GPL v3，三平台都能自己编译。\n\n"
        "它像经典《Escape Velocity》：飞在星系之间，买卖货品、接任务、改装飞船，没有强推的主线。"
        "最值得看的是内容怎么和程序分开——data/ 下的 map systems.txt 管星系与连线，"
        "map planets.txt 管星球与设施，gamerules.txt 收经济与玩法参数，"
        "commodities.txt、governments.txt、starts.txt 分别管货品、势力与开局。"
        "改一个星系或一条贸易路线，动的是文本，不用重新编译，版本差异也能直接读懂。\n\n"
        "构建侧也干净：0.9.16 从 SCons 迁到 CMake，0.10.12 之后统一走 presets，"
        "Windows 有 clang-cl / mingw / mingw32，macOS 有 macos / macos-arm，"
        "Linux 有 linux / linux-gles / linux-armv7；SDL3、系统库、vcpkg 都是开关。"
        "最低只要 750 MB 内存与 OpenGL 2.0，老机器也能跑。\n\n"
        "源码 GPL v3 免费，美术素材是公共领域与多种知识共享许可的混合，商用前逐文件核对。\n\n"
        "#开源游戏 #游戏开发 #GitHub\n"
    )
    write_text(os.path.join(gdir, "xhs.md"), xhs_body)

    # 3) 游戏仓生成 10 份 platform/*.md
    r = subprocess.run([sys.executable, "-X", "utf8", "publish/platform_drafts.py",
                        "--slug", slug], cwd=GAMES, capture_output=True, text=True)
    print(r.stdout.strip())
    if r.returncode:
        raise SystemExit("platform_drafts 失败：%s" % r.stderr[-1000:])

    # 4) 同步案例库：out/articles + out/toutiao + -b2
    m = re.search(r"^> (.+)$", free, flags=re.M)
    lead = m.group(1) if m else summary
    html = md_to_html(free, lead)
    write_text(os.path.join(ROOT, "out", "articles", cid + ".html"), html)
    write_text(os.path.join(ROOT, "out", "articles", cid + ".md"), free)
    write_text(os.path.join(ROOT, "out", "articles", cid + "-b2.html"), html)

    tdir = os.path.join(ROOT, "out", "toutiao", cid)
    os.makedirs(tdir, exist_ok=True)
    write_text(os.path.join(tdir, "article.html"), html)
    plain = re.sub(r"<[^>]+>", "\n", html)
    plain = re.sub(r"\n+", "\n", plain).strip()
    tmeta = {"id": cid, "name": title, "title": title, "risk_fixed": [],
             "body_risk": [], "chars": len(plain), "blocks": html.count("\n"),
             "plain": plain}
    write_text(os.path.join(tdir, "meta.json"),
               json.dumps(tmeta, ensure_ascii=False, indent=2) + "\n")
    cover = os.path.join(tdir, "cover.png")
    if not os.path.isfile(cover):
        src = os.path.join(gdir, "cover.png")
        if not os.path.isfile(src):
            raise SystemExit("缺专属封面：%s" % src)
        shutil.copyfile(src, cover)
    if G.is_placeholder_cover(cover) or G.is_generic_placeholder_cover(cover):
        raise SystemExit("封面命中占位图判据：%s" % cover)
    if MS.scan(free) or MS.scan(html):
        raise SystemExit("母版命中来源元叙述红线")

    # 5) 同步各平台 md 产物到案例库 drafts/newbatch/<platform>/（标题归一）
    for plat in ("cnblogs", "csdn", "aliyun", "tencentcloud", "zhihu",
                 "bilibili2", "wechat", "xhs"):
        src = os.path.join(gdir, "platform", plat + ".md")
        if not os.path.isfile(src):
            continue
        body = norm_h1(read_text(src), title)
        body = GM.ensure_tone_comments(plat, {"id": cid, "name": title}, body)
        dst = os.path.join(ROOT, "drafts", "newbatch", plat, cid + ".md")
        write_text(dst, body)
        print("  ->", os.path.relpath(dst, ROOT), GM.body_char_count(body), "字")

    print("DONE", cid, title)


if __name__ == "__main__":
    main()
