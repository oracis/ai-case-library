import os, sys, time, json, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def pub_tab():
    tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
    p=[t for t in tabs if t.get("type")=="page" and "appmsgpublish?sub=list" in t.get("url","")]
    return p[0] if p else None

p=pub_tab()
if not p:
    print("NO_PUB_TAB",flush=True); raise SystemExit(2)
cdp.connect_target(p["id"])
# 1. 关掉账号切换弹窗（查所有元素）
r1=cdp.eval(r"""(function(){
  var els=[].slice.call(document.querySelectorAll('*'));
  for(var i=0;i<els.length;i++){
    var e=els[i], t=(e.innerText||'').trim();
    if(e.children.length===0 && t==='我知道了' && e.getBoundingClientRect().width>0){e.click();return 'CLOSED:'+e.tagName;}
  }
  return 'NO_CLOSE';
})()""", refresh_context=True)
print("CLOSE_DIALOG:", r1, flush=True)
time.sleep(1)
# 2. 精确定位目标文章的修改按钮
r2=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));
  var titleEl=null;
  for(var i=0;i<all.length;i++){
    var e=all[i];
    if(e.children.length===0 && (e.textContent||'').indexOf('品牌开始问')>=0){titleEl=e;break;}
  }
  if(!titleEl) return 'NO_TITLE';
  var card=titleEl;
  for(var k=0;k<6 && card;k++) card=card.parentElement;
  var tips=[].slice.call(card.querySelectorAll('.weui-desktop-tooltip'));
  var tip=null;
  for(var j=0;j<tips.length;j++){ if((tips[j].innerText||'').indexOf('还可以修改')>=0){tip=tips[j];break;} }
  if(!tip) return 'NO_TIP_IN_CARD';
  var btn=tip.parentElement.querySelector('button');
  if(!btn) return 'NO_BTN_IN_TIP';
  btn.click();
  return 'CLICKED_MODIFY_BTN';
})()""", refresh_context=True)
print("MODIFY_CLICK:", r2, flush=True)
time.sleep(6)
# 3. 报告 tabs 变化
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
for t in tabs:
    if t.get("type")=="page" and "mp.weixin.qq.com" in t.get("url",""):
        print("TAB:", t.get("url","")[:150], "|", t.get("title","")[:40], flush=True)
print("DONE", flush=True)
