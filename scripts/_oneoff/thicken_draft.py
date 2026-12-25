#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI case 平台稿薄稿扩写（稳定名复用，禁带日期）。

读 drafts/newbatch/<platform>/<case>.md（没有就 GM.render 现拼），走
gen_thick.expand_with_llm 扩写到 2000+ 字并写回；带数字守卫 / meta_scrub /
调性注释（单一源都在 gen_thick / gen_platform_md 里）。

用法：
    python -X utf8 scripts/_oneoff/thicken_draft.py --platform cnblogs --case homy
    python -X utf8 scripts/_oneoff/thicken_draft.py --platform cnblogs --case homy --yes
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "_oneoff"))

import gen_platform_md as GM   # noqa: E402
import gen_thick as GT         # noqa: E402
import meta_scrub as MS        # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    cases = GM.load_cases()
    c = cases.get(a.case)
    if not c:
        raise SystemExit("cases.json 里没有 %s" % a.case)
    p = os.path.join(ROOT, "drafts", "newbatch", a.platform, a.case + ".md")
    if os.path.isfile(p):
        thin = open(p, encoding="utf-8").read()
        print("源稿:", os.path.relpath(p, ROOT), GM.body_char_count(thin), "字")
    else:
        thin = GM.render(a.platform, c)
        print("源稿: GM.render 现拼", GM.body_char_count(thin), "字")
    thick, info = GT.expand_with_llm(a.platform, c, thin)
    if not thick:
        raise SystemExit("扩写失败: %s" % str(info)[:400])
    n = GM.body_char_count(thick)
    print("扩写:", n, "字 |", {k: info.get(k) for k in ("deai", "scrubbed", "calls", "endpoint")})
    if n < GM.MIN_THICK_CHARS:
        raise SystemExit("未达厚度闸: %d" % n)
    if MS.scan(thick):
        raise SystemExit("命中来源元叙述红线: %s" % MS.scan(thick)[:3])
    if not a.yes:
        print("dry-run，未写盘；前 400 字:\n", thick[:400])
        return 0
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(thick)
    print("已写盘:", os.path.relpath(p, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
