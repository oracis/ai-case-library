import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
# 复用发表记录页 tab
import urllib.request
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
pub=[t for t in tabs if t.get("type")=="page" and "appmsgpublish?sub=list" in t.get("url","")]
if not pub:
    print("NO_PUB_TAB",flush=True); raise SystemExit(2)
cdp.connect_target(pub[0]["id"])
r=cdp.eval(r"""(function(){
  var m=document.querySelector('.weui-desktop-dialog,[class*=dialog],[class*=modal]');
  var ed=document.querySelector('#js_editor,[contenteditable=true]');
  return JSON.stringify({
    url:location.href,
    dialogCnt:document.querySelectorAll('[class*=dialog],[class*=modal]').length,
    dialogText:m?(m.innerText||'').slice(0,300):'',
    hasEditor:!!ed,
    bodyTail:(document.body.innerText||'').slice(-300)
  });
})()""", refresh_context=True)
print("R:", r, flush=True)
print("DONE", flush=True)
