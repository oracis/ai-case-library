import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
print("TOKEN:", tok, flush=True)
# 发表记录页（非 json 版，UI 渲染）
url = "https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&token=%s&lang=zh_CN" % tok
tid = cdp.new_target(url)["id"]
cdp.connect_target(tid)
time.sleep(5)
info = cdp.eval(r"""(function(){
  var out={title:document.title,url:location.href};
  // 找标题所在卡片，列出它周围可点操作
  var all=[].slice.call(document.querySelectorAll('*'));
  var target=null;
  for(var i=0;i<all.length;i++){
    var e=all[i];
    if(e.children.length===0 && (e.textContent||'').indexOf('品牌开始问')>=0){target=e;break;}
  }
  out.found=!!target;
  if(target){
    var card=target;
    for(var k=0;k<5 && card;k++) card=card.parentElement;
    var ops=[].slice.call(card.querySelectorAll('a,button,span'));
    var seen={};
    out.ops=[];
    for(var j=0;j<ops.length;j++){
      var t=(ops[j].innerText||'').trim();
      if(t && t.length<=8 && !seen[t]){seen[t]=1;out.ops.push(t);}
    }
    out.cardText=(card.innerText||'').slice(0,400);
  }
  return JSON.stringify(out);
})()""", refresh_context=True)
print("UI:", info, flush=True)
cdp.close_target(tid)
print("DONE", flush=True)
