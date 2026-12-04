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

# 菜单已展开（上一步的会话已结束，菜单可能已收起）。重新 hover+点 ⋯，再点「删除」
box=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));var te=null;
  for(var i=0;i<all.length;i++){var e=all[i];if(e.children.length===0&&(e.textContent||'').indexOf('品牌开始问')>=0){te=e;break;}}
  var c=te;for(var k=0;k<8&&c;k++){if(c.querySelector('button'))break;c=c.parentElement;}
  c.scrollIntoView({block:'center'});
  var btns=[].slice.call(c.querySelectorAll('button'));var more=null;
  for(var j=0;j<btns.length;j++){var ph=btns[j].querySelector('svg path');var d=ph?(ph.getAttribute('d')||''):'';if(d.indexOf('M19 10.5')===0){more=btns[j];break;}}
  if(!more)return null;var r=more.getBoundingClientRect();
  return JSON.stringify({x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)});
})()""", refresh_context=True)
if not box: print("NO_MORE",flush=True); raise SystemExit(2)
b=json.loads(box)
cdp.send("Input.dispatchMouseEvent",{"type":"mouseMoved","x":b["x"],"y":b["y"]}); time.sleep(0.3)
for ev in ("mousePressed","mouseReleased"):
    cdp.send("Input.dispatchMouseEvent",{"type":ev,"x":b["x"],"y":b["y"],"button":"left","clickCount":1})
time.sleep(1.5)
# 点「删除」（精确文本，右侧可见菜单内）
r=cdp.eval(r"""(function(){
  var menus=[].slice.call(document.querySelectorAll('[class*=dropdown],[class*=menu],[role=menu],[class*=popup],[class*=popover]'));
  for(var i=0;i<menus.length;i++){
    var m=menus[i];var rr=m.getBoundingClientRect();
    if(rr.width<20||rr.left<700)continue;
    var its=[].slice.call(m.querySelectorAll('li,a,button,span,div'));
    for(var j=0;j<its.length;j++){
      var t=(its[j].innerText||'').trim();
      if(t==='删除'&&its[j].getBoundingClientRect().width>0){its[j].click();return 'DEL_CLICKED';}
    }
  }
  return 'NO_DEL_ITEM';
})()""", refresh_context=True)
print("DEL:", r, flush=True)
time.sleep(2)
# 抓确认弹窗
d=cdp.eval(r"""(function(){
  var ds=document.querySelectorAll('[class*=dialog],[role=dialog],[class*=modal]');
  var out=[];
  for(var i=0;i<ds.length;i++){var e=ds[i];var rr=e.getBoundingClientRect();if(rr.width>50&&rr.height>30){var t=(e.innerText||'').trim();if(t)out.push(t.slice(0,200));}}
  return JSON.stringify(out.slice(-3));
})()""", refresh_context=True)
print("DIALOG:", d, flush=True)
resp=cdp.send("Page.captureScreenshot",{"format":"png"})
open(ROOT+"/tmp/pm_del_confirm_1204.png","wb").write(base64.b64decode(resp["result"]["data"]))
print("SHOT_SAVED", flush=True)
print("DONE", flush=True)
