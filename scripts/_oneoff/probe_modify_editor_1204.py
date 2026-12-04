import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
url = "https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&token=%s&lang=zh_CN" % tok
tid = cdp.new_target(url)["id"]
cdp.connect_target(tid)
time.sleep(5)
# 点"还可以修改"图标按钮
r = cdp.eval(r"""(function(){
  var tips=[].slice.call(document.querySelectorAll('.weui-desktop-tooltip'));
  var tip=null;
  for(var i=0;i<tips.length;i++){ if((tips[i].innerText||'').indexOf('还可以修改')>=0){tip=tips[i];break;} }
  if(!tip) return 'NO_TIP';
  var btn=tip.parentElement.querySelector('button');
  if(!btn) return 'NO_BTN';
  btn.click();
  return 'CLICKED';
})()""", refresh_context=True)
print("CLICK:", r, flush=True)
time.sleep(5)
# 列出现在的 tabs，看是否开了新编辑器页
import urllib.request
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
for t in tabs:
    if t.get("type")=="page" and "mp.weixin.qq.com" in t.get("url",""):
        print("TAB:", t.get("url","")[:140], "|", t.get("title","")[:40], flush=True)
print("DONE", flush=True)
