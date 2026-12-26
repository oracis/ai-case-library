"""对薄稿产物按红线 #34 调 gen_thick 自动扩写 + 去 AI 味，并写回平台产物。

目前支持 toutiao（article.html + meta.json）；xhs 已明确禁止走本脚本
（短笔记 ≤1000 字，2026-12-26 误扩写到 2609 字导致点发布无成功信号）。
判据：厚度 ≥2000 净字、meta_scrub 归零、形态闸无 block、调性注释两份。
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import gen_platform_md as GM  # noqa: E402
import gen_thick as GT  # noqa: E402
import md2wechat  # noqa: E402
import meta_scrub as MS  # noqa: E402
import publish_guard as G  # noqa: E402


def case_of(cid):
    for x in atomicio.read_json(os.path.join(ROOT, "data", "cases.json"), default=[]):
        if x.get("id") == cid:
            return x
    raise SystemExit("cases.json 缺 %s" % cid)


def thin_of_xhs(d):
    p = os.path.join(d, "note.md")
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


def thin_of_toutiao(d):
    p = os.path.join(d, "article.html")
    if not os.path.isfile(p):
        return ""
    raw = open(p, encoding="utf-8").read()
    return re.sub(r"<[^>]+>", "\n", raw)


def strip_title_and_notes(md):
    md = GM._TONE_NOTE_RE.sub("", md).lstrip()
    md = re.sub(r"^#[ \t]+.*(?:\n|$)", "", md, flags=re.M)
    return md.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=("xhs", "toutiao"))
    ap.add_argument("--case", required=True)
    ap.add_argument("--title", default="", help="覆盖标题（禁金额/破折号）")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    if a.platform == "xhs":
        raise SystemExit(
            "⛔ 小红书是 ≤1000 字短笔记形态，禁止套用 2000+ 厚稿扩写"
            "（2026-12-26 事故：ai-prank-call 被扩到 2609 字，超编辑器上限、"
            "点发布无成功信号）；请用 xhs_publish.py 专门卡片链路，"
            "或在 1000 字内裁剪重写")
    c = case_of(a.case)
    d = os.path.join(ROOT, "out", a.platform, a.case)
    thin = thin_of_xhs(d) if a.platform == "xhs" else thin_of_toutiao(d)
    md, info = GT.expand_with_llm(a.platform, c, thin)
    if not md:
        raise SystemExit("扩写失败：%s" % info)
    n = GM.body_char_count(md)
    if n < GM.MIN_THICK_CHARS:
        raise SystemExit("扩写后仍薄：%d < %d" % (n, GM.MIN_THICK_CHARS))
    if MS.scan(md):
        raise SystemExit("meta_scrub 仍有命中：%s" % (MS.scan(md)[:2],))
    fs = [x for x in G.scan_content(a.platform, md, None) if x["level"] == "block"]
    if fs:
        raise SystemExit("形态闸 block：%s" % (fs[:2],))

    comment = GM.tone_comment(a.platform, c, md)
    plain = strip_title_and_notes(md)
    if a.platform == "xhs":
        title = a.title or (c.get("name") or a.case)
        if G.scan_title("xhs", title, None):
            print("⚠ 标题闸命中：%s" % (G.scan_title("xhs", title, None)[:2],))
        body = comment + "\n" + plain + "\n"
        body = GM.ensure_tone_comments("xhs", c, body)
        jp = os.path.join(d, "note.json")
        j = atomicio.read_json(jp, default={})
        j["title"] = title
        j["body"] = plain.strip() + "\n"
        if a.yes:
            with open(os.path.join(d, "note.md"), "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
            with open(jp, "w", encoding="utf-8", newline="\n") as f:
                json.dump(j, f, ensure_ascii=False, indent=2)
                f.write("\n")
    else:
        title = a.title or (c.get("name_en") or c.get("name") or a.case)
        html = md2wechat.md_to_html(GM._TONE_NOTE_RE.sub("", md))
        html = GM.ensure_tone_comments("toutiao", c, html)
        mp = os.path.join(d, "meta.json")
        meta = atomicio.read_json(mp, default={})
        meta["title"] = title
        meta["name"] = title
        meta["chars"] = n
        meta["plain"] = plain
        if a.yes:
            with open(os.path.join(d, "article.html"), "w", encoding="utf-8", newline="\n") as f:
                f.write(html)
            with open(mp, "w", encoding="utf-8", newline="\n") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
                f.write("\n")
    print(("✓ 已写 " if a.yes else "✓ 干跑 ") +
          "%s/%s | 标题=%s | 净字=%d | info=%s"
          % (a.platform, a.case, a.title or "(原)", n, str(info)[:220]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
