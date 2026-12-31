# -*- coding: utf-8 -*-
"""2026-12-19 全平台备稿：非 FIFO 入口补厚稿并摆位到产物路径。

背景：今天 9 平台档期轮到「游戏」，但游戏源稿大部分发完。用户裁定：
  · 允许回退发 AI 稿（--allow-same-kind）
  · 博客园 LLM 新写（本脚本用平台未发过的现成厚稿摆位，等效「不轮空」）
  · 腾讯云改稿重发 genius-ai（复用远端草稿 358616）

本脚本只处理 6 个非 FIFO 平台的备稿（不动浏览器、不发布）：
  toutiao      uizze            -> out/toutiao/uizze/article.html + note.json
  cnblogs      stat-ai          -> drafts/newbatch/cnblogs/stat-ai.md
  csdn         stat-ai          -> drafts/newbatch/csdn/stat-ai.md（katex+营销词另修）
  aliyun       20-0             -> drafts/newbatch/aliyun/20-0.md（封面另补）
  zhihu        ext-ep-015-openrct2 -> 游戏仓 platform/zhihu.md（LLM 扩写）
  tencentcloud genius-ai        -> 改稿另处理

源稿：drafts/deep/*.md（2000+ 厚稿，零编数字）；处理 meta_scrub（红线 #35）。
默认 dry-run；--yes 落盘。落盘后逐平台 publish_one --case 过闸验证。
"""
import os
import sys
import re
import json
import html

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
import meta_scrub as MS       # noqa: E402
import publish_guard as PG    # noqa: E402
import gen_platform_md as GM  # noqa: E402

# 平台 -> (case, deep源, 输出形态)
PLAN = {
    "toutiao": ("uizze", "uizze.md", "html_dir"),
    "cnblogs": ("stat-ai", "stat-ai.md", "md"),
}
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def strip_comments(t):
    return COMMENT_RE.sub("", t)


def clean_title(t, plat):
    t = t.replace("——", "：").replace(" — ", "：")
    t = re.sub(r"[$¥€£][\d,.]+", "", t)
    return t[:PG.TITLE_MAX.get(plat, 100)].strip()


def split_title_body(md):
    lines = md.split("\n")
    title = ""
    if lines and lines[0].startswith("# "):
        title = lines[0][2:].strip()
        lines = lines[1:]
    return title, "\n".join(lines).strip()


def md_to_inline_html(title, body):
    chunks = ['<h1>%s</h1>' % html.escape(title)]
    for ln in body.split("\n"):
        s = ln.strip()
        if not s:
            continue
        if s.startswith("## "):
            chunks.append('<p><strong>%s</strong></p>' % html.escape(s[3:]))
        elif s.startswith("> "):
            chunks.append('<p><em>%s</em></p>' % html.escape(s[2:]))
        elif s.startswith("- ") or s.startswith("* "):
            chunks.append('<p>· %s</p>' % html.escape(s[2:]))
        else:
            chunks.append('<p>%s</p>' % html.escape(s))
    return "\n".join(chunks) + "\n"


def write_text(path, txt):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(txt)


def main():
    yes = "--yes" in sys.argv
    made = []
    for plat, (case, src, shape) in PLAN.items():
        sp = os.path.join(ROOT, "drafts", "deep", src)
        if not os.path.isfile(sp):
            print("ERR %-13s deep 源缺失 %s" % (plat, src))
            continue
        raw = open(sp, encoding="utf-8", errors="replace").read()
        clean, hits = MS.scrub(strip_comments(raw))
        title, body = split_title_body(clean)
        title = clean_title(title, plat)
        zh = len(re.findall(r"[\u4e00-\u9fff]", body))
        print("%-13s %-18s scrub=%d 正文=%d字 标题=%s" % (
            plat, case, hits, zh, title[:40]))
        if shape == "md":
            p = os.path.join(ROOT, "drafts", "newbatch", plat, case + ".md")
            txt = "# %s\n\n%s\n" % (title, body)
        elif shape == "html_dir":
            d = os.path.join(ROOT, "out", "toutiao", case)
            p = os.path.join(d, "article.html")
            txt = md_to_inline_html(title, body)
            nj = os.path.join(d, "note.json")
            if yes:
                write_text(nj, json.dumps({"case": case, "title": title},
                                          ensure_ascii=False))
            made.append(nj)
        if yes:
            write_text(p, txt)
        made.append(p)
        print("   -> %s" % os.path.relpath(p, ROOT))
    print("\n%s %d 个产物" % ("[落盘]" if yes else "[dry-run] 将写", len(made)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
