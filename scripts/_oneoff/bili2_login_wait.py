#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站二号扫码登录值守：起 9224（headed）→ 停在登录页 → 轮询登录态。

为什么要单独一支：`chrome-bili2-profile` 的会话 2026-12-01 12:5x 已失效
（`member.bilibili.com` 直接 302 到 passport），改封面/发布全都做不了。
B站没有免密续期，只有人工扫码一次。

⚠ 本机限制：Chrome 随「起它的那个前台命令」结束被整组回收，所以本脚本
必须在后台托管任务里长跑（不要 detach Chrome，让它做本进程的子进程），
登录成功后再由调用方连 9224 继续干活。

用法：
    python -X utf8 scripts/_oneoff/bili2_login_wait.py --timeout 900
退出码 0 = 已登录；2 = 超时未登录。
"""
import argparse
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import chrome_cdp_launch as L      # noqa: E402
import wechat_publish as wp        # noqa: E402

PORT = 9224
PROFILE = os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile")
LOGIN_URL = ("https://passport.bilibili.com/login"
             "?gourl=https%3A%2F%2Fmember.bilibili.com%2Fplatform%2Fhome")


def port_alive(port):
    import urllib.request
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        op.open("http://127.0.0.1:%d/json/version" % port, timeout=2).read(64)
        return True
    except Exception:                                        # noqa: BLE001
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()

    L.clear_proxy()
    proc = None
    if not port_alive(PORT):
        L.remove_lock(PROFILE)
        chrome, label = L.pick_chrome()
        if not chrome:
            raise SystemExit("找不到 Chrome")
        # 🚨 必须显式 headless=False：build_args 默认加 --headless=new，
        #   无头 Chrome 没有窗口，用户无处扫码（13:2x 踩过，白等两轮）。
        proc = subprocess.Popen(
            L.build_args(chrome, PROFILE, port=PORT, headless=False),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL)
        print("9224 启动中（%s）…" % label, flush=True)
        if not L.wait_cdp(proc, timeout=60, port=PORT):
            raise SystemExit("9224 没起来")

    cdp = wp.CDP(PORT)
    tid = cdp.new_target(LOGIN_URL)["id"]
    cdp.connect_target(tid)
    print("已打开登录页 —— 请在浏览器窗口里扫码登录 B站二号（账号：二号，非一号）",
          flush=True)

    js = ("(async()=>{const r=await fetch('https://api.bilibili.com/x/web-interface/nav',"
          "{credentials:'include'});const j=await r.json();"
          "return JSON.stringify({code:j.code,isLogin:(j.data||{}).isLogin,"
          "uname:(j.data||{}).uname,mid:(j.data||{}).mid})})()")
    deadline = time.time() + a.timeout
    while time.time() < deadline:
        time.sleep(8)
        try:
            raw = str(cdp.eval(js, refresh_context=True))
            print("  poll %s" % raw[:120], flush=True)
            if '"isLogin":true' in raw.replace(" ", ""):
                print("LOGIN_OK %s" % raw[:160], flush=True)
                print("（本进程继续守着 Chrome，别结束任务）", flush=True)
                # 保持 Chrome 存活：等到超时或调用方用完
                while time.time() < deadline:
                    time.sleep(10)
                print("值守到超时，退出（Chrome 随之回收）", flush=True)
                return 0
        except Exception as e:                               # noqa: BLE001
            print("  poll 异常 %r" % (e,), flush=True)
    print("LOGIN_TIMEOUT", flush=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
