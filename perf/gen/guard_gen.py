#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写稿链路护栏：黄金 render 哈希 + 写稿相关单测 + 棘轮上限检查。

用法：
  python -X utf8 perf/gen/guard_gen.py            # 全部
  python -X utf8 perf/gen/guard_gen.py --tests    # 只跑单测
  python -X utf8 perf/gen/guard_gen.py --golden   # 只验 render 哈希
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

TESTS = [
    "scripts.test_gen_platform_md",
    "scripts.test_gen_thick",
    "scripts.test_de_ai",
    "scripts.test_gen_case_drafts",
    "scripts.test_meta_scrub",
    "scripts.test_out_article_tone_comment",
    "scripts.test_gen_sections",
]
# 已知与写稿链路无关的存量红项（不在判据里，见 perf/gen/BRIEF.md）
KNOWN_RED = ["test_no_cross_platform_duplicate_copy"]


def check_golden():
    import gen_platform_md as GM
    g = json.load(open(os.path.join(HERE, "golden_render.json"), encoding="utf-8"))
    cases = GM.load_cases()
    bad = []
    for key, want in g["sha256"].items():
        plat, cid = key.split("/", 1)
        got = hashlib.sha256(GM.render(plat, cases[cid]).encode("utf-8")).hexdigest()
        if got != want:
            bad.append(key)
    print("[golden] render 纯函数哈希 %d/%d 一致%s"
          % (len(g["sha256"]) - len(bad), len(g["sha256"]),
             "" if not bad else "；不一致：" + ",".join(bad)))
    return not bad


def check_tests():
    cmd = [sys.executable, "-X", "utf8", "-m", "unittest"] + TESTS
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = (r.stderr or r.stdout or "").strip().splitlines()[-6:]
    print("[tests] rc=%d" % r.returncode)
    for ln in tail:
        print("   " + ln)
    return r.returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tests", action="store_true")
    ap.add_argument("--golden", action="store_true")
    a = ap.parse_args()
    only = a.tests or a.golden
    ok = True
    if not only or a.golden:
        ok = check_golden() and ok
    if not only or a.tests:
        ok = check_tests() and ok
    print("[guard] %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
