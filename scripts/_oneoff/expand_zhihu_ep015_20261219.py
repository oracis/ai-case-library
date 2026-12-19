# -*- coding: utf-8 -*-
"""知乎 ext-ep-015-openrct2 薄稿扩写：451 字 -> 2000+ 厚稿。

游戏 case 不在 data/cases.json，构造工程事实素材卡 dict 传给
gen_thick.expand_with_llm（它要 case dict 做数字守卫/素材卡）。
默认 dry-run；--yes 才写回游戏仓 platform/zhihu.md。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
import gen_thick as GT       # noqa: E402
import gen_platform_md as GM  # noqa: E402

GAME = r"D:/open-source-games"
CID = "ext-ep-015-openrct2"
ZH = os.path.join(GAME, "content", "ep-015-openrct2", "platform", "zhihu.md")
DEEP = os.path.join(GAME, "content", "ep-015-openrct2", "article-game.md")

CASE = {
    "id": CID,
    "name": "OpenRCT2",
    "one_liner": "《过山车大亨 2》的开源重实现",
    "what_it_does": "把 2002 年的经典模拟经营游戏《过山车大亨 2》用现代代码重写，"
                    "保留原版经营玩法（设计过山车、布置设施、管理财务与游客满意度），"
                    "支持高分辨率宽屏、多人联机、更快游戏速度与大量质量改进，兼容原版游戏文件。",
    "how_it_makes_money": "未公开（开源项目，非商业产品）。",
    "verdict": "老游戏重实现的价值在「能读、能改」，不在「下载即玩」；"
               "仓库只有源码，需自备原版素材、自行编译。",
    "why_it_works": [
        "保留原版玩法与兼容原版存档，让老玩家零成本迁移",
        "现代工程改进（宽屏/联机/加速）让经典 IP 在当代保持活力",
        "开源可读可改，社区能持续维护与扩展",
    ],
    "playbook": [
        "重实现优先兼容原版数据格式，降低迁移门槛",
        "把工程质量改进（分辨率/联机/速度）作为差异点而非重做玩法",
        "源码开放，把维护权交给社区",
    ],
    "uncertain": ["内部实现细节未公开", "原版素材版权需用户自备"],
}


def main():
    yes = "--yes" in sys.argv
    thin = open(DEEP, encoding="utf-8").read()
    print("源稿:", GM.body_char_count(thin), "字")
    thick, info = GT.expand_with_llm("zhihu", CASE, thin)
    if not thick:
        print("扩写失败:", str(info)[:400])
        return 1
    n = GM.body_char_count(thick)
    print("扩写:", n, "字 |", str(info)[:200])
    if n < GM.MIN_THICK_CHARS:
        print("未达厚度闸，未落盘")
        return 1
    if yes:
        with open(ZH, "w", encoding="utf-8", newline="") as f:
            f.write(thick)
        print("已落盘:", ZH)
    else:
        print("dry-run，未写盘")
    return 0


if __name__ == "__main__":
    sys.exit(main())
