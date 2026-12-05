import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
print("TOKEN:", tok, flush=True)
url = ("https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list"
       "&search_field=null&begin=0&count=20&token=%s&lang=zh_CN&f=json&ajax=1" % tok)
tid = cdp.new_target(url)["id"]
cdp.connect_target(tid)
time.sleep(3)
# 发表记录页是 JS 渲染，读 DOM 里的删除入口
info = cdp.eval("""(function(){
  var txt=document.body.innerText||'';
  var hits=[];
  var els=document.querySelectorAll('a,button,span,div');
  for(var i=0;i<els.length;i++){
    var t=(els[i].innerText||'').trim();
    if(t==='删除' && els[i].getBoundingClientRect().width>0) hits.push(els[i].outerHTML.slice(0,200));
  }
  return JSON.stringify({title:document.title,hasTarget:txt.indexOf('品牌开始问')>=0,
    delBtnCount:hits.length, delSample:hits.slice(0,3)});
})()""", refresh_context=True)
print("DOM:", info, flush=True)
cdp.close_target(tid)
print("DONE", flush=True)
