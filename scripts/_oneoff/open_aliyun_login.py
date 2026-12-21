"""有头窗口打开阿里云后台，供用户扫码登录（一次性，12-21）。

复用 yun_finalize._connect(headed=True)：关无头实例、清代理/锁、起有头 Chrome。
打开阿里云文章编辑器页，保持窗口活着并轮询登录状态。
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import yun_finalize as Y  # noqa: E402

ALIYUN_NEW = "https://developer.aliyun.com/article/new"
HOLD = 900  # 15 分钟


def main():
    print("[open] 起有头 Chrome（关无头、清代理、清锁）...", flush=True)
    proc, cdp = Y._connect(headed=True)
    print("[open] 有头窗口已起，打开阿里云后台编辑器页...", flush=True)
    cdp.open(ALIYUN_NEW)
    print("[open] 请在弹出的窗口里扫码登录阿里云。"
          "脚本保持窗口 %ds 并监测登录状态。" % HOLD, flush=True)

    t0 = time.time()
    last_url = ""
    ok = False
    while time.time() - t0 < HOLD:
        try:
            url = str(cdp.eval("location.href") or "")
            if url != last_url:
                print("[url] %s" % url[:140], flush=True)
                last_url = url
            has_title = bool(cdp.eval("!!document.querySelector('#title')"))
            if has_title and "article/new" in url:
                if not ok:
                    print("[OK] 检测到编辑器已就绪（#title 存在）"
                          "—— 阿里云登录成功！", flush=True)
                    ok = True
        except Exception as e:
            print("[warn] eval: %s" % str(e)[:90], flush=True)
        time.sleep(3)
    print("[done] hold 结束（登录成功=%s）" % ok, flush=True)


if __name__ == "__main__":
    main()
