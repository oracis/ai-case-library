import os, sys, time, json, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))

tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
p=[t for t in tabs if t.get("type")=="page" and "appmsgpublish?sub=list" in t.get("url","")]
if not p: print("NO_PUB_TAB",flush=True); raise SystemExit(2)
cdp.connect_target(p[0]["id"])
# 找目标卡片，列出它所有 button（含隐藏）
r=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));
  var titleEl=null;
  for(var i=0;i<all.length;i++){
    var e=all[i];
    if(e.children.length===0 && (e.textContent||'').indexOf('品牌开始问')>=0){titleEl=e;break;}
  }
  if(!titleEl) return 'NO_TITLE';
  var card=titleEl;
  for(var k=0;k<8 && card;k++){ if(card.querySelector('button')) break; card=card.parentElement; }
  if(!card) return 'NO_CARD';
  var btns=[].slice.call(card.querySelectorAll('button'));
  var arr=btns.map(function(b,i){
    var svg=b.querySelector('svg path');
    return {i:i,cls:(b.className||'').slice(0,80),title:b.getAttribute('title')||b.getAttribute('aria-label')||'',
            tip:(b.parentElement&&b.parentElement.querySelector('.weui-desktop-tooltip')||{}).innerText||'',
            pathHead:svg?(svg.getAttribute('d')||'').slice(0,40):''};
  });
  return JSON.stringify({cardTitle:(titleEl.textContent||'').slice(0,40),btnCount:btns.length,btns:arr});
})()""", refresh_context=True)
print("CARD:", r, flush=True)
print("DONE", flush=True)
