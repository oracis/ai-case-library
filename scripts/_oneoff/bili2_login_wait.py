#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站二号扫码登录值守 —— **薄封装**，判据全部在 `login_guard.py`。

为什么改成薄封装
----------------
12-01 这支脚本自己起 Chrome、自己轮询，于是把「起成无头」的错误又埋了一遍
（`build_args()` 默认 `--headless=new`，无头没有窗口，扫码请求等于让人对着空气扫）。
同一件事写两遍，判据就会漂移。
⇒ 现在窗口判据、cookie 判据、nav 判据只有 `login_guard` 一份实现，
  本脚本只负责「B站二号 = 9224」这一个绑定。

它会做四件事，顺序不能换：
  1. 9224 没起 → 以 **headed** 拉起（有头才有窗口）
  2. **实测窗口可见**，不可见直接中止（这一步以前要白等 40 分钟）
  3. 已登录就直接返回；否则开一个干净登录页等你扫
  4. 只读轮询 nav（**不 reload**，刷新会让二维码失效）

用法：
    python -X utf8 scripts/_oneoff/bili2_login_wait.py --timeout 900
退出码：0 已登录 / 3 未登录 / 4 端口不通 / 5 无可见窗口。
⚠ 本机 Chrome 随「起它的那个前台命令」结束被整组回收，所以要在**受管后台任务**
  里长跑；登录成功后进程继续挂着（`--hold-after` 的等价行为），别急着结束任务。
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import login_guard as G  # noqa: E402

PORT = 9224


def main():
    ap = argparse.ArgumentParser(description="B站二号（9224）扫码值守")
    ap.add_argument("--timeout", type=int, default=900,
                    help="最长等待秒数；登录成功后仍会挂到此时刻")
    ap.add_argument("--interval", type=int, default=8, help="轮询间隔秒")
    a = ap.parse_args()

    print("■ B站二号：端口 %d / profile %s"
          % (PORT, G.spec_of(PORT)["profile"]), flush=True)
    return G.wait_login(PORT, timeout=a.timeout, interval=a.interval,
                        open_page=True, launch=True, hold_after=True)


if __name__ == "__main__":
    sys.exit(main())
