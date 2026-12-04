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
# 找到"还可以修改3次"所在按钮并点开（只读探查：只看点开后的编辑器，不保存）
r = cdp.eval(r"""(function(){
  var els=[].slice.call(document.querySelectorAll('*'));
  var btn=null;
  for(var i=0;i<els.length;i++){
    var t=(els[i].innerText||'').trim();
    if(els[i].children.length===0 && t.indexOf('还可以修改')>=0){btn=els[i];break;}
  }
  if(!btn) return 'NO_MODIFY_BTN';
  // 打印按钮自身和最近的 a/button 祖先 outerHTML
  var clickable=btn.closest('a,button')||btn;
  return 'BTN:'+clickable.outerHTML.slice(0,500);
})()""", refresh_context=True)
print("BTN:", r, flush=True)
cdp.close_target(tid)
print("DONE", flush=True)
