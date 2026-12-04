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

# 卡片内最后一个圆形图标按钮「⋯」= i=4（path M19 10.5 是三点）
box=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));var te=null;
  for(var i=0;i<all.length;i++){var e=all[i];if(e.children.length===0&&(e.textContent||'').indexOf('品牌开始问')>=0){te=e;break;}}
  var c=te;for(var k=0;k<8&&c;k++){if(c.querySelector('button'))break;c=c.parentElement;}
  c.scrollIntoView({block:'center'});
  var btns=[].slice.call(c.querySelectorAll('button'));
  var more=null;
  for(var j=0;j<btns.length;j++){var ph=btns[j].querySelector('svg path');var d=ph?(ph.getAttribute('d')||''):'';if(d.indexOf('M19 10.5')===0){more=btns[j];break;}}
  if(!more) return null;
  var r=more.getBoundingClientRect();
  return JSON.stringify({x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)});
})()""", refresh_context=True)
print("MORE_POS:", box, flush=True)
if not box: print("NO_MORE",flush=True); raise SystemExit(2)
b=json.loads(box)
cdp.send("Input.dispatchMouseEvent",{"type":"mouseMoved","x":b["x"],"y":b["y"]})
time.sleep(0.3)
for ev in ("mousePressed","mouseReleased"):
    cdp.send("Input.dispatchMouseEvent",{"type":ev,"x":b["x"],"y":b["y"],"button":"left","clickCount":1})
time.sleep(2)
# 抓所有可见的弹出菜单项（排除左侧导航，只取右侧/靠该坐标附近）
r=cdp.eval(r"""(function(){
  var menus=[].slice.call(document.querySelectorAll('[class*=dropdown],[class*=menu],[role=menu],[class*=popup],[class*=popover]'));
  var out=[];
  for(var i=0;i<menus.length;i++){
    var m=menus[i];var rr=m.getBoundingClientRect();
    if(rr.width<20||rr.height<10) continue;
    // 只看右侧（x>800）的菜单
    if(rr.left<700) continue;
    var its=[].slice.call(m.querySelectorAll('li,a,button,span,div'));
    var labels=[];
    for(var j=0;j<its.length;j++){var t=(its[j].innerText||'').trim();if(t&&t.length<=10&&labels.indexOf(t)<0)labels.push(t);}
    if(labels.length) out.push({left:Math.round(rr.left),top:Math.round(rr.top),labels:labels.slice(0,10)});
  }
  return JSON.stringify(out);
})()""", refresh_context=True)
print("POPUPS:", r, flush=True)
# 截图确认
resp=cdp.send("Page.captureScreenshot",{"format":"png"})
open(ROOT+"/tmp/pm_more_menu_1204.png","wb").write(base64.b64decode(resp["result"]["data"]))
print("SHOT_SAVED", flush=True)
print("DONE", flush=True)
