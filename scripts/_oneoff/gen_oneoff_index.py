#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""维护 scripts/_oneoff/INDEX.md（#415 存量命名治理对应表）。

背景
----
#415 把 _oneoff 下 164 个带日期脚本 git mv 成稳定语义名，并生成 INDEX.md
对应表（稳定名 ↔ 旧带日期名 ↔ 事故日期 ↔ CHANGELOG #N ↔ 用途）。当时生成
用的是会话内临时逻辑，脚本本体没落库；本脚本是它的固化版（同类改动改本脚本，
不开新文件——红线 #28）。

职责（以 INDEX.md 为准，反向校验现实）
------------------------------------
1. 主表每行「稳定名」文件必须真实存在；
2. `_oneoff/` 内不许再有带日期（*_20YYMMDD.py）的残留——有就是红线 #28 违例；
3. 治理工具（GOV_TOOLS 白名单，新建无旧名）必须登记在 INDEX.md 末尾
   「治理工具」节——缺了 `--apply` 自动追加，#N 按「最后一个在 CHANGELOG
   #N 小节正文里出现本名」推导（本脚本登记时推导自 #415 补记）；
4. 「治理工具」节登记的文件必须真实存在。

不校验 CHANGELOG #N 漂移：历史条目存在承接引用与旧名替换，自动推导误报多
（#N 以人工维护的表为准，改动走人工裁定）。

用法
----
    python scripts/_oneoff/gen_oneoff_index.py            # 干跑校验
    python scripts/_oneoff/gen_oneoff_index.py --apply    # 登记缺失的治理工具
"""
from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)

INDEX = os.path.join(HERE, "INDEX.md")
CHANGELOG = os.path.join(ROOT, "docs", "CHANGELOG.md")
TOOL_SECTION = "## 治理工具（新建，无旧名）"
#: 治理工具白名单：本目录新建（无旧名）的工具脚本，登记在「治理工具」节。
#: 新增治理工具时把名字加进这里。
GOV_TOOLS = ("gen_oneoff_index.py",)
#: 带日期命名的两种形态：完整日期 *_20YYMMDD.py；MMDD 短格式 *_MMDD.py
#: （12-31 二轮治理发现：MMDD 漏网 15 个，如 `_ab2_1220.py`、`*_1203.py`）。
#: 月份位限定 [01]，避开 9223/9228 等端口号、5052/7050 等其他 4 位数字后缀。
DATED = re.compile(r"(_20\d{6}|_[01]\d[0-3]\d)\.py$")


def read(p: str) -> str:
    with open(p, encoding="utf-8") as f:
        return f.read()


def parse_index(txt: str) -> list[dict]:
    """从主表（五列表）抓行：stable/old/date/no/purpose。"""
    rows = []
    for line in txt.splitlines():
        m = re.match(
            r"^\| `([^`]+)` \| `([^`]+)` \| ([^|]+) \| ([^|]+) \| (.*) \|$",
            line,
        )
        if m:
            rows.append(
                dict(
                    stable=m.group(1),
                    old=m.group(2),
                    date=m.group(3).strip(),
                    no=m.group(4).strip(),
                    purpose=m.group(5),
                )
            )
    return rows


def tool_section_rows(txt: str) -> list[str]:
    """「治理工具」节里登记的文件名。"""
    out: list[str] = []
    in_tool = False
    for line in txt.splitlines():
        if line.startswith(TOOL_SECTION):
            in_tool = True
            continue
        if in_tool and line.startswith("## "):
            break
        if in_tool and line.startswith("| `"):
            m = re.match(r"^\| `([^`]+)` \|", line)
            if m:
                out.append(m.group(1))
    return out


def chlog_sections() -> list[tuple[int, str]]:
    """[(#N, 该节正文)]，按 CHANGELOG 出现顺序。"""
    txt = read(CHANGELOG)
    heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"^## #(\d+)", txt, re.M)]
    out = []
    for i, (pos, no) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(txt)
        out.append((no, txt[pos:end]))
    return out


def derive_no(name: str, sections: list[tuple[int, str]]) -> str:
    """最后一个在 #N 小节正文里出现 name 的编号；对不上回 '--'。"""
    for no, body in reversed(sections):
        if name in body:
            return f"#{no}"
    return "--"


def docstring_head(path: str) -> str:
    """docstring 首个非空行；没有则（无 docstring）。"""
    txt = read(path)
    m = re.search(r'"""(.*)', txt)
    if not m:
        return "（无 docstring）"
    first = m.group(1).strip()
    if not first:  # """ 单独成行
        nxt = txt[m.end():].lstrip("\r\n")
        first = nxt.splitlines()[0].strip() if nxt else ""
    return first or "（无 docstring）"


def main() -> int:
    apply_mode = "--apply" in sys.argv[1:]
    txt = read(INDEX)
    rows = parse_index(txt)
    problems: list[str] = []

    # ① 主表稳定名必须存在
    for r in rows:
        if not os.path.isfile(os.path.join(HERE, r["stable"])):
            problems.append(f"主表文件不存在：{r['stable']}")

    # ② 带日期残留（红线 #28 违例，人工处理——先改名再登记）
    dated_left = [
        fn
        for fn in sorted(os.listdir(HERE))
        if fn.endswith(".py") and DATED.search(fn)
    ]
    if dated_left:
        problems.append("带日期残留：" + "、".join(dated_left) + "（红线 #28，先人工改名）")

    # ③④ 治理工具登记完整性
    tool_rows = tool_section_rows(txt)
    missing = [fn for fn in GOV_TOOLS if fn not in tool_rows]
    for fn in missing:
        problems.append(f"治理工具未登记：{fn}（--apply 追加进「治理工具」节）")
    for fn in tool_rows:
        if not os.path.isfile(os.path.join(HERE, fn)):
            problems.append(f"治理工具节文件不存在：{fn}")

    if apply_mode and missing:
        sections = chlog_sections()
        add = []
        for fn in missing:
            no = derive_no(fn, sections)
            purpose = docstring_head(os.path.join(HERE, fn))
            add.append(f"| `{fn}` | --（新建，无旧名） | -- | {no} | {purpose} |")
        block = (
            f"{TOOL_SECTION}\n\n"
            "| 稳定名 | 旧名 | 事故日期 | CHANGELOG #N | 用途 |\n"
            "|---|---|---|---|---|\n"
            + "\n".join(add)
            + "\n"
        )
        if TOOL_SECTION in txt:
            # 已有节：把缺的行插到该节表尾（节内最后一行表行之后）
            lines = txt.splitlines()
            last_tbl = max(
                i for i, l in enumerate(lines) if i > lines.index(TOOL_SECTION)
                and l.startswith("| `")
            )
            lines[last_tbl + 1:last_tbl + 1] = add
            txt = "\n".join(lines) + "\n"
        else:
            txt = txt.rstrip("\n") + "\n\n" + block
        with open(INDEX, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)
        print(f"[apply] 已追加进「治理工具」节：{'、'.join(missing)}")
        return 0

    if problems:
        print("[NG] INDEX.md 校验未过：")
        for p in problems:
            print("  -", p)
        return 1
    print(
        f"[OK] INDEX.md 校验全绿：主表 {len(rows)} 行 + 治理工具 {len(tool_rows)} 行，"
        f"文件齐全、无日期残留、治理工具已登记。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
