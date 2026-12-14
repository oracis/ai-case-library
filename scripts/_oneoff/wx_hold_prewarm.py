# -*- coding: utf-8 -*-
"""常驻 9222 并预热微信后台页拿到 token，供 send 复用，避免每次 autostart 冷启动卡死。"""
import os, sys, time
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import wechat_publish as wp

wp._autostart_chrome_if_needed(port=9222)
cdp = wp.CDP(9222)
print("CDP_READY", flush=True)
t0 = time.time()
tid, tok = wp._connect_mp(cdp)
print("TOKEN_OK=%s tid=%s elapsed=%.1fs" % (bool(tok), tid, time.time() - t0), flush=True)
# 打印当前 mp 页 URL 佐证
try:
    cdp.connect_target(tid)
    print("MP_URL=%s" % (cdp.eval("location.href") or "")[:110], flush=True)
except Exception as e:
    print("URL_ERR=%s" % str(e)[:60], flush=True)
print("HOLD_900s_FOR_SEND", flush=True)
time.sleep(900)
