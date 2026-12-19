#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 20-0 生成护栏认的封面 out/articles/20-0-cover.png。

2026-12-19 修正（用户反馈「封面上的字不对，拆解海外第一篇是公众号用的」）：
原版误用 `wechat_publish._gen_cover`（公众号模板，右下角「拆解海外 · 第 1 篇」、
左上「CASE STUDY」）—— 那是公众号 2.35:1 专属，两朵云/头条/B站都是 16:9，
不该出现。改用头条模板 `toutiao_publish.tt_cover_html`（项目名 + 无金额介绍），
走 `gen_case_covers_20261201.py` 的离线无头渲染，两处都写：
  · out/toutiao/20-0/cover.png       （16:9 正统路径）
  · out/articles/20-0-cover.png      （两朵云实际读的路径）
已废弃的头图备份在 tmp/covers_wrong_wechat_20261219/。

用法：
    python scripts/_oneoff/gen_cover_20-0_20261219.py
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def main():
    # 复用正统批量封面脚本的 --only 路径（单一真理：模板/渲染/落盘都在那里）
    import subprocess
    r = subprocess.run(
        [sys.executable, "-X", "utf8",
         os.path.join(ROOT, "scripts", "_oneoff", "gen_case_covers_20261201.py"),
         "--only", "20-0", "--go"],
        cwd=ROOT)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
