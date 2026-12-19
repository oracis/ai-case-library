# -*- coding: utf-8 -*-
"""CSDN 3dplotter 改稿：LLM 按纯工程调性重写，过 csdn_rules 闸才落盘。

背景：原稿通篇讲定价/收入/毛利/现金流 ⇒ csdn_rules 判「商业化叙述过重」
（35 处 > 上限 6）。改为纯工程拆解，数字零编造（素材无非价格工程事实）。
默认 dry-run；--yes 才写盘。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
import ai_verify as A       # noqa: E402
import csdn_rules as CR     # noqa: E402
import gen_platform_md as GM  # noqa: E402

TITLE = "# 把 3D 打印机改造成绘图仪：软件实现与兼容性工程拆解"

MAT = """产品名：3dplotter
一句话：把 3D 打印机改造成绘图仪的开源软件
做什么：在既有 3D 打印机硬件上加一层控制软件，让它听懂绘图指令，用笔尖替代挤出头作画
工程要点：机械结构复用（平面精确移动执行头）、固件指令适配、机型/固件版本/操控面板差异的兼容性工程、
优化预设与自定义板两条配置路径、多格式与多机型适配、导出流程
不公开的事实：内部实现细节、团队、成本、定价、收入均未在素材中给出，不得编造。"""

SYS = ("你是技术博客作者。只写工程实现与架构拆解，不谈价格、收入、毛利、订阅、变现、商业模式、"
       "客单价、转化率。不写任何金额数字。不写来源出处或官网链接。用朴实中文，2000 字以上，"
       "按小节组织。不得编造素材里没有的具体数字。")

USER = MAT + ("\n\n请写一篇纯工程向的 CSDN 技术拆解，主题：把 3D 打印机改造成绘图仪的软件实现路径与"
              "兼容性工程。全部聚焦技术实现：机械结构复用、固件指令层、机型适配、预设与自定义配置的"
              "产品结构、格式与导出。禁止出现任何商业/价格/收入内容。")


def main():
    yes = "--yes" in sys.argv
    for i in range(3):
        raw = A.llm([{"role": "system", "content": SYS},
                     {"role": "user", "content": USER}], temperature=0.4, max_tokens=5000)
        txt = re.sub(r"^\s*```[a-zA-Z]*\s*$", "", raw, flags=re.M).strip()
        if not txt.startswith("# "):
            txt = TITLE + "\n\n" + txt
        lines = txt.split("\n")
        title = lines[0][2:]
        body = "\n".join(lines[1:])
        r = CR.scan(title, body)
        n = GM.body_char_count(body)
        print("尝试 %d 字数=%d block=%s" % (
            i + 1, n, [(b["rule"], b["count"]) for b in r["block"]]))
        if not r["block"] and n >= 2000:
            p = os.path.join(ROOT, "drafts", "newbatch", "csdn", "3dplotter.md")
            if yes:
                with open(p, "w", encoding="utf-8", newline="") as f:
                    f.write(txt)
                print("CLEAN 已落盘:", os.path.relpath(p, ROOT))
            else:
                print("CLEAN (dry，未写盘)")
            return 0
    print("三次均未过闸，未落盘")
    return 1


if __name__ == "__main__":
    sys.exit(main())
