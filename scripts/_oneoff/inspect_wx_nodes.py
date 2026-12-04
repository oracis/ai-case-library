import os,sys,json
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
os.environ["NO_PROXY"]="*"; os.environ["no_proxy"]="*"
import wechat_publish as wp
cdp=wp.CDP(9222)
_tid,tok=wp._connect_mp(cdp)
tid=wp._open_draft_editor(cdp,"100000259",tok,timeout=30,strict=True)
try:
    js="""(function(){
      var eds=document.querySelectorAll('[contenteditable="true"],[contenteditable=""]');
      var out=[];
      for(var i=0;i<eds.length;i++){
        var e=eds[i],t=(e.innerText||'');
        out.push({i:i,len:t.length,html_len:(e.innerHTML||'').length,
                  cls:(e.className||'').toString().slice(0,50),
                  id:(e.id||'').slice(0,40),
                  text:t.slice(0,150)});
      }
      return JSON.stringify(out);
    })()"""
    r=cdp.eval(js,refresh_context=True)
    for n in json.loads(r): print(json.dumps(n,ensure_ascii=False),flush=True)
finally:
    try: cdp.close_target(tid)
    except: pass
