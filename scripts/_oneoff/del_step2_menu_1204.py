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

# 点「⋯」更多菜单（i=4，path 以 M19 10.5 开头）
r1=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));
  var titleEl=null;
  for(var i=0;i<all.length;i++){var e=all[i];if(e.children.length===0&&(e.textContent||'').indexOf('品牌开始问')>=0){titleEl=e;break;}}
  if(!titleEl) return 'NO_TITLE';
  var card=titleEl; for(var k=0;k<8&&card;k++){if(card.querySelector('button'))break;card=card.parentElement;}
  var btns=[].slice.call(card.querySelectorAll('button'));
  var more=null;
  for(var j=0;j<btns.length;j++){var ph=btns[j].querySelector('svg path');var d=ph?(ph.getAttribute('d')||''):'';if(d.indexOf('M19 10.5')===0){more=btns[j];break;}}
  if(!more) return 'NO_MORE_BTN';
  more.click();
  return 'MORE_CLICKED';
})()""", refresh_context=True)
print("MORE:", r1, flush=True)
time.sleep(2)
# 列出展开后的菜单项
r2=cdp.eval(r"""(function(){
  var menus=document.querySelectorAll('[class*=dropdown],[class*=menu],[role=menu],[class*=popover]');
  var items=[];
  for(var i=0;i<menus.length;i++){
    var m=menus[i];var rr=m.getBoundingClientRect();
    if(rr.width<10) continue;
    var its=[].slice.call(m.querySelectorAll('li,a,button,span'));
    for(var j=0;j<its.length;j++){
      var t=(its[j].innerText||'').trim();
      if(t&&t.length<=12&&!items.some(function(x){return x.t===t})) items.push({t:t,rr:its[j].getBoundingClientRect().width>0});
    }
  }
  return JSON.stringify(items.slice(0,20));
})()""", refresh_context=True)
print("MENU_ITEMS:", r2, flush=True)
print("DONE", flush=True)
