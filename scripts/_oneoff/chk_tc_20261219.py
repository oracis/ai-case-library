import sys, json
sys.path.insert(0, 'scripts')
import yun_finalize as Y

import urllib.request
import juejin_publish as J

proc, cdp = Y._connect()
ts = json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:9228/json', timeout=10).read())
tab = [t for t in ts if t.get('type') == 'page' and 'cloud.tencent.com' in (t.get('url') or '')]
print('tencent tabs:', len(tab))
cdp.ws = J._WS(tab[0]['webSocketDebuggerUrl'])
for aid in ('2815819', '2815326'):
    js = """(async function(){
      const r = await fetch('/developer/api/creator/articleList',{method:'POST',
        credentials:'include',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({hostStatus:0,sortType:'create',page:1,pageSize:100})});
      const j = await r.json();
      const it = (j.list||[]).filter(function(a){return String(a.articleId)==='%s';})[0];
      if(!it) return JSON.stringify({found:false});
      return JSON.stringify({found:true,id:it.articleId,hs:it.hostStatus,st:it.status,
        title:it.title,reason:((it.rejectInfo||{}).reason||'').slice(0,200),
        auditTime:(it.rejectInfo||{}).auditTime||''});
    })()""" % aid
    v = cdp.eval(js)
    print(aid, v)
