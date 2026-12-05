import os, sys, time, json, base64, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
art=[t for t in tabs if t.get("type")=="page" and "Xfz39M6I" in t.get("url","")]
if not art: print("NO_TAB",flush=True); raise SystemExit(2)
tid=art[0]["id"]; cdp.connect_target(tid)
# 滚到顶部
cdp.eval("window.scrollTo(0,0)", refresh_context=True)
time.sleep(1)
# 用 CDP Page.captureScreenshot
b64 = cdp.send("Page.captureScreenshot", {"format":"png","captureBeyondViewport":False})
if isinstance(b64, dict) and b64.get("data"):
    open(ROOT+"/tmp/pm_view_top_1204.png","wb").write(base64.b64decode(b64["data"]))
    print("SHOT_SAVED", flush=True)
else:
    print("SHOT_FAIL:", str(b64)[:200], flush=True)
# 同时读页面前 400 字可见文本
txt = cdp.eval("(function(){return (document.body.innerText||'').slice(0,400)})()", refresh_context=True)
print("BODY_HEAD:", repr(txt), flush=True)
print("DONE", flush=True)
