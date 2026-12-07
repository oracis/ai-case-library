import sys, json
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9223)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'xiaohongshu.com' in t.get('url', '')]
print('小红书页数:', len(tabs))
if not tabs:
    sys.exit()
for t in tabs:
    print('  ', t['id'][:16], t['url'][:100])
c.connect_target(tabs[0]['id'])
js = r'''(()=>{
  var imgs=[...document.querySelectorAll('img.preview')];
  var info=imgs.map(i=>({ok:i.complete && i.naturalWidth>0, w:i.naturalWidth, src:(i.src||'').slice(0,60)}));
  var b=document.body.innerText;
  return JSON.stringify({
    url:location.href.slice(0,120),
    title:(document.querySelector('input[placeholder*=标题]')||{}).value||'',
    imgCount:imgs.length,
    imgs:info,
    hasPublish:b.indexOf('发布')>=0,
    head:b.slice(0,150)
  });
})()'''
r = c.eval(js)
try:
    print(json.dumps(json.loads(r['result']['result']['value']), ensure_ascii=False, indent=1))
except Exception:
    print('RAW:', str(r)[:600])
