import os, sys, time, json, base64, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
cdp = wp.CDP(9222)
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def log(*a): print(*a, flush=True)
def shot(name):
    try:
        resp = cdp.send("Page.captureScreenshot", {"format": "png"})
        d = resp.get("result", {}).get("data")
        if d:
            open(ROOT + "/tmp/" + name, "wb").write(base64.b64decode(d))
            return True
    except Exception as e:
        log("SHOT_EXC", type(e).__name__, str(e))
    return False

def pub_tab():
    tabs = json.loads(op.open("http://127.0.0.1:9222/json/list", timeout=3).read())
    p = [t for t in tabs if t.get("type") == "page" and "appmsgpublish?sub=list" in t.get("url", "")]
    return p[0] if p else None

p = pub_tab()
if not p:
    log("NO_PUB_TAB"); raise SystemExit(2)
cdp.connect_target(p["id"])

# 0. 关掉任何残留弹窗（Esc + 点 ✕）
cdp.eval(r"""(function(){
  var xs=document.querySelectorAll('[class*=dialog] .weui-desktop-dialog__close,[class*=dialog] [class*=close]');
  for(var i=0;i<xs.length;i++){try{xs[i].click();}catch(e){}}
  return 'closed';
})()""", refresh_context=True)
time.sleep(1)
cdp.eval("location.reload()", refresh_context=True)
time.sleep(6)
cdp.connect_target(p["id"])
log("RELOADED; brand_present=", cdp.eval("(document.body.innerText||'').indexOf('品牌开始问')>=0", refresh_context=True))

# 1. hover 目标卡片并点 ⋯
box = cdp.eval(r"""(function(){
  var all=[].slice.call(document.querySelectorAll('*'));var te=null;
  for(var i=0;i<all.length;i++){var e=all[i];if(e.children.length===0&&(e.textContent||'').indexOf('品牌开始问')>=0){te=e;break;}}
  if(!te)return null;
  var c=te;for(var k=0;k<8&&c;k++){if(c.querySelector('button'))break;c=c.parentElement;}
  c.scrollIntoView({block:'center'});
  var btns=[].slice.call(c.querySelectorAll('button'));var more=null;
  for(var j=0;j<btns.length;j++){var ph=btns[j].querySelector('svg path');var d=ph?(ph.getAttribute('d')||''):'';if(d.indexOf('M19 10.5')===0){more=btns[j];break;}}
  if(!more)return null;var r=more.getBoundingClientRect();
  return JSON.stringify({x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)});
})()""", refresh_context=True)
log("MORE_BOX:", box)
if not box:
    log("NO_MORE"); raise SystemExit(3)
b = json.loads(box)
cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": b["x"], "y": b["y"]}); time.sleep(0.4)
for ev in ("mousePressed", "mouseReleased"):
    cdp.send("Input.dispatchMouseEvent", {"type": ev, "x": b["x"], "y": b["y"], "button": "left", "clickCount": 1})
time.sleep(2)

# 2. 列出当前所有可见「删除」候选（不限制容器）
cands = cdp.eval(r"""(function(){
  var els=[].slice.call(document.querySelectorAll('li,a,button,span,div'));
  var out=[];
  for(var i=0;i<els.length;i++){
    var e=els[i], t=(e.innerText||'').trim();
    if(t==='删除'){var r=e.getBoundingClientRect(); out.push({i:i,x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2),vis:r.width>0&&r.height>0});}
  }
  return JSON.stringify(out);
})()""", refresh_context=True)
log("DEL_CANDIDATES:", cands)
# 点最后一个可见的（菜单项通常在最后渲染）
r = cdp.eval(r"""(function(){
  var els=[].slice.call(document.querySelectorAll('li,a,button,span,div'));
  var hit=null;
  for(var i=0;i<els.length;i++){
    var e=els[i], t=(e.innerText||'').trim();
    if(t==='删除'&&e.getBoundingClientRect().width>0){hit=e;} // 取最后一个
  }
  if(!hit)return 'NO';
  hit.click();
  return 'DEL_CLICKED';
})()""", refresh_context=True)
log("DEL:", r)
time.sleep(2)

# 3. 确认弹窗 → 点确定
conf = cdp.eval(r"""(function(){
  var ds=[].slice.call(document.querySelectorAll('[class*=dialog],[role=dialog],[class*=modal],[class*=confirm]'));
  for(var i=0;i<ds.length;i++){
    var e=ds[i];var rr=e.getBoundingClientRect();if(rr.width<50)continue;
    if((e.innerText||'').indexOf('删除后用户将无法访问')>=0){
      var btns=[].slice.call(e.querySelectorAll('button,a,span'));
      for(var j=0;j<btns.length;j++){var bt=(btns[j].innerText||'').trim();if(bt==='确定'&&btns[j].getBoundingClientRect().width>0){btns[j].click();return 'CONFIRM_CLICKED';}}
    }
  }
  return 'NO_CONFIRM';
})()""", refresh_context=True)
log("CONFIRM:", conf)
time.sleep(4)
shot("pm_del2_qr_1204.png")
log("QR_SHOT_DONE")

# 4. 轮询最多 240s，直到标题从列表消失或超时
for i in range(48):
    time.sleep(5)
    st = cdp.eval(r"""(function(){
      var ds=document.querySelectorAll('[class*=dialog],[role=dialog],[class*=modal]');
      var dlg='';for(var i=0;i<ds.length;i++){if(ds[i].getBoundingClientRect().width>50){var t=(ds[i].innerText||'').trim();if(t)dlg=t.slice(0,120);}}
      return JSON.stringify({brand:(document.body.innerText||'').indexOf('品牌开始问')>=0,dialog:dlg});
    })()""", refresh_context=True)
    log("POLL[%d] %s" % (i, st))
    try:
        o = json.loads(st)
        if not o.get("brand"):
            log("GONE: 标题已从列表消失")
            shot("pm_del2_done_1204.png")
            break
    except Exception:
        pass
log("DONE")
