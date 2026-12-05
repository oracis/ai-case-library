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
# 找 tooltip 的父容器，列出可点兄弟
r = cdp.eval(r"""(function(){
  var tips=[].slice.call(document.querySelectorAll('.weui-desktop-tooltip'));
  var tip=null;
  for(var i=0;i<tips.length;i++){ if((tips[i].innerText||'').indexOf('还可以修改')>=0){tip=tips[i];break;} }
  if(!tip) return 'NO_TIP';
  var p=tip.parentElement;
  var sib=[].slice.call(p.querySelectorAll('a,button,[class*=btn],i,span'));
  var arr=[];
  for(var j=0;j<sib.length;j++){
    var s=sib[j]; var t=(s.innerText||'').trim(); var cls=s.className||'';
    arr.push({tag:s.tagName,txt:t.slice(0,20),cls:(typeof cls==='string'?cls:'').slice(0,60)});
  }
  return JSON.stringify({parentHTML:p.outerHTML.slice(0,900),sib:arr.slice(0,20)});
})()""", refresh_context=True)
print("R:", r, flush=True)
cdp.close_target(tid)
print("DONE", flush=True)
