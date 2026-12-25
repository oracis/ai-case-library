#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""游戏稿薄母版扩写（稳定名复用，禁带日期）。

用途：把游戏仓某期的薄母版 article-free.md 按「游戏厅」固定小节用 LLM 扩写
到 2000+ 字，写回游戏仓并重建案例库产物（out/articles + out/toutiao）。

用法：
    python -X utf8 scripts/_oneoff/expand_game_article.py --slug ep-010-cataclysm-dark-days-ahead
    python -X utf8 scripts/_oneoff/expand_game_article.py --slug ep-010-cataclysm-dark-days-ahead --yes

约束：
  * 标题单一源 data/toutiao_titles.json，h1 强制归一；
  * 厚度闸 GM.MIN_THICK_CHARS（2000）；
  * 数字守卫：正文数字必须来自素材卡（draft_case_text.extract_numbers 同口径）；
  * meta_scrub 来源元叙述碰见就改掉；调性注释走 GM.ensure_tone_comments；
  * 默认干跑，--yes 才写盘。
"""
import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "_oneoff"))

import ai_verify as A            # noqa: E402
import draft_case_text as DCT    # noqa: E402
import gen_platform_md as GM     # noqa: E402
import meta_scrub as MS          # noqa: E402
from build_game_pack import md_to_html  # noqa: E402

GAMES = "D:/open-source-games"

# 素材卡（事实源，数字只写这里出现过的；生成正文不得出现新数字）
FACTS = {
    "ep-010-cataclysm-dark-days-ahead": {
        "name": "Cataclysm: Dark Days Ahead（简称 CDDA）",
        "facts": [
            "回合制末日生存 Roguelike，设定在后末日世界，世界是程序生成且持久保存的",
            "仓库在 GitHub 的 CleverRaven/Cataclysm-DDA，主要语言 C++，约 13698 star、4784 fork，2012 年创建",
            "README 写明：项目由 1000 多名志愿者贡献，代码与内容以 CC BY-SA 3.0 授权，个别第三方代码有各自许可",
            "玩法细节：搜刮物资、制造、车辆改装、身体部位伤害、变异与技能成长、NPC 与势力、模组；支持字符界面与瓦片图形（Ultica 等 tileset）",
            "数据驱动：data/json 目录用 JSON 定义物品、怪物、配方、车辆部件、变异、地图生成、任务等内容；data/mods 放模组；gfx 放 tileset；lang 放翻译；doc 放文档（含 JSON_INFO.md）；src 是 C++ 引擎；tests 是自动化测试；android 是安卓移植；build-scripts 与 tools 是构建和工具脚本",
            "官方提供稳定版与实验版下载；从源码编译看 doc/c++/COMPILING.md，Windows 有 MSYS2 与 vcpkg 指南，也可用 CMake",
            "阅读路线建议：先看 data/json 里一个物品或怪物条目长什么样，再回到 src 看引擎如何加载与解释这些 JSON，例如 item_factory、recipe_dictionary、mapgen、cata_tiles 这些模块",
            "免费口径：稳定版与实验版都可以免费下载；源码可读可改可再分发，但需遵守 CC BY-SA 3.0（署名、相同方式共享）",
        ],
    },
}

HEADINGS = [
    ("它是什么", 480),
    ("免费到什么程度", 420),
    ("仓库长什么样", 460),
    ("值得抄的实现", 480),
    ("上手要付的成本", 360),
]

OPEN = "先说清楚：这里只有源码，没有游戏文件"
OPEN_BODY = ("本文介绍的项目指向一个真实存在的源码仓库。仓库里只有代码：要自己装环境、"
             "自己编译；不少经典游戏的重实现项目，原版素材还要自备。它的价值在"
             "「能读、能改」，不在「下载即玩」。")
INFO_BODY = [
    "每一条的源码许可证以**各自仓库**为准，二次分发与商用前请逐条核对。",
    "本文只介绍项目与代码，不托管任何游戏文件，也不提供素材包。",
    "收录项目版权归各自作者所有；你是作者且不希望被收录，可以联系删除。",
]


def _llm(messages, temperature=0.4, max_tokens=3000):
    """主端点最近常回 200 + error JSON，这里识别后切 glm-4-flash。"""
    out = A.llm(messages, temperature=temperature, max_tokens=max_tokens)
    low = (out or "").strip().lower()
    if (not out) or ("server had an error" in low) or ('"error"' in low and "busy" in low):
        out = A._llm_once(messages, temperature, max_tokens,
                          A.AI_FB2_BASE, A.AI_FB2_KEY, A.AI_FB2_MODEL, None)
    return out


def _clean(raw):
    txt = (raw or "").strip()
    # glm-4-flash 有时把答案包在 {"answer": "..."} / {"result": "..."} 里
    try:
        j = A.extract_json(txt)
        if isinstance(j, dict):
            if "error" in j and len(j) <= 3:
                return ""
            cand = [v for v in j.values() if isinstance(v, str) and len(v) > 40]
            if cand:
                txt = "\n\n".join(cand)
    except Exception:
        m = re.search(r'"(?:result|answer|content|text|body)"\s*:\s*"((?:[^"\\]|\\.)*)"',
                      txt, flags=re.S)
        if m:
            try:
                txt = json.loads('"%s"' % m.group(1))
            except Exception:
                pass
    txt = re.sub(r"^```(?:markdown|md|text)?\s*", "", txt)
    txt = re.sub(r"\s*```$", "", txt)
    txt = re.sub(r"^#{1,6}\s*.*\n+", "", txt)  # 去掉模型自带标题
    return txt.strip()


def section_prompt(facts_text, heading, target, attempt=1, prev_n=0, ghosts=None):
    allh = "、".join(h for h, _t in HEADINGS)
    p = ("【素材】\n%s\n\n全文小节依次为：%s。\n现在只写「%s」这一节。\n"
         "要求：约 %d 个汉字，%d 段，直接写正文（不要写小标题、不要写「本节」这类元话）。"
         "只陈述素材里的事实，不要编数字、不要写来源/快照/口径说明、不要写营销话术。"
         "只写这一节该讲的内容，不要把其他小节的内容搬过来重复。"
         % (facts_text, allh, heading, target, 3 if target < 650 else 4))
    if attempt > 1 and ghosts:
        p += ("\n⚠ 上一版出现了素材里没有的数字：%s。这次删掉这些数字，只用素材里原样出现的数字。"
              % ", ".join("%g" % g for g in ghosts[:6]))
    elif attempt > 1:
        p += "\n⚠ 上一版只有 %d 字，太短，请写满 %d 字以上，用具体机制和细节展开。" % (prev_n, target)
    return p


def gen_section(facts_text, allowed, heading, target):
    last = None
    prev_n, ghosts = 0, None
    for attempt in range(1, 7):
        raw = _llm([{"role": "user", "content": section_prompt(
            facts_text, heading, target, attempt, prev_n, ghosts)}],
            temperature=0.45, max_tokens=2500)
        body = _clean(raw)
        body = MS.scrub(body)[0]
        nums = DCT.extract_numbers(body)
        bad = sorted(n for n in nums if n not in allowed)
        if bad:
            ghosts, prev_n, last = bad, GM.body_char_count(body), "ghost:%s" % bad
            continue
        n = GM.body_char_count("## h\n" + body)
        if n < int(target * 0.72):
            prev_n, ghosts, last = n, None, "short:%d" % n
            continue
        return body, {"chars": n, "attempt": attempt}
    return None, {"error": last}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    slug, cid = a.slug, "ext-" + a.slug
    if a.slug not in FACTS:
        raise SystemExit("素材卡里没有 %s，先在 FACTS 补事实" % a.slug)
    titles = json.load(open(os.path.join(ROOT, "data", "toutiao_titles.json"), encoding="utf-8"))
    title = titles[cid]["title"]
    summary = titles[cid].get("summary", "")
    facts = FACTS[a.slug]
    facts_text = "\n".join("- " + x for x in facts["facts"])
    facts_text = "产品名：%s\n%s" % (facts["name"], facts_text)
    allowed = DCT.extract_numbers(facts_text + " " + title + " " + summary + " " + OPEN_BODY)
    print("标题:", title, "| 允许数字:", sorted(allowed))

    bodies = {}
    with ThreadPoolExecutor(max_workers=len(HEADINGS)) as ex:
        futs = {h: ex.submit(gen_section, facts_text, allowed, h, t) for h, t in HEADINGS}
        for h, fu in futs.items():
            b, info = fu.result()
            print("  节 %-12s -> %s" % (h, info))
            if b is None:
                raise SystemExit("扩写失败：%s %s" % (h, info))
            bodies[h] = b

    lines = ["# %s" % title, "", "> %s" % summary, "",
             "## %s" % OPEN, "", OPEN_BODY, ""]
    for h, _t in HEADINGS:
        lines += ["## %s" % h, "", bodies[h].strip(), ""]
    lines += ["## 基本信息", "",
              "- 一句话简介：%s" % summary,
              "- 源码：[%s](https://github.com/CleverRaven/Cataclysm-DDA)" % facts["name"].split("（")[0],
              "", "## 版权与免责", ""] + ["- " + x for x in INFO_BODY]
    md = "\n".join(lines).strip() + "\n"
    md, h = MS.scrub(md)
    md = GM.ensure_tone_comments("wechat", {"id": cid, "name": title}, md)
    n = GM.body_char_count(md)
    print("成稿厚度:", n, "字 | meta_scrub hits:", h)
    if n < GM.MIN_THICK_CHARS:
        raise SystemExit("未达厚度闸：%d < %d" % (n, GM.MIN_THICK_CHARS))
    if MS.scan(md):
        raise SystemExit("仍命中来源元叙述红线")
    if not a.yes:
        print("dry-run，未写盘；预览:\n", md)
        return 0

    gdir = os.path.join(GAMES, "content", slug)
    for fn in ("article-free.md", "article-game.md"):
        with open(os.path.join(gdir, fn), "w", encoding="utf-8", newline="\n") as f:
            f.write(md)
    html = md_to_html(md, summary)
    out_art = os.path.join(ROOT, "out", "articles")
    with open(os.path.join(out_art, cid + ".html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    with open(os.path.join(out_art, cid + ".md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    tdir = os.path.join(ROOT, "out", "toutiao", cid)
    os.makedirs(tdir, exist_ok=True)
    with open(os.path.join(tdir, "article.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    plain = re.sub(r"<[^>]+>", "\n", html)
    plain = re.sub(r"\n+", "\n", plain).strip()
    tmeta = {"id": cid, "name": title, "title": title, "risk_fixed": [],
             "body_risk": [], "chars": len(plain), "blocks": html.count("\n"),
             "plain": plain}
    with open(os.path.join(tdir, "meta.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(tmeta, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("已写盘：游戏仓母版 + out/articles + out/toutiao")
    return 0


if __name__ == "__main__":
    sys.exit(main())
