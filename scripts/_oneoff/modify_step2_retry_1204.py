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
if not p: print("NO_PUB_TAB",flush=True); raise SystemExit(2)
# 刷新页面清弹窗
cdp.connect_target(p["id"])
cdp.eval("location.reload()", refresh_context=True)
time.sleep(8)
# 重新连（刷新后 context 变了）
cdp.connect_target(p["id"])
# 确认无遮挡 modal
r0=cdp.eval(r"""(function(){
  var vis=function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0};
  var ds=document.querySelectorAll('[class*=dialog],[class*=modal],[role=dialog]');
  var cnt=0; for(var i=0;i<ds.length;i++){if(vis(ds[i]))cnt++;}
  var tip=[].slice.call(document.querySelectorAll('.weui-desktop-tooltip')).filter(function(e){return (e.innerText||'').indexOf('还可以修改')>=0});
  return JSON.stringify({visibleModals:cnt,modifyTips:tip.length});
})()""", refresh_context=True)
print("PRE:", r0, flush=True)
# 精确定位并点击（用 dispatchEvent 触发 click，绕开遮挡）
r1=cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));
  var titleEl=null;
  for(var i=0;i<all.length;i++){
    var e=all[i];
    if(e.children.length===0 && (e.textContent||'').indexOf('品牌开始问')>=0){titleEl=e;break;}
  }
  if(!titleEl) return 'NO_TITLE';
  var card=titleEl; for(var k=0;k<6 && card;k++) card=card.parentElement;
  var tips=[].slice.call(card.querySelectorAll('.weui-desktop-tooltip'));
  var tip=null; for(var j=0;j<tips.length;j++){if((tips[j].innerText||'').indexOf('还可以修改')>=0){tip=tips[j];break;}}
  if(!tip) return 'NO_TIP';
  var btn=tip.parentElement.querySelector('button.weui-desktop-opr-btn');
  if(!btn) return 'NO_BTN';
  btn.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window}));
  return 'DISPATCHED';
})()""", refresh_context=True)
print("CLICK:", r1, flush=True)
time.sleep(8)
# 报告 tabs
tabs=json.loads(op.open("http://127.0.0.1:9222/json/list",timeout=3).read())
for t in tabs:
    if t.get("type")=="page" and "mp.weixin.qq.com" in t.get("url",""):
        print("TAB:", t.get("url","")[:150], "|", t.get("title","")[:40], flush=True)
# 检查当前页编辑器/弹层
cdp.connect_target(p["id"])
r2=cdp.eval(r"""(function(){
  var eds=[].slice.call(document.querySelectorAll('[contenteditable=true],#js_editor'));
  var vis=function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0};
  var ds=document.querySelectorAll('[class*=dialog],[role=dialog]');
  var dt=[]; for(var i=0;i<ds.length;i++){if(vis(ds[i])){var t=(ds[i].innerText||'').trim().slice(0,100);if(t)dt.push(t);}}
  return JSON.stringify({url:location.href,editors:eds.map(function(e){return {id:e.id,len:(e.innerText||'').length}}),dialogs:dt.slice(-3)});
})()""", refresh_context=True)
print("AFTER:", r2, flush=True)
print("DONE", flush=True)
