# -*- coding: utf-8 -*-
"""CSDN 3dplotter 改稿：LLM 按纯工程调性重写，过 csdn_rules 闸才落盘。

背景：原稿通篇讲定价/收入/毛利/现金流 ⇒ csdn_rules 判「商业化叙述过重」
（35 处 > 上限 6）。改为纯工程拆解，数字零编造（素材无非价格工程事实）。
默认 dry-run；--yes 才写盘；--salvage 只修已落盘的带壳草稿，不调模型。

2026-12-19 事故（本条修的是它）：LLM 返回的不是 Markdown 而是
`{"thought": "...", "content": "..."}` JSON 外壳，原版脚本把整段 JSON 当正文
写进 drafts/newbatch/csdn/3dplotter.md（5 行 7822 字节，content 里是字面量
\\n\\n 转义）。CR.scan 按整行扫不出问题、GM.body_char_count 被转义字符拉长
到 2000+ 骗过厚度闸 ⇒ 带壳草稿一路发布成 CSDN 172746981。修法照抄同一天
_oneoff/rewrite_tc_rejected_20261219.py 的 unwrap 口径：先拆壳取 content，
拆不出正文就重试（不能把壳当正文落盘），再加一道外壳残留检查。
"""
import json
import os
import re
import shutil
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

# 外壳残留字样：正文里出现任一个就说明还没拆干净（正常中文正文不会带 JSON 键名或字面量 \n\n）
SHELL_MARKERS = ('"thought"', '"content":', "\\n\\n")


def unwrap(raw):
    """拆掉模型偶尔包的外壳：```fence``` 与 {"thought":..., "content":...} JSON。

    与 _oneoff/rewrite_tc_rejected_20261219.py 同一口径：先剥代码围栏，是 JSON
    就取 content/body/article/text/markdown 里最长的那段；拆不出正文返回 ''，
    由调用方按失败重试 —— 绝不能把壳当正文写盘。
    """
    txt = re.sub(r"^\s*```[a-zA-Z]*\s*$", "", raw or "", flags=re.M).strip()
    if txt.startswith("{"):
        try:
            d = json.loads(txt[txt.index("{"):])
        except Exception:      # noqa: BLE001
            # 尾部有杂物时只截到最后一个 } 再试一次
            try:
                d = json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
            except Exception:  # noqa: BLE001
                return ""
        if isinstance(d, dict):
            for k in ("content", "body", "article", "text", "markdown"):
                v = d.get(k)
                if isinstance(v, str) and len(v.strip()) >= 200:
                    return v.strip()
            return ""
    return txt


def is_shell(s):
    return any(m in s for m in SHELL_MARKERS)


def to_body(txt):
    """拆包后的文本 → 正文：剥掉开头重复的标题行（`# 标题`，或不带 # 的裸标题行）。

    裸标题行判据：首个非空行不以 `#` 开头、≤50 字、不含「。」「，」（句子标点）——
    3dplotter 的 content 开头就是「把 3D 打印机改造成绘图仪的软件实现路径与兼容性工程」，
    27 字、无句读，属于标题复述，标题统一用 TITLE，不留这行凑字数。
    """
    t = (txt or "").strip()
    lines = t.split("\n")
    if lines and lines[0].startswith("# "):
        t = "\n".join(lines[1:]).strip()
        lines = t.split("\n")
    if lines and not lines[0].startswith("#") and len(lines[0]) <= 50 \
            and "。" not in lines[0] and "，" not in lines[0]:
        t = "\n".join(lines[1:]).strip()
    return t


def gate(title, body):
    """过闸三查：外壳残留 / csdn_rules block / 厚度 ≥2000。返回 (ok, 摘要行)。"""
    r = CR.scan(title, body)
    n = GM.body_char_count(body)
    shell = is_shell(body)
    ok = (not shell) and (not r["block"]) and n >= 2000
    return ok, (n, [(b["rule"], b["count"]) for b in r["block"]], shell)


def salvage(yes):
    """把已落盘但带 JSON 外壳的草稿剥壳写回（不重新调模型）。

    只修本地 drafts/newbatch/csdn/3dplotter.md；写前备份到 tmp/，写后回读校验。
    线上那篇（CSDN 172746981）不由本函数改，另行处理。
    """
    p = os.path.join(ROOT, "drafts", "newbatch", "csdn", "3dplotter.md")
    s = open(p, encoding="utf-8").read()
    title = TITLE[2:].strip()
    # 落盘时文件头是 `# 标题\n\n`，后面才是那次 LLM 的原始输出
    rest = re.sub(r"^\s*#\s+.*\n+", "", s, count=1).strip()
    body = to_body(unwrap(rest))
    if not body:
        print("✗ 拆不出正文（不是 JSON 壳？）")
        return 1
    ok, (n, block, shell) = gate(title, body)
    print("剥壳后：字数=%d block=%s 外壳残留=%s 前 40 字=%r"
          % (n, block, shell, body[:40]))
    if not ok:
        print("✗ 不过闸，不写回")
        return 1
    if not yes:
        print("CLEAN (dry，未写盘；加 --yes 才写)")
        return 0
    bdir = os.path.join(ROOT, "tmp", "csdn_3dplotter_shell_backup_20261220")
    os.makedirs(bdir, exist_ok=True)
    bak = os.path.join(bdir, "3dplotter.md.jsonleak.bak")
    if not os.path.isfile(bak):        # 原始带壳稿只备份一次，重跑不覆盖证据
        shutil.copy(p, bak)
    out = TITLE + "\n\n" + body + "\n"
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    back = open(p, encoding="utf-8").read()
    good = back == out and not is_shell(back) and back.startswith(TITLE + "\n\n")
    print("已写回:", os.path.relpath(p, ROOT), "| 回读", "OK" if good else "FAIL",
          "| bytes", len(back.encode("utf-8")), "| 备份", os.path.relpath(bak, ROOT))
    return 0 if good else 1


def main():
    yes = "--yes" in sys.argv
    if "--salvage" in sys.argv:
        return salvage(yes)
    for i in range(3):
        raw = A.llm([{"role": "system", "content": SYS},
                     {"role": "user", "content": USER}], temperature=0.4, max_tokens=5000)
        txt = unwrap(raw)
        if not txt:
            print("尝试 %d 拆不出正文（LLM 返回空或只有外壳），重试" % (i + 1))
            continue
        body = to_body(txt)
        title = TITLE[2:].strip()
        ok, (n, block, shell) = gate(title, body)
        print("尝试 %d 字数=%d block=%s 外壳残留=%s" % (i + 1, n, block, shell))
        if ok:
            p = os.path.join(ROOT, "drafts", "newbatch", "csdn", "3dplotter.md")
            if yes:
                with open(p, "w", encoding="utf-8", newline="") as f:
                    f.write(TITLE + "\n\n" + body + "\n")
                print("CLEAN 已落盘:", os.path.relpath(p, ROOT))
            else:
                print("CLEAN (dry，未写盘)")
            return 0
    print("三次均未过闸，未落盘")
    return 1


if __name__ == "__main__":
    sys.exit(main())
