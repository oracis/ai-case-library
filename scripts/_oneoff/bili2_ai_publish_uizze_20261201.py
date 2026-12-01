#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站二号 AI case 发布（uizze 2026-12-01）——复用 9224 启动，回读按已发表列表。

为什么不直接跑 bili2_fifo_once.py：
  ① 它不透传 --case / --allow-same-kind，档期「轮到游戏无稿」会先拦住；
  ② 它的 readback() 只认游戏仓台账，AI case 不写那本账 ⇒ 会误报「没跑通」。

判据：publish_one 退出码 0 + 空间已发表列表按标题唯一命中 + 本仓 db 新增
published 行。匿名 `read/cv<aid>` 是 SPA 壳，不作回读源。

用法：NO_PROXY='*' python -X utf8 scripts/_oneoff/bili2_ai_publish_uizze_20261201.py --go
"""
import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)

CASE = "uizze"
TITLE = "编码代理也需要看图：一个把设计参考做成工具调用的服务"
PORT = 9224
PROFILE = os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()

    import bili2_fifo_once as F
    import publish_slot as SLOT
    import wechat_publish as wp  # noqa: F401  (CDP 类在下面 from 里用)
    from wechat_publish import CDP

    ok, why = F.ensure_cdp()
    print("[cdp] %s" % why, flush=True)
    if not ok:
        return 1

    before = {r[1] for r in SLOT.records("bilibili2")}
    env = dict(os.environ, CDP_BILI_PORT=str(PORT), CDP_PLAT_PROFILE=PROFILE,
               NO_PROXY="*", no_proxy="*")
    cmd = [sys.executable, "-X", "utf8", os.path.join(SCRIPTS, "publish_one.py"),
           "--platform", "bilibili2", "--case", CASE, "--allow-same-kind"]
    if a.go:
        cmd.append("--yes")
    print("[发布] %s" % " ".join(cmd[-5:]), flush=True)
    rc = subprocess.call(cmd, cwd=ROOT, env=env)
    print("[发布] rc=%d" % rc, flush=True)
    if not a.go or rc != 0:
        return rc

    # 独立回读：空间已发表列表（公开接口，不看脚本自报、不看游戏仓账）
    cdp = CDP(PORT)
    import bili_draft_api as BA
    arts = BA.list_published_articles(cdp, max_page=2)
    hits = [x for x in arts if TITLE[:12] in (x.get("title") or "")]
    print("[回读] 已发表列表 %d 条，标题命中 %d 条" % (len(arts), len(hits)), flush=True)
    for h in hits[:3]:
        print("   id=%s title=%s" % (h.get("id"), h.get("title")), flush=True)
    rows = [r for r in SLOT.records("bilibili2") if r[1] not in before]
    print("[台账] 新增 %s" % (rows or "无"), flush=True)
    return 0 if hits and rows else 1


if __name__ == "__main__":
    sys.exit(main())
