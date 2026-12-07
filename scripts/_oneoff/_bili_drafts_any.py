import sys, json, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

port = int(sys.argv[1]) if len(sys.argv) > 1 else 9224
c = CDP(port)
tabs = [t for t in c.list_targets() if t.get('type') == 'page']
bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
if bi:
    c.connect_target(bi[0]['id'])
    print('tab:', bi[0].get('url', '')[:70])
else:
    c.connect_target(tabs[0]['id'])
    c.send("Page.navigate", {"url": "https://member.bilibili.com/platform/home"})
    time.sleep(6)
    print('导航到 member')

js = """(async()=>{
  const r = await fetch("https://api.bilibili.com/x/dynamic/feed/article/draft/list?pn=1&ps=50", {credentials:"include"});
  const j = await r.json();
  const ds = (j.data && j.data.drafts) || [];
  const out = ds.map(x => [x.article_id, (x.title||""), (x.title||"").length, x.mtime||0]);
  out.sort((a,b)=>a[3]-b[3]);
  return JSON.stringify(out);
})()"""
r = c.eval(js)
val = r if isinstance(r, str) else json.dumps(r)
try:
    arr = json.loads(val)
except Exception:
    print('RAW:', str(r)[:300]); raise SystemExit
print('port=%d 草稿条数: %d' % (port, len(arr)))
for aid, t, n, m in arr:
    print('%s | %2d | %s' % (aid, n, t))
