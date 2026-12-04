import os, sys, time, json, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
p=[t for t in tabs if t.get("type")=="page" and "appmsgpublish?sub=list" in t.get("url","")][0]
cdp.connect_target(p["id"])

# 先拿到目标卡片中心坐标
box=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));
  var titleEl=null;
  for(var i=0;i<all.length;i++){var e=all[i];if(e.children.length===0&&(e.textContent||'').indexOf('品牌开始问')>=0){titleEl=e;break;}}
  if(!titleEl) return null;
  var card=titleEl; for(var k=0;k<8&&card;k++){if(card.querySelector('button'))break;card=card.parentElement;}
  if(!card) return null;
  var r=card.getBoundingClientRect();
  card.scrollIntoView({block:'center'});
  r=card.getBoundingClientRect();
  return JSON.stringify({x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2),w:Math.round(r.width),h:Math.round(r.height)});
})()""", refresh_context=True)
print("BOX:", box, flush=True)
if not box:
    print("NO_BOX", flush=True); raise SystemExit(2)
b=json.loads(box)
# 真实 hover
cdp.send("Input.dispatchMouseEvent",{"type":"mouseMoved","x":b["x"],"y":b["y"]})
time.sleep(2)
# 抓 hover 后新出现的按钮（原本 visibility:hidden 的）
r=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));
  var titleEl=null;
  for(var i=0;i<all.length;i++){var e=all[i];if(e.children.length===0&&(e.textContent||'').indexOf('品牌开始问')>=0){titleEl=e;break;}}
  var card=titleEl; for(var k=0;k<8&&card;k++){if(card.querySelector('button'))break;card=card.parentElement;}
  var btns=[].slice.call(card.querySelectorAll('button'));
  return JSON.stringify(btns.map(function(b,i){
    var ph=b.querySelector('svg path');var cs=getComputedStyle(b);
    return {i:i,tip:(b.parentElement&&b.parentElement.querySelector('.weui-desktop-tooltip')||{}).innerText||'',
            op:b.getAttribute('op')||'',vis:cs.visibility,opac:cs.opacity,
            d:ph?(ph.getAttribute('d')||'').slice(0,30):''};
  }));
})()""", refresh_context=True)
print("AFTER_HOVER:", r, flush=True)
print("DONE", flush=True)
