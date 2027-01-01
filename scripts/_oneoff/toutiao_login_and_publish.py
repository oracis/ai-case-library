# -*- coding: utf-8 -*-
"""一体化：同一进程起有头 Chrome → 检测/等待头条登录 → 直接 cmd_publish。

避免 login --open 退出时收掉 Chrome、publish 子进程重起丢登录态的坑。
"""
import os
import sys
import time
from argparse import Namespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"  # 有头，用户能看到登录页

import wechat_publish as wp
import chrome_cdp_launch as cl
import toutiao_publish as tt

CASE = "ext-ep-012-openra"
PROFILE = cl.PLAT_PROFILE
PORT = tt.CDP_PORT


def main():
    # 1. 起有头 Chrome（若 9223 已有实例则复用）
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=PORT, profile=PROFILE)
    print("[一体化] Chrome 就绪 port=%d profile=%s" % (PORT, PROFILE), flush=True)

    # 2. 打开头条首页检测登录，掉登录则等扫码（最多 900s）
    cdp, t = tt._open(tt.TT_HOME, wait=8)
    href = cdp.eval("location.href") or ""
    if "/auth/page/login" in href or "login" in href.lower():
        print("[一体化] 未登录，登录页已打开，请扫码（最多 900s）…", flush=True)
        deadline = time.time() + 900
        last = ""
        while time.time() < deadline:
            time.sleep(6)
            try:
                href = cdp.eval("location.href") or ""
            except Exception:
                continue
            if href != last:
                last = href
                print("  · 当前：%s" % href[:90], flush=True)
            if "/auth/page/login" not in href and "login" not in href.lower():
                print("[一体化] ✓ 登录成功：%s" % href[:80], flush=True)
                break
        else:
            print("[一体化] ✗ 900s 未登录", flush=True)
            return 1
    else:
        print("[一体化] ✓ 已登录：%s" % href[:80], flush=True)

    # 3. 同一浏览器实例内直接发布
    args = Namespace(
        case=CASE, near=1, all=False, skip=None, dry=False, yes=True,
        force=False, no_cover=False, api=False,
    )
    print("[一体化] 开始发布 %s …" % CASE, flush=True)
    rc = tt.cmd_publish(args)
    print("[一体化] cmd_publish 返回：%r" % rc, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
