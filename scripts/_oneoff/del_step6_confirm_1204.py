import os, sys, time, json, base64, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
p=[t for t in tabs if t.get("type")=="page" and "appmsgpublish?sub=list" in t.get("url","")][0]
cdp.connect_target(p["id"])
# 点确认弹窗的"确定"（绿色按钮）
r=cdp.eval(r"""(function(){
  var ds=[].slice.call(document.querySelectorAll('[class*=dialog],[role=dialog],[class*=modal],[class*=confirm]'));
  for(var i=0;i<ds.length;i++){
    var e=ds[i];var rr=e.getBoundingClientRect();if(rr.width<50)continue;
    var t=(e.innerText||'');
    if(t.indexOf('删除后用户将无法访问')>=0){
      var btns=[].slice.call(e.querySelectorAll('button,a,span'));
      for(var j=0;j<btns.length;j++){
        var bt=(btns[j].innerText||'').trim();
        if(bt==='确定'&&btns[j].getBoundingClientRect().width>0){btns[j].click();return 'CONFIRM_CLICKED';}
      }
    }
  }
  return 'NO_CONFIRM_BTN';
})()""", refresh_context=True)
print("CONFIRM:", r, flush=True)
time.sleep(3)
# 抓扫码框或结果
d=cdp.eval(r"""(function(){
  var out={bodyTail:(document.body.innerText||'').slice(-400)};
  var ifr=document.querySelectorAll('iframe');
  out.iframes=ifr.length;
  out.hasQR=(document.body.innerHTML.indexOf('qrcode')>=0||document.body.innerHTML.indexOf('扫码')>=0);
  var ds=document.querySelectorAll('[class*=dialog],[role=dialog]');
  var texts=[];for(var i=0;i<ds.length;i++){var e=ds[i];if(e.getBoundingClientRect().width>50){var t=(e.innerText||'').trim();if(t)texts.push(t.slice(0,160));}}
  out.dialogs=texts.slice(-3);
  return JSON.stringify(out);
})()""", refresh_context=True)
print("AFTER:", d, flush=True)
resp=cdp.send("Page.captureScreenshot",{"format":"png"})
open(ROOT+"/tmp/pm_del_after_1204.png","wb").write(base64.b64decode(resp["result"]["data"]))
print("SHOT_SAVED", flush=True)
print("DONE", flush=True)
