# -*- coding: utf-8 -*-
"""有头打开公众号后台，判断登录态；未登录则截图二维码给用户扫。"""
import sys, os, time
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["CHROME_HEADED"] = "1"   # 有头，用户能扫码
import wechat_publish as wp
wp._autostart_chrome_if_needed(port=9222)

cdp = wp.CDP(9222)
tid = cdp.new_target("https://mp.weixin.qq.com/")["id"]
ok = cdp.connect_target(tid)
print("connect_target:", ok)
time.sleep(7)
href = cdp.eval("location.href")
print("当前 URL:", href)
tok = cdp.eval("(location.href.match(/token=(\\d+)/)||[])[1] || ''")
print("token:", (tok[:24] if tok else "(无)"))
shot = ROOT + "/tmp/wechat_login_20261211.png"
wp._screenshot(cdp, shot)
print("截图:", shot)
