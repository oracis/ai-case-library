#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI case 母版稿（out/articles/<case>.md|html）薄稿扩写（稳定名复用，禁带日期）。

读 out/articles/<case>.md → gen_thick.expand_with_llm(platform, case, thin)
扩写到 2000+ 字并写回 out/articles/<case>.md 与 <case>.html（内联样式，
<section> 外壳，同 bilibili_publish.clean_body 认的容器）；bilibili 平台另
重建 out/bili/<case>/（bilibili_publish.build_one）。

标题单一源：--title 优先，其次 data/bili_title_overrides.json，否则保留原 h1。
h1 强制归一（避免模型改写标题）。数字守卫 / meta_scrub / 调性注释都在
gen_thick / gen_platform_md 单一源里。

用法：
    python -X utf8 scripts/_oneoff/thicken_article.py --platform bilibili --case cod-dex
    python -X utf8 scripts/_oneoff/thicken_article.py --platform bilibili --case cod-dex --yes
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "_oneoff"))

import gen_platform_md as GM   # noqa: E402
import gen_thick as GT         # noqa: E402
import meta_scrub as MS        # noqa: E402
import md2wechat as M2W        # noqa: E402


def _title_for(case_id, orig_h1, cli_title=None):
    if cli_title:
        return cli_title.strip()
    p = os.path.join(ROOT, "data", "bili_title_overrides.json")
    if os.path.isfile(p):
        try:
            ov = json.load(open(p, encoding="utf-8")).get(case_id)
            if ov:
                return ov.strip()
        except Exception:
            pass
    return (orig_h1 or "").strip()


def _html_of(md):
    # 注释（调性体检 / 备选标题 / 核对来源）不进 HTML：md2wechat 会把它们
    # escape 成正文文字，B站 FIFO 形态闸按「注释被渲染」硬拦。
    clean = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    body = M2W.md_to_html(clean)
    return '<section style="%s">\n%s\n</section>\n' % (M2W.S_SHELL, body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--title", default=None)
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()

    cases = GM.load_cases()
    c = cases.get(a.case)
    if not c:
        raise SystemExit("cases.json 里没有 %s" % a.case)
    md_path = os.path.join(ROOT, "out", "articles", a.case + ".md")
    html_path = os.path.join(ROOT, "out", "articles", a.case + ".html")
    if not os.path.isfile(md_path):
        raise SystemExit("缺母版 %s" % md_path)
    thin = open(md_path, encoding="utf-8").read()
    m = re.search(r"^# (.+)$", thin, flags=re.M)
    orig_h1 = m.group(1).strip() if m else ""
    title = _title_for(a.case, orig_h1, a.title)
    print("源稿: %s | %d 字 | 标题: %s" % (os.path.relpath(md_path, ROOT),
                                         GM.body_char_count(thin), title))

    thick, info = GT.expand_with_llm(a.platform, c, thin)
    if not thick:
        raise SystemExit("扩写失败: %s" % str(info)[:400])
    # h1 强制归一为单一源标题
    thick = re.sub(r"^# .*$", "# " + title, thick, count=1, flags=re.M)
    thick = GM.ensure_tone_comments(a.platform, c, thick)
    n = GM.body_char_count(thick)
    print("扩写: %d 字 | %s" % (n, {k: info.get(k) for k in
                                    ("deai", "scrubbed", "calls", "endpoint", "tone_issues")}))
    if n < GM.MIN_THICK_CHARS:
        raise SystemExit("未达厚度闸: %d < %d" % (n, GM.MIN_THICK_CHARS))
    hits = MS.scan(thick)
    if hits:
        raise SystemExit("命中来源元叙述红线: %s" % hits[:3])
    if not a.yes:
        print("dry-run，未写盘；预览前 500 字:\n", thick[:500])
        return 0

    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(thick)
    with open(html_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(_html_of(thick))
    print("已写盘:", os.path.relpath(md_path, ROOT), "+", os.path.relpath(html_path, ROOT))

    if a.platform == "bilibili":
        import bilibili_publish as BP
        ok = BP.build_one(a.case)
        print("重建 out/bili/%s: %s" % (a.case, "OK" if ok else "FAIL"))
        if not ok:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
