import sys, json, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9223)
tabs = [t for t in c.list_targets() if t.get('type') == 'page']
bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
if bi:
    c.connect_target(bi[0]['id'])
else:
    c.connect_target(tabs[0]['id'])
    c.send("Page.navigate", {"url": "https://member.bilibili.com/platform/home"})
    time.sleep(5)

js = """(async()=>{
  const r = await fetch("https://api.bilibili.com/x/dynamic/feed/article/draft/list?pn=1&ps=50", {credentials:"include"});
  const j = await r.json();
  const ds = (j.data && j.data.drafts) || [];
  const out = ds.map(x => [x.article_id, (x.title||""), (x.title||"").length, x.mtime||0]);
  out.sort((a,b)=>a[3]-b[3]);
  return JSON.stringify(out);
})()"""
r = c.eval(js)
open('tmp/_bili1_raw.json', 'w', encoding='utf-8').write(json.dumps(r, ensure_ascii=False))
print('wrote tmp/_bili1_raw.json')
