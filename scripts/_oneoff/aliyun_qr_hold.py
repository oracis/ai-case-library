# -*- coding: utf-8 -*-
"""重新起 9228（chrome-yun-profile），打开阿里云登录页，提取二维码，保持浏览器存活供扫码。"""
import os, sys, time, base64
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import yun_draft_cdp as Y
import wechat_publish as wp

# 只用 Y._connect() 起浏览器（返回对象方法少），页面操作全用 wp.CDP(9228)
Y._connect()
cdp = wp.CDP(9228)
print("CDP_READY", flush=True)

LOGIN = "https://account.aliyun.com/login/login.htm"
tid = None
for t in cdp.list_targets():
    if "aliyun.com" in (t.get("url") or ""):
        tid = t["id"]
        break
if not tid:
    tid = cdp.new_target(LOGIN)["id"]
    print("NEW_TAB", flush=True)

sub = wp.CDP(9228)
sub.connect_target(tid)
url = sub.eval("location.href") or ""
print("URL0=%s" % url[:100], flush=True)
if "login" not in url:
    sub.send("Page.navigate", {"url": LOGIN})
    time.sleep(5)

qr = ""
txt = ""
for i in range(15):
    time.sleep(2)
    try:
        txt = sub.eval("document.body.innerText", refresh_context=True) or ""
        src = sub.eval('(document.querySelector("img[alt=二维码]")||{}).src||""') or ""
    except Exception as e:
        print("WAIT_ERR=%s" % str(e)[:60], flush=True)
        continue
    if src and src.startswith("data:image/png;base64,"):
        qr = src
        break
if qr:
    raw = base64.b64decode(qr.split(",", 1)[1])
    open(os.path.join(ROOT, "tmp", "aliyun_qr_new.png"), "wb").write(raw)
    print("QR_SAVED bytes=%d" % len(raw), flush=True)
    print("PAGE_TEXT=%s" % txt[:120].replace("\n", " | "), flush=True)
else:
    print("NO_QR text=%s" % (txt or "")[:150].replace("\n", " | "), flush=True)

print("HOLD_900s_FOR_SCAN", flush=True)
time.sleep(900)
