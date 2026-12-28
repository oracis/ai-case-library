# -*- coding: utf-8 -*-
"""把游戏仓一期薄稿扩写为 51CTO 技术博客稿（稳定名复用）。

为什么需要它（2026-12-26 起）：51CTO 正式源稿用完、轮到游戏时没好稿，
按红线 #6/#7「无稿就补、不轮空」在案例库侧补出 platform 稿。

做法：游戏 case 不在 data/cases.json，按上一期（expand_zhihu_ep015）的口径
手工搭一张工程事实素材卡 dict 传给 gen_thick.expand_with_llm —— 它同时用
它做数字守卫（allowed_numbers）与 LLM 素材卡。正文素材只来自游戏仓母版，
不许编新数字。

用法（默认干跑，--yes 才写盘）：
    python -X utf8 scripts/_oneoff/expand_51cto_game.py \
        --case ext-ep-002-2048 --slug ep-002-2048
    python -X utf8 scripts/_oneoff/expand_51cto_game.py \
        --case ext-ep-002-2048 --slug ep-002-2048 --yes

约束：标题单一源 data/toutiao_titles.json（禁期号）；正文 >=2000 净字；
meta_scrub 归零；调性注释按单一源两处；写前全部自检通过才落盘。
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import gen_thick as GT       # noqa: E402
import gen_platform_md as GM  # noqa: E402
import meta_scrub as MS      # noqa: E402
import platform_tone as TONE  # noqa: E402
import publish_guard as G    # noqa: E402

GAMES = os.environ.get("GAMES_ROOT", r"D:/open-source-games")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True, help="案例库 cid，如 ext-ep-002-2048")
    ap.add_argument("--slug", required=True, help="游戏仓目录名，如 ep-002-2048")
    ap.add_argument("--yes", action="store_true", help="真写盘")
    a = ap.parse_args()
    cid = a.case

    tp = os.path.join(ROOT, "data", "toutiao_titles.json")
    titles = json.loads(read(tp))
    if cid not in titles:
        raise SystemExit("标题表缺 %s" % cid)
    title = titles[cid]["title"]
    summary = titles[cid].get("summary", "")
    if G.TITLE_EPISODE.search(title):
        raise SystemExit("标题带期号，拒绝：%s" % title)

    gdir = os.path.join(GAMES, "content", a.slug)
    meta = json.loads(read(os.path.join(gdir, "meta.json")))
    art = read(os.path.join(gdir, "article-game.md"))
    free = read(os.path.join(gdir, "article-free.md"))
    thin = read(os.path.join(gdir, "platform", "aliyun.md"))

    # 工程事实素材卡：数字只来自游戏仓母版（art + free），不另编
    case = {
        "id": cid,
        "name": meta.get("title") or title,
        "one_liner": summary,
        "what_it_does": (summary + "\n\n" + art + "\n\n" + free).strip(),
        "how_it_makes_money": "未公开（开源项目，非商业产品）。",
        "verdict": "开源重实现的价值在「能读、能改」，不在「下载即玩」；"
                   "仓库只有源码，需自备素材/自行编译。",
        "why_it_works": [
            "规则极简、深度足够，经典玩法跨平台可复现",
            "代码按功能切分目录，模块职责单一可独立阅读",
            "源码开放，允许二次开发与部署成网页版",
        ],
        "playbook": [
            "把数据与逻辑分开，换关卡只改数据",
            "模块依赖显式排列，入口文件定义加载顺序",
            "把验证落到能读能改上，而非下载量",
        ],
        "uncertain": ["内部实现细节未公开", "原版素材版权需用户自备"],
    }

    thick, info = GT.expand_with_llm("51cto", case, thin)
    if not thick:
        raise SystemExit("扩写失败：%s" % str(info)[:400])
    n = GM.body_char_count(thick)
    print("扩写：%d 字 | %s" % (n, str(info)[:200]))
    if n < GM.MIN_THICK_CHARS:
        raise SystemExit("未达厚度闸：%d < %d" % (n, GM.MIN_THICK_CHARS))

    # 标题单一源
    thick = re.sub(r"^# .*$", "# " + title, thick, count=1, flags=re.M)
    thick = GM.ensure_tone_comments("51cto", {"id": cid, "name": title}, thick)
    if not thick.endswith("\n"):
        thick += "\n"

    if MS.scan(thick):
        raise SystemExit("meta_scrub 仍有命中：%s" % (MS.scan(thick)[:2],))
    issues = TONE.tone_issues("51cto", title, thick)
    if issues:
        raise SystemExit("调性体检命中：%s" % (issues[:3],))
    fs = [x for x in G.scan_content("51cto", thick, None) if x["level"] == "block"]
    if fs:
        raise SystemExit("形态闸 block：%s" % (fs[:2],))

    dst = os.path.join(ROOT, "drafts", "newbatch", "51cto", cid + ".md")
    if a.yes:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(thick)
        print("已写：%s（%d 净字）" % (dst, n))
    else:
        print("干跑（未写盘）：%s（%d 净字）" % (dst, n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
