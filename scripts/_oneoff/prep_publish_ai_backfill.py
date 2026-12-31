# -*- coding: utf-8 -*-
"""2026-12-16 全平台发布：非 FIFO 入口补厚稿并摆位到产物路径。

FIFO 入口（wechat/bilibili/xhs）与知乎走草稿箱现成稿，不入本脚本。
本脚本只处理今天档期轮到、但 ai_pool 候选缺产物的 5+1 个平台：
  toutiao     changelogfy           -> out/toutiao/<cid>/article.html + note.json
  bilibili2   advanced-gsc-mcp      -> out/articles/<cid>.html（二号 AI 产物）
  cnblogs     picoo                 -> drafts/newbatch/cnblogs/<cid>.md
  aliyun      blawgy-com            -> drafts/newbatch/aliyun/<cid>.md
  tencentcloud picoo/other          -> drafts/newbatch/tencentcloud/<cid>.md
  csdn        uizze                 -> drafts/newbatch/csdn/<cid>.md（需 csdn 合规）

源稿：drafts/deep/*.md（2000+ 已验证厚稿，零编数字）。
处理：meta_scrub.scrub（去来源元叙述，红线 #35）；html 平台先剥 <!-- --> 注释再 escape（12-14 bug）。
标题：从 deep 稿首个 # 行取，去金额/破折号；平台标题上限按 publish_guard。
封面：已有，不重建。

默认 dry-run；--yes 落盘。落盘后跑 publish_one --case 过闸验证。
"""
import os, re, sys, html, json, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
import meta_scrub as MS           # noqa: E402
import publish_guard as PG        # noqa: E402
import publish_slot as SLOT       # noqa: E402

# 平台 -> (case, deep源文件, 输出形态)
PLAN = {
    "toutiao":     ("3dplotter",        "3dplotter.md",        "html_dir"),
    "bilibili2":   ("advanced-gsc-mcp", "advanced-gsc-mcp.md", "html_article"),
    "cnblogs":     ("picoo",            "picoo.md",            "md"),
    "aliyun":      ("blawgy-com",       "blawgy-com.md",       "md"),
    "tencentcloud":("autocontent-api",  "autocontent-api.md",  "md"),
    "csdn":        ("uizze",            "uizze.md",            "md"),
}

COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def strip_comments(t):
    return COMMENT_RE.sub("", t)


def clean_title(t, plat):
    t = t.replace("——", "：").replace(" — ", "：")
    t = re.sub(r"[$¥€£][\d,.]+", "", t)
    lim = PG.TITLE_MAX.get(plat, 100)
    return t[:lim].strip()


def split_title_body(md):
    lines = md.split("\n")
    title = ""
    if lines and lines[0].startswith("# "):
        title = lines[0][2:].strip()
        lines = lines[1:]
    return title, "\n".join(lines).strip()


def md_to_inline_html(title, body):
    """把 markdown 正文压成单段 inline HTML（既有 build 脚本口径）。"""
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
            print("ERR %-13s deep 源缺失 %s" % (plat, src)); continue
        raw = open(sp, encoding="utf-8", errors="replace").read()
        clean, hits = MS.scrub(strip_comments(raw))   # 红线 #35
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
        elif shape == "html_article":
            p = os.path.join(ROOT, "out", "articles", case + ".html")
            txt = md_to_inline_html(title, body)
        if yes:
            write_text(p, txt)
        made.append(p)
        print("   -> %s" % os.path.relpath(p, ROOT))
    print("\n%s %d 个产物" % ("[落盘]" if yes else "[dry-run] 将写", len(made)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
